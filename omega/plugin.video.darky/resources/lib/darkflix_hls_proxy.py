"""Loopback HLS adapter with seek-safe byte ranges and a bounded segment cache.

Only opaque, registered resource tokens are exposed; never an arbitrary URL relay.
Signed queries and upstream headers are preserved.
"""
import hashlib
import re
import secrets
import socket
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlsplit
from urllib.request import Request
from resources.lib import darkflix_network as network

_CONTENT_TYPES = {
    'm3u8': 'application/vnd.apple.mpegurl',
    'ts': 'video/mp2t',
    'mp4': 'video/mp4',
    'aac': 'audio/aac',
    'vtt': 'text/vtt; charset=utf-8',
    'key': 'application/octet-stream',
    'bin': 'application/octet-stream',
    'mpd': 'application/dash+xml',
}

# Los segmentos suelen ser pequeños. Se conservan temporalmente para que un
# seek/reintento del mismo segmento no vuelva a descargarlo entero del host.
_MAX_RESOURCE_BYTES = 64 * 1024 * 1024
_CACHE_MAX_BYTES = 64 * 1024 * 1024
_CACHE_ENTRY_MAX = 16 * 1024 * 1024
_CACHE_TTL = 180.0
_MANIFEST_CACHE_TTL = 12.0
_UPSTREAM_TIMEOUT = 25


def _content_type(kind):
    return _CONTENT_TYPES.get(kind, 'application/octet-stream')


def _kind_from_uri(uri, fallback='ts'):
    """Detecta TS, fMP4, audio, subtítulos, claves y playlists HLS."""
    try:
        path = (urlsplit(uri).path or '').lower()
    except Exception:
        path = str(uri or '').lower().split('?', 1)[0]
    if path.endswith(('.m3u8', '.m3u')):
        return 'm3u8'
    if path.endswith(('.m4s', '.mp4', '.m4v', '.cmfv', '.cmfa', '.m4a')):
        return 'mp4'
    if path.endswith(('.aac', '.ac3', '.ec3')):
        return 'aac'
    if path.endswith(('.vtt', '.webvtt')):
        return 'vtt'
    if path.endswith(('.key', '.bin')):
        return 'key' if path.endswith('.key') else 'bin'
    if path.endswith(('.ts', '.m2ts', '.mpegts', '.image')) or '.image' in path:
        return 'ts'
    return fallback


def _parse_range(value, total):
    """Devuelve (inicio, fin) para un byte-range simple; soporta sufijos."""
    if not value:
        return None
    if not value.lower().startswith('bytes=') or ',' in value:
        raise ValueError('Unsupported byte range')
    spec = value[6:].strip()
    if '-' not in spec or total <= 0:
        raise ValueError('Invalid byte range')
    first, last = spec.split('-', 1)
    if not first:
        suffix = int(last or 0)
        if suffix <= 0:
            raise ValueError('Invalid suffix range')
        start = max(0, total - suffix)
        end = total - 1
    else:
        start = int(first)
        end = int(last) if last else total - 1
        end = min(end, total - 1)
    if start < 0 or start >= total or end < start:
        raise ValueError('Range not satisfiable')
    return start, end


def unwrap_ts(data):
    """Elimina el contenedor PNG de segmentos que en realidad contienen MPEG-TS."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return data
    offset = 8
    while offset + 12 <= min(len(data), 65536):
        size = int.from_bytes(data[offset:offset + 4], 'big')
        kind = data[offset + 4:offset + 8]
        offset += 12 + size
        if offset > 65536 or offset > len(data):
            break
        if kind == b'IEND':
            if offset + 376 < len(data) and all(data[offset + n * 188] == 0x47 for n in range(3)):
                return data[offset:]
            break
    raise ValueError('PNG resource does not contain verified MPEG-TS')


class HlsProxy:
    def __init__(self):
        self.resources = {}
        self.inline_bodies = {}
        self.reverse = {}
        self.lock = threading.RLock()
        self.active_clients = set()
        self.canceled = False
        self.body_cache = OrderedDict()
        self.body_cache_size = 0
        self.resource_locks = {}
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            timeout = 8

            def log_message(self, *args):
                pass

            def finish(self):
                try:
                    super().finish()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with proxy.lock:
                        proxy.active_clients.discard(self.connection)

            def _token(self):
                path = self.path.split('?', 1)[0].lstrip('/')
                leaf = path.rsplit('/', 1)[-1]
                return leaf.rsplit('.', 1)[0]

            def _resource(self):
                token = self._token()
                with proxy.lock:
                    return (token, proxy.resources.get(token),
                            proxy.inline_bodies.get(token))

            def _send_empty(self, status, extra=None):
                self.send_response(status)
                self.send_header('Content-Length', '0')
                self.send_header('Connection', 'close')
                for key, value in (extra or {}).items():
                    self.send_header(key, str(value))
                self.end_headers()
                self.close_connection = True

            def do_HEAD(self):
                if proxy.canceled:
                    return self._send_empty(503)
                token, resource, inline_body = self._resource()
                if resource is None:
                    return self._send_empty(404)
                url, headers, kind = resource
                known_body = inline_body
                if known_body is None:
                    known_body = proxy._cached_body(token)
                if known_body is not None:
                    body, cached_type = known_body
                    content_length = len(body)
                    content_type = cached_type or _content_type(kind)
                else:
                    # No publicar Content-Length=0 ficticio: en HLS algunos
                    # reproductores lo interpretan como segmento vacío al hacer seek.
                    content_length = None
                    content_type = _content_type(kind)
                    if kind != 'ts':
                        try:
                            req = Request(url, headers=headers, method='HEAD')
                            with network.abrir_url(req, timeout=8) as response:
                                value = response.headers.get('Content-Length')
                                if value and str(value).isdigit():
                                    content_length = int(value)
                                content_type = response.headers.get('Content-Type') or content_type
                        except Exception:
                            pass
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                if content_length is not None:
                    self.send_header('Content-Length', str(content_length))
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True

            def do_GET(self):
                if proxy.canceled:
                    return self._send_empty(503)
                with proxy.lock:
                    proxy.active_clients.add(self.connection)
                token, resource, inline_body = self._resource()
                if resource is None:
                    return self._send_empty(404)
                url, headers, kind = resource
                try:
                    if inline_body is not None:
                        body = inline_body
                        content_type = _content_type(kind)
                    else:
                        body, content_type = proxy._get_or_fetch_body(token, url, headers, kind)
                    total = len(body)
                    requested = self.headers.get('Range', '')
                    try:
                        bounds = _parse_range(requested, total)
                    except (ValueError, TypeError):
                        self.send_response(416)
                        self.send_header('Content-Range', 'bytes */{}'.format(total))
                        self.send_header('Content-Length', '0')
                        self.send_header('Accept-Ranges', 'bytes')
                        self.send_header('Connection', 'close')
                        self.end_headers()
                        self.close_connection = True
                        return
                    if bounds is None:
                        start, end = 0, max(0, total - 1)
                        payload = body
                        status = 200
                    else:
                        start, end = bounds
                        payload = body[start:end + 1]
                        status = 206
                    self.send_response(status)
                    self.send_header('Content-Type', content_type)
                    self.send_header('Content-Length', str(len(payload)))
                    self.send_header('Accept-Ranges', 'bytes')
                    if status == 206:
                        self.send_header('Content-Range', 'bytes {}-{}/{}'.format(start, end, total))
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    if payload:
                        self.wfile.write(payload)
                    self.close_connection = True
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                except Exception as exc:
                    network.log_resolver('HLS proxy: error sirviendo segmento: {}'.format(exc))
                    try:
                        if not self.wfile.closed:
                            self.send_error(502)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name='DarkflixHLS', daemon=True)
        self.thread.start()

    def _cached_body(self, token):
        now = time.monotonic()
        with self.lock:
            entry = self.body_cache.get(token)
            if not entry:
                return None
            created, body, content_type, ttl = entry
            if now - created > ttl:
                self.body_cache.pop(token, None)
                self.body_cache_size = max(0, self.body_cache_size - len(body))
                return None
            self.body_cache.move_to_end(token)
            return body, content_type

    def _cache_body(self, token, body, content_type, ttl=_CACHE_TTL):
        if not body or len(body) > _CACHE_ENTRY_MAX:
            return
        with self.lock:
            old = self.body_cache.pop(token, None)
            if old:
                self.body_cache_size = max(0, self.body_cache_size - len(old[1]))
            self.body_cache[token] = (time.monotonic(), body, content_type, float(ttl))
            self.body_cache_size += len(body)
            while self.body_cache and self.body_cache_size > _CACHE_MAX_BYTES:
                _, entry = self.body_cache.popitem(last=False)
                self.body_cache_size = max(0, self.body_cache_size - len(entry[1]))

    def _get_or_fetch_body(self, token, url, headers, kind):
        cached = self._cached_body(token)
        if cached is not None:
            return cached
        with self.lock:
            lock = self.resource_locks.get(token)
            if lock is None:
                lock = threading.Lock()
                self.resource_locks[token] = lock
        with lock:
            cached = self._cached_body(token)
            if cached is not None:
                return cached
            return self._fetch_body(token, url, headers, kind)

    def _fetch_body(self, token, url, headers, kind):
        req = Request(url, headers=headers)
        with network.abrir_url(req, timeout=_UPSTREAM_TIMEOUT) as response:
            body = response.read(_MAX_RESOURCE_BYTES + 1)
            upstream_type = response.headers.get('Content-Type', '')
            final_url = response.geturl() or url
        if len(body) > _MAX_RESOURCE_BYTES:
            raise ValueError('HLS resource too large')
        if kind == 'm3u8':
            text = body.decode('utf-8-sig')
            if not text.lstrip().startswith('#EXTM3U'):
                raise ValueError('Invalid HLS manifest')
            # Reescribir enlaces relativos de audio, vídeo, mapas y segmentos.
            base_url = final_url
            body = self.rewrite(text, base_url, headers).encode('utf-8')
            content_type = _content_type('m3u8')
            cache_ttl = _MANIFEST_CACHE_TTL
        else:
            if kind == 'ts':
                body = unwrap_ts(body)
            content_type = _content_type(kind)
            if kind in ('bin', 'key') and upstream_type and not upstream_type.lower().startswith('text/html'):
                content_type = upstream_type.split(';', 1)[0]
            cache_ttl = _CACHE_TTL
        self._cache_body(token, body, content_type, ttl=cache_ttl)
        return body, content_type

    def _prune(self):
        """Mantiene los recursos y la caché dentro de límites de memoria."""
        while len(self.resources) >= 15000:
            try:
                old_token = next(iter(self.resources))
            except StopIteration:
                break
            old_res = self.resources.pop(old_token, None)
            if old_res is not None:
                old_key = (old_res[0], tuple(sorted(old_res[1].items())), old_res[2])
                self.reverse.pop(old_key, None)
            self.inline_bodies.pop(old_token, None)
            old_cache = self.body_cache.pop(old_token, None)
            if old_cache:
                self.body_cache_size = max(0, self.body_cache_size - len(old_cache[1]))
            self.resource_locks.pop(old_token, None)

    def register(self, url, headers, kind='m3u8'):
        self.canceled = False
        key = (url, tuple(sorted(headers.items())), kind)
        with self.lock:
            token = self.reverse.get(key)
            if token is None:
                if len(self.resources) >= 15000:
                    self._prune()
                token = secrets.token_urlsafe(24)
                self.resources[token] = (url, dict(headers), kind)
                self.reverse[key] = token
        return 'http://127.0.0.1:{}/{}.{}'.format(self.server.server_port, token, kind)

    def register_content(self, content, headers=None, kind='mpd'):
        """Registra un manifiesto estático en memoria para servirlo por HTTP local."""
        self.canceled = False
        body = content.encode('utf-8') if isinstance(content, str) else bytes(content)
        hdrs = dict(headers or {})
        digest = hashlib.sha256(body).hexdigest()
        key = ('inline://' + digest, tuple(sorted(hdrs.items())), kind)
        with self.lock:
            token = self.reverse.get(key)
            if token is None:
                if len(self.resources) >= 15000:
                    self._prune()
                token = secrets.token_urlsafe(24)
                self.resources[token] = (key[0], hdrs, kind)
                self.inline_bodies[token] = body
                self.reverse[key] = token
        return 'http://127.0.0.1:{}/{}.{}'.format(self.server.server_port, token, kind)

    def rewrite(self, text, base, headers):
        output = []
        variant = False
        fmp4_playlist = bool(re.search(r'^#EXT-X-MAP:', text, re.M))
        segment_fallback = 'mp4' if fmp4_playlist else 'ts'
        for line in text.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith('#'):
                absolute = urljoin(base, stripped)
                kind = 'm3u8' if variant else _kind_from_uri(absolute, fallback=segment_fallback)
                line = self.register(absolute, headers, kind)
                variant = False
            elif stripped.startswith('#'):
                def replace_uri(match):
                    source_uri = match.group(1)
                    absolute = urljoin(base, source_uri)
                    if stripped.startswith(('#EXT-X-MEDIA:', '#EXT-X-I-FRAME-STREAM-INF:')):
                        fallback = 'm3u8'
                    elif stripped.startswith('#EXT-X-MAP:'):
                        fallback = 'mp4'
                    elif stripped.startswith(('#EXT-X-KEY:', '#EXT-X-SESSION-KEY:')):
                        fallback = 'key'
                    elif stripped.startswith(('#EXT-X-PART:', '#EXT-X-PRELOAD-HINT:')):
                        fallback = segment_fallback
                    else:
                        fallback = 'bin'
                    kind = _kind_from_uri(absolute, fallback=fallback)
                    return 'URI="' + self.register(absolute, headers, kind) + '"'
                line = re.sub(r'URI="([^"]+)"', replace_uri, line)
                if stripped.startswith('#EXT-X-STREAM-INF:'):
                    variant = True
            output.append(line)
        return '\n'.join(output) + '\n'

    def close(self):
        self.cancel_active()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        with self.lock:
            self.resources.clear()
            self.inline_bodies.clear()
            self.reverse.clear()
            self.body_cache.clear()
            self.body_cache_size = 0
            self.resource_locks.clear()

    def cancel_active(self):
        """Desbloquea a Kodi si espera un segmento durante PlayerControl(Stop)."""
        with self.lock:
            self.canceled = True
            clients = list(self.active_clients)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                client.close()
            except OSError:
                pass


_proxy = None
_lock = threading.Lock()


def start(url, headers):
    global _proxy
    with _lock:
        if _proxy is None:
            _proxy = HlsProxy()
        _proxy.canceled = False
        return _proxy.register(url, headers)


def start_manifest(content, headers=None, kind='mpd'):
    """Expone un manifiesto estático (p. ej. MPD de YouTube) en el proxy global."""
    global _proxy
    with _lock:
        if _proxy is None:
            _proxy = HlsProxy()
        _proxy.canceled = False
        return _proxy.register_content(content, headers=headers, kind=kind)


def close():
    global _proxy
    with _lock:
        proxy, _proxy = _proxy, None
    if proxy is not None:
        proxy.close()


def cancel_active():
    with _lock:
        proxy = _proxy
    if proxy is not None:
        proxy.cancel_active()


def reset_canceled():
    global _proxy
    with _lock:
        if _proxy is not None:
            _proxy.canceled = False
