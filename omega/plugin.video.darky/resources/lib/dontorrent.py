# -*- coding: utf-8 -*-
"""Proveedor nativo DonTorrent para DARKY.

Adaptación del scraper y del protocolo de descarga que usa DarkyTorrent. Solo se
integra la parte de búsqueda, lectura de fichas y resolución del .torrent;
DARKY conserva sus menús, selector de fuentes y reproducción mediante Elementum.
Compatible con Kodi 21 / Python 3.8.
"""
import contextlib
import hashlib
import html
import json
import os
import re
import socket
import shutil
import threading
import time
import unicodedata
import urllib.parse

import xbmc
import xbmcaddon
import xbmcvfs

try:
    import requests
except Exception:
    requests = None

try:
    from resources.lib import dontorrent_doh
except Exception:
    dontorrent_doh = None

ADDON = xbmcaddon.Addon()
DEFAULT_BASE_URL = 'https://dontorrent.bargains'
USER_AGENT = ('Mozilla/5.0 (Linux; Android 10; Kodi) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36')
_HTTP_TIMEOUT = 15
_MAX_HTML_BYTES = 3 * 1024 * 1024
_MAX_TORRENT_BYTES = 8 * 1024 * 1024
_ANUBIS_COOKIE_TTL = 3600
_RESOLVE_CACHE_TTL = 7 * 24 * 3600
_SEARCH_CACHE = {}
_DETAIL_CACHE = {}
_RESOLVE_CACHE = {}
_CACHE_LOCK = threading.RLock()
_SEARCH_GENERATION = 0


class DonTorrentError(Exception):
    """Error controlado del proveedor DonTorrent."""


# ---------------------------------------------------------------------------
# DNS-over-HTTPS: adaptación del transporte de DarkyTorrent.
# Se mantiene el nombre TLS/SNI original y solo se sustituye la resolución DNS.
# ---------------------------------------------------------------------------
_DNS_LOCK = threading.RLock()
_DNS_MAP = {}
_DNS_ORIGINAL = None


def _dns_patched_getaddrinfo(host, port, *args, **kwargs):
    with _DNS_LOCK:
        entry = _DNS_MAP.get(str(host or '').lower())
        original = _DNS_ORIGINAL or socket.getaddrinfo
    target = entry[0] if entry else host
    return original(target, port, *args, **kwargs)


@contextlib.contextmanager
def _dns_override(host, ip):
    global _DNS_ORIGINAL
    key = str(host or '').lower()
    if not key or not ip:
        yield
        return
    with _DNS_LOCK:
        if not _DNS_MAP:
            _DNS_ORIGINAL = socket.getaddrinfo
            socket.getaddrinfo = _dns_patched_getaddrinfo
        current = _DNS_MAP.get(key)
        if current:
            _DNS_MAP[key] = (current[0], current[1] + 1)
        else:
            _DNS_MAP[key] = (ip, 1)
    try:
        yield
    finally:
        with _DNS_LOCK:
            current = _DNS_MAP.get(key)
            if current and current[1] > 1:
                _DNS_MAP[key] = (current[0], current[1] - 1)
            else:
                _DNS_MAP.pop(key, None)
            if not _DNS_MAP and _DNS_ORIGINAL is not None:
                socket.getaddrinfo = _DNS_ORIGINAL
                _DNS_ORIGINAL = None


def _resolve_ip(host):
    try:
        if dontorrent_doh is not None:
            return dontorrent_doh.resolve(host)
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent DoH: %s' % exc, xbmc.LOGDEBUG)
    return None


# ---------------------------------------------------------------------------
# Configuración, sesiones y cookies Anubis.
# ---------------------------------------------------------------------------
def enabled():
    try:
        value = ADDON.getSetting('dontorrent_enabled')
        if value == '':
            return True
        return str(value).strip().lower() in ('true', '1', 'yes', 'on')
    except Exception:
        return True


def _base_url(deadline=None):
    # Prioriza el dominio actual publicado por DonTorrent. Si la detección
    # no está disponible, conserva el ajuste manual y el dominio predeterminado.
    value = (_discover_base_url(deadline=deadline)
             or ADDON.getSetting('dontorrent_base_url')
             or DEFAULT_BASE_URL).strip()
    if not value:
        value = DEFAULT_BASE_URL
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != 'https' or not parsed.netloc:
        raise DonTorrentError('La dirección de DonTorrent debe comenzar por https://')
    if parsed.username or parsed.password:
        raise DonTorrentError('No se admiten credenciales dentro de la dirección de DonTorrent.')
    if not _is_official_domain_host(parsed.hostname):
        raise DonTorrentError('La dirección debe pertenecer a un dominio oficial dontorrent.*')
    return '%s://%s' % (parsed.scheme, parsed.netloc)


def _is_official_domain_host(host):
    host = str(host or '').lower().rstrip('.')
    return bool(re.match(r'^(?:www\.)?dontorrent\.[a-z0-9-]{2,}$', host))


# Fuentes públicas enlazadas desde la página oficial de DonTorrent.
# El primer enlace redirige al dominio que la página oficial marca como actual.
_CANONICAL_REDIRECT_DOMAIN = 'dontorrent.moi'
_DOMAIN_REDIRECT_URL = 'https://privtr.ee/going/280318793'
_DOMAIN_LIST_URL = 'https://dontorrent.bargains/dominios'
_DOMAIN_CACHE_TTL = 6 * 60 * 60


def _domain_cache_path():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    if not os.path.isdir(profile):
        os.makedirs(profile, exist_ok=True)
    return os.path.join(profile, 'dontorrent_domain_cache.json')


def _save_detected_domain(url):
    try:
        path = _domain_cache_path()
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as stream:
            json.dump({'url': url, 'timestamp': time.time()}, stream)
        os.replace(tmp, path)
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent: no se pudo guardar el dominio detectado: %s' % exc,
                 xbmc.LOGDEBUG)


def _discover_base_url(force=False, deadline=None):
    """Obtiene el dominio marcado como actual en los enlaces oficiales.

    No intenta superar Cloudflare, CAPTCHA ni otros retos anti-bot. Si no
    puede verificar una dirección, devuelve cadena vacía y se usa el fallback.
    """
    if requests is None:
        return ''

    cache_path = ''
    if not force:
        try:
            cache_path = _domain_cache_path()
            with open(cache_path, 'r', encoding='utf-8') as stream:
                saved = json.load(stream)
            cached_url = str(saved.get('url') or '').strip()
            cached_ts = float(saved.get('timestamp') or 0)
            cached_host = urllib.parse.urlsplit(cached_url).hostname
            if (time.time() - cached_ts < _DOMAIN_CACHE_TTL
                    and _is_official_domain_host(cached_host)):
                return 'https://%s' % cached_host
        except Exception:
            pass

    # Primera opción: seguir el mismo dominio de transición que comprueba
    # MejorWolf. En el log aportado, dontorrent.moi redirigió al dominio activo
    # dontorrent.bargains. La petición usa el transporte DoH de DARKY, no DNS
    # convencional, y solo acepta destinos dontorrent.* por HTTPS.
    try:
        probe_base = 'https://' + _CANONICAL_REDIRECT_DOMAIN
        probe_session = _new_session(probe_base)
        try:
            _, probe_final = _request_html(
                probe_session, probe_base + '/', referer=probe_base + '/',
                timeout=_remaining_search_timeout(deadline)
            )
        finally:
            try:
                probe_session.close()
            except Exception:
                pass
        final = urllib.parse.urlsplit(probe_final or '')
        if (final.scheme == 'https' and _is_official_domain_host(final.hostname)):
            detected = 'https://%s' % final.netloc
            _save_detected_domain(detected)
            xbmc.log('[Darky] DonTorrent: dominio activo confirmado por redirección: %s' % detected,
                     xbmc.LOGINFO)
            return detected
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent: no se pudo seguir la redirección del dominio actual: %s' % exc,
                 xbmc.LOGDEBUG)

    # Segunda opción: enlace "Dominio Actual" de la página de enlaces oficial.
    try:
        response = requests.get(
            _DOMAIN_REDIRECT_URL,
            headers={'User-Agent': USER_AGENT},
            timeout=_remaining_search_timeout(deadline, 12),
            allow_redirects=True
        )
        final = urllib.parse.urlsplit(response.url or '')
        if (_is_official_domain_host(final.hostname)
                and final.scheme == 'https' and response.status_code < 500):
            detected = 'https://%s' % final.netloc
            _save_detected_domain(detected)
            xbmc.log('[Darky] DonTorrent: dominio oficial detectado: %s' % detected,
                     xbmc.LOGINFO)
            return detected
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent: no respondió el enlace oficial de dominio: %s' % exc,
                 xbmc.LOGDEBUG)

    # Tercera opción: leer la lista oficial, que etiqueta el dominio activo.
    try:
        response = requests.get(
            _DOMAIN_LIST_URL,
            headers={'User-Agent': USER_AGENT},
            timeout=_remaining_search_timeout(deadline, 12),
            allow_redirects=True
        )
        if response.status_code >= 500:
            return ''
        page = html.unescape(response.text or '')
        page = re.sub(r'(?is)<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>', ' ', page)
        page = re.sub(r'(?s)<[^>]+>', ' ', page)
        page = re.sub(r'\s+', ' ', page)
        match = re.search(
            r'(https://(?:www\.)?dontorrent\.[a-z0-9-]+)\s+Dominio\s+Actual\b',
            page,
            re.I
        )
        if not match:
            return ''
        candidate = match.group(1).rstrip('/')
        host = urllib.parse.urlsplit(candidate).hostname
        if not _is_official_domain_host(host):
            return ''

        # Verificar que la dirección publicada responde y no redirige fuera.
        check = requests.get(
            candidate,
            headers={'User-Agent': USER_AGENT},
            timeout=_remaining_search_timeout(deadline, 12),
            allow_redirects=True
        )
        final = urllib.parse.urlsplit(check.url or '')
        if (check.status_code >= 500 or final.scheme != 'https'
                or not _is_official_domain_host(final.hostname)):
            return ''
        detected = 'https://%s' % final.netloc
        _save_detected_domain(detected)
        xbmc.log('[Darky] DonTorrent: dominio oficial detectado: %s' % detected,
                 xbmc.LOGINFO)
        return detected
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent: no se pudo consultar la lista oficial: %s' % exc,
                 xbmc.LOGDEBUG)
        return ''


def _new_session(base):
    if requests is None:
        raise DonTorrentError('No está disponible la dependencia de red requests de Kodi.')
    session = requests.Session()
    session.headers.update({
        'User-Agent': USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8',
        'Accept-Language': 'es-ES,es;q=0.9,en;q=0.6',
        'Accept-Encoding': 'gzip, deflate',
        'Connection': 'keep-alive',
    })
    try:
        _load_anubis_cookies(session, urllib.parse.urlsplit(base).hostname)
    except Exception:
        pass
    return session


def _anubis_cache_path():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    if not os.path.isdir(profile):
        os.makedirs(profile, exist_ok=True)
    return os.path.join(profile, 'darkytorrent_anubis_cache.json')


def _load_anubis_cookies(session, domain):
    try:
        with open(_anubis_cache_path(), 'r', encoding='utf-8') as stream:
            saved = json.load(stream)
        if str(saved.get('domain') or '').lower() != str(domain or '').lower():
            return
        if time.time() - float(saved.get('ts') or 0) > _ANUBIS_COOKIE_TTL:
            return
        cookies = saved.get('cookies') or {}
        for name, value in cookies.items():
            if name and value:
                session.cookies.set(str(name), str(value), domain=domain)
    except Exception:
        pass


def _persist_anubis_cookies(session, domain):
    try:
        cookies = session.cookies.get_dict()
        if not cookies:
            return
        payload = {
            'domain': str(domain or '').lower(),
            'cookies': cookies,
            'ts': time.time(),
        }
        path = _anubis_cache_path()
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream, separators=(',', ':'))
        os.replace(tmp, path)
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent: no se pudo guardar la cookie Anubis: %s' % exc, xbmc.LOGDEBUG)


# ---------------------------------------------------------------------------
# Peticiones HTTP. Conserva POST al cambiar de dominio, como el scraper fuente.
# Anubis se resuelve con su PoW publicado; Cloudflare/CAPTCHA no se fuerzan.
# ---------------------------------------------------------------------------
def _is_anubis_page(text):
    return 'anubis_challenge' in str(text or '')


def _is_cloudflare_page(text):
    value = str(text or '')[:60000].lower()
    return ('cf-chl-' in value or 'just a moment...' in value or
            'attention required! | cloudflare' in value)


def _request_once(session, method, url, data=None, json_data=None,
                  referer=None, timeout=_HTTP_TIMEOUT):
    headers = {}
    if referer:
        headers['Referer'] = referer
    kwargs = {
        'timeout': timeout,
        'allow_redirects': False,
        'headers': headers,
    }
    if json_data is not None:
        kwargs['json'] = json_data
        headers['Content-Type'] = 'application/json; charset=UTF-8'
        headers['Accept'] = 'application/json,text/plain,*/*'
    elif data is not None:
        kwargs['data'] = data
        headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=UTF-8'

    host = urllib.parse.urlsplit(url).hostname
    ip = _resolve_ip(host)
    if ip:
        try:
            with _dns_override(host, ip):
                return session.request(method, url, **kwargs)
        except (requests.exceptions.RequestException, socket.error):
            # Segundo intento con la resolución normal del dispositivo.
            pass
    try:
        return session.request(method, url, **kwargs)
    except Exception as exc:
        raise DonTorrentError('No se pudo conectar con DonTorrent: %s' % exc)


def _request_redirects(session, method, url, data=None, json_data=None,
                       referer=None, timeout=_HTTP_TIMEOUT, max_redirects=5,
                       allow_external=False):
    current = url
    current_method = method.upper()
    current_data = data
    current_json = json_data
    for _ in range(max_redirects + 1):
        response = _request_once(
            session, current_method, current, data=current_data,
            json_data=current_json, referer=referer, timeout=timeout
        )
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get('Location')
        if not location:
            return response
        target = urllib.parse.urljoin(current, location)
        old = urllib.parse.urlsplit(current)
        new = urllib.parse.urlsplit(target)
        allowed_old = (_is_official_domain_host(old.hostname) or allow_external)
        allowed_target = (_is_official_domain_host(new.hostname) or allow_external)
        if (new.scheme != 'https' or not allowed_old
                or not allowed_target or new.username or new.password):
            raise DonTorrentError('DonTorrent ha redirigido a un dominio externo no admitido.')
        # Mantener POST en 301/302 igual que el cliente de DarkyTorrent para que
        # los formularios y las peticiones JSON no se conviertan en GET.
        if response.status_code == 303:
            current_method, current_data, current_json = 'GET', None, None
        current = target
        referer = response.url or current
    raise DonTorrentError('DonTorrent ha encadenado demasiadas redirecciones.')


def _parse_anubis_challenge(text):
    match = re.search(
        r'<script\b(?=[^>]*\bid=["\']anubis_challenge["\'])(?=[^>]*\btype=["\']application/json["\'])[^>]*>(.*?)</script>',
        str(text or ''), re.I | re.S
    )
    if not match:
        return None
    try:
        value = json.loads(match.group(1))
        return value if isinstance(value, dict) else None
    except Exception:
        return None


def _solve_anubis_pow(random_data, difficulty):
    try:
        difficulty = int(difficulty)
    except Exception:
        difficulty = 5
    difficulty = max(1, min(8, difficulty))
    prefix = '0' * difficulty
    raw = str(random_data or '').encode('utf-8')
    started = time.monotonic()
    for nonce in range(15000001):
        digest = hashlib.sha256(raw + str(nonce).encode('ascii')).hexdigest()
        if digest.startswith(prefix):
            return digest, nonce, int((time.monotonic() - started) * 1000)
        if nonce and nonce % 2000000 == 0:
            xbmc.log('[Darky] DonTorrent Anubis: calculando PoW (%d intentos).' % nonce, xbmc.LOGDEBUG)
    raise DonTorrentError('El reto anti-bot de DonTorrent exige más cálculo del permitido.')


def _solve_anubis(session, response, original_url):
    data = _parse_anubis_challenge(response.text)
    if not data:
        return False
    rules = data.get('rules') or {}
    challenge = data.get('challenge') or {}
    random_data = challenge.get('randomData')
    challenge_id = challenge.get('id')
    if not random_data or not challenge_id:
        return False
    difficulty = rules.get('difficulty', challenge.get('difficulty', 5))
    digest, nonce, elapsed_ms = _solve_anubis_pow(random_data, difficulty)
    parsed = urllib.parse.urlsplit(original_url)
    origin = '%s://%s' % (parsed.scheme, parsed.netloc)
    pass_url = origin + '/.within.website/x/cmd/anubis/api/pass-challenge?' + urllib.parse.urlencode({
        'response': digest,
        'nonce': nonce,
        'id': challenge_id,
        'elapsedTime': elapsed_ms,
        'redir': '/',
    })
    try:
        # La sesión conserva las cookies iniciales que acompañaban al reto.
        pass_response = _request_once(session, 'GET', pass_url, timeout=15)
        if pass_response.status_code >= 400:
            return False
        domain = parsed.hostname
        _persist_anubis_cookies(session, domain)
        cookie_names = set(session.cookies.get_dict().keys())
        return ('browser-pow-auth' in cookie_names or
                any('anubis' in name.lower() and session.cookies.get(name)
                    for name in cookie_names))
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent Anubis: no se pudo validar el reto: %s' % exc, xbmc.LOGWARNING)
        return False


def _request(session, method, url, data=None, json_data=None, referer=None,
             timeout=_HTTP_TIMEOUT, max_bytes=_MAX_HTML_BYTES,
             allow_anubis=True, allow_external_redirect=False):
    last_response = None
    for attempt in range(3 if allow_anubis else 1):
        response = _request_redirects(
            session, method, url, data=data, json_data=json_data,
            referer=referer, timeout=timeout,
            allow_external=allow_external_redirect
        )
        last_response = response
        text = response.text if ('text' in (response.headers.get('Content-Type') or '').lower()
                                 or 'json' in (response.headers.get('Content-Type') or '').lower()
                                 or len(response.content or b'') < 200000) else ''
        if _is_anubis_page(text):
            if not allow_anubis or attempt >= 2 or not _solve_anubis(session, response, response.url or url):
                raise DonTorrentError('DonTorrent está solicitando una comprobación Anubis que no se ha podido completar.')
            continue
        if _is_cloudflare_page(text):
            raise DonTorrentError('DonTorrent está mostrando una comprobación de Cloudflare. No se ha intentado eludirla.')
        if response.status_code in (403, 429):
            raise DonTorrentError('DonTorrent ha limitado la petición (HTTP %s). Inténtalo más tarde.' % response.status_code)
        try:
            response.raise_for_status()
        except Exception:
            raise DonTorrentError('DonTorrent respondió HTTP %s.' % response.status_code)
        raw = response.content or b''
        if len(raw) > max_bytes:
            raise DonTorrentError('La respuesta de DonTorrent supera el tamaño permitido.')
        return raw, response.url or url, response.headers.get('Content-Type', '')
    if last_response is not None:
        raise DonTorrentError('DonTorrent no ha aceptado la comprobación anti-bot.')
    raise DonTorrentError('No se pudo completar la petición a DonTorrent.')


def _request_html(session, url, data=None, referer=None, timeout=None):
    raw, final_url, content_type = _request(
        session, 'POST' if data is not None else 'GET', url,
        data=data, referer=referer, timeout=_HTTP_TIMEOUT if timeout is None else timeout,
        max_bytes=_MAX_HTML_BYTES
    )
    text = raw.decode('utf-8-sig', 'replace')
    if not text.strip():
        raise DonTorrentError('DonTorrent devolvió una página vacía.')
    return text, final_url


def _api_json(session, url, payload, referer):
    raw, final_url, content_type = _request(
        session, 'POST', url, json_data=payload, referer=referer,
        timeout=20, max_bytes=256 * 1024,
        allow_anubis=True
    )
    try:
        value = json.loads(raw.decode('utf-8-sig', 'replace'))
    except Exception:
        raise DonTorrentError('La API de descarga de DonTorrent devolvió una respuesta no válida.')
    if not isinstance(value, dict):
        raise DonTorrentError('La API de descarga de DonTorrent devolvió datos inesperados.')
    return value, final_url


# ---------------------------------------------------------------------------
# Parser de resultados/fichas adaptado a scraper_dontorrent.py de DarkyTorrent.
# ---------------------------------------------------------------------------
def _strip_html(value):
    value = re.sub(r'(?is)<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>', ' ', value or '')
    value = re.sub(r'(?s)<[^>]+>', ' ', value)
    value = html.unescape(value)
    return re.sub(r'\s+', ' ', value).strip()


def _normalise_text(value):
    value = unicodedata.normalize('NFKD', str(value or ''))
    value = ''.join(ch for ch in value if not unicodedata.combining(ch)).lower()
    value = re.sub(r'[^a-z0-9]+', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def _is_spanish_spain_release(text):
    value = _normalise_text(text)
    rejected = (
        r'\bvose\b', r'\bvos\b', r'\bvo\b', r'\bversion original\b',
        r'\bsubtitulado(?:s)?\b', r'\bsubs? integrados?\b', r'\bsub esp\b',
        r'\blatino(?:a|s)?\b', r'\blatam\b', r'\blatin america\b',
        r'\bespanol latino\b', r'\bcastellano latino\b', r'\bmexican spanish\b',
        r'\bportugues\b', r'\bportuguese\b',
    )
    # DonTorrent es un catálogo orientado a España y a menudo no etiqueta el
    # idioma en cada fila. Se aceptan etiquetas omitidas y se excluyen las que
    # identifican explícitamente VO, subtítulos o español latino.
    return not any(re.search(pattern, value, re.I) for pattern in rejected)


def _release_year(info):
    if not isinstance(info, dict):
        return ''
    for key in ('release_date', 'first_air_date', 'year'):
        match = re.search(r'\b(19\d{2}|20\d{2})\b', str(info.get(key) or ''))
        if match:
            return match.group(1)
    return ''


def _titles(info):
    info = info if isinstance(info, dict) else {}
    values = []
    for key in ('title', 'name', 'original_title', 'original_name'):
        value = str(info.get(key) or '').strip()
        if value and value not in values:
            values.append(value)
    return values[:2]


def _result_relevance(query, title):
    left = set(_normalise_text(query).split())
    right = set(_normalise_text(title).split())
    stop = {'the', 'a', 'an', 'de', 'del', 'la', 'las', 'los', 'el', 'y', 'and', 'of'}
    left -= stop
    right -= stop
    if not left or not right:
        return 0.0
    return float(len(left & right)) / float(len(left))


def _parse_search_results(page_html, page_url):
    items, seen = [], set()
    anchor_re = re.compile(r'<a\b(?P<attrs>[^>]*)>(?P<body>.*?)</a\s*>', re.I | re.S)
    href_re = re.compile(r'\bhref\s*=\s*(["\'])(.*?)\1', re.I | re.S)
    for match in anchor_re.finditer(page_html or ''):
        attr_match = href_re.search(match.group('attrs') or '')
        if not attr_match:
            continue
        href = html.unescape(attr_match.group(2).strip())
        absolute = urllib.parse.urljoin(page_url.rstrip('/') + '/', href)
        parsed = urllib.parse.urlsplit(absolute)
        if parsed.scheme != 'https' or not _is_official_domain_host(parsed.hostname):
            continue
        path = urllib.parse.unquote(parsed.path or '')
        route = re.search(r'/(pelicula|serie|documental)/([0-9]+)(?:/([0-9]+))?(?:/|$)', path, re.I)
        if not route or absolute in seen:
            continue
        seen.add(absolute)
        title = _strip_html(match.group('body'))
        if not title:
            title = path.rstrip('/').split('/')[-1].replace('-', ' ')
        around = page_html[max(0, match.start() - 150):min(len(page_html), match.end() + 450)]
        fmt_match = re.search(
            r'<span[^>]*class=["\'][^"\']*search-result-format[^"\']*["\'][^>]*>(.*?)</span>',
            around, re.I | re.S
        )
        fmt = _strip_html(fmt_match.group(1)) if fmt_match else ''
        items.append({
            'media': route.group(1).lower(),
            'title': title,
            'url': absolute,
            'format': fmt,
            'path_id': route.group(2),
            'path_content_id': route.group(3) or '',
        })
    return items


def _variantes_query(query):
    query = str(query or '').strip()
    candidates = []
    if ' ' in query:
        candidates.append(query.replace(' ', '-'))
    if '-' in query:
        candidates.extend((query.replace('-', ' '), query.replace('-', '')))
    seen = {query.lower()}
    result = []
    for value in candidates:
        if value and value.lower() not in seen:
            seen.add(value.lower())
            result.append(value)
    return result[:2]


def _field(html_text, label_pattern):
    pattern = r'<b[^>]*>\s*' + label_pattern + r'\s*:?\s*</b>\s*(.*?)(?=</p>|<p\b|<br\b|<b\b|$)'
    match = re.search(pattern, html_text or '', re.I | re.S)
    return _strip_html(match.group(1)) if match else ''


def _episode_range(text):
    value = _strip_html(text).lower().replace('\u00a0', ' ')
    match = re.search(
        r'\b(\d{1,2})\s*x\s*(\d{1,3})(?:\s*(?:-|–|—|a|al|hasta)\s*(?:(\d{1,2})\s*x\s*)?(\d{1,3}))?',
        value, re.I
    )
    if not match:
        return None
    season = int(match.group(1))
    first = int(match.group(2))
    last = int(match.group(4) or first)
    if match.group(3) and int(match.group(3)) != season:
        return None
    return season, first, max(first, last)


def _detail_rows(detail_html):
    output = []
    anchor_re = re.compile(r'<a\b(?P<attrs>[^>]*)>(?P<body>.*?)</a\s*>', re.I | re.S)
    attr_re = re.compile(r'([\w:-]+)\s*=\s*(["\'])(.*?)\2', re.I | re.S)
    for match in anchor_re.finditer(detail_html or ''):
        attrs = match.group('attrs') or ''
        attributes = {a.group(1).lower(): html.unescape(a.group(3))
                      for a in attr_re.finditer(attrs)}
        classes = attributes.get('class', '').lower().split()
        content_id = attributes.get('data-content-id') or ''
        table = attributes.get('data-tabla') or ''
        if ('protected-download' not in classes and not (content_id and table)):
            continue
        if not content_id or not table:
            continue
        start = detail_html.rfind('<tr', 0, match.start())
        end = detail_html.find('</tr>', match.end())
        if start >= 0 and end >= 0:
            row_html = detail_html[start:end + 5]
        else:
            row_html = detail_html[max(0, match.start() - 300):min(len(detail_html), match.end() + 300)]
        # DarkyTorrent obtiene la calidad leyendo las celdas de la fila <tr>.
        # Repetimos esa extracción aquí en lugar de depender solo del texto del
        # enlace protegido, porque el badge de calidad suele estar en otra <td>.
        cells = [
            _strip_html(cell)
            for cell in re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]\s*>', row_html, re.I | re.S)
        ]
        row_text = ' '.join(cell for cell in cells if cell) or _strip_html(row_html)
        quality = _quality(row_text)
        output.append({
            'content_id': str(content_id),
            'table': str(table).lower(),
            'row_text': row_text,
            'cells': cells,
            'quality': quality,
            'label': _strip_html(match.group('body')),
            'episode_range': _episode_range(row_text),
        })
    return output


def _parse_detail(detail_html, media):
    title_match = re.search(
        r'<h[12][^>]*class=["\'][^"\']*descargarTitulo[^"\']*["\'][^>]*>(.*?)</h[12]>',
        detail_html or '', re.I | re.S
    )
    if not title_match:
        title_match = re.search(r'<h[12][^>]*>(.*?)</h[12]>', detail_html or '', re.I | re.S)
    page_title = _strip_html(title_match.group(1)) if title_match else ''
    fmt = _field(detail_html, r'Formato')
    year_text = _field(detail_html, r'A[ñn]o')
    year_match = re.search(r'\b(19\d{2}|20\d{2})\b', year_text)
    return {
        'title': page_title,
        'format': fmt,
        'year': year_match.group(1) if year_match else '',
        'rows': _detail_rows(detail_html),
    }


def _base_series_title(value):
    text = str(value or '').strip()
    text = re.sub(r'\s*[-–:]?\s*\(?\d+\s*[ªaº]?\s*temporada\)?(?:\s*\[[^]]*\])?\s*$', '', text, flags=re.I)
    text = re.sub(r'\s*:\s*\d{1,2}x\d{1,3}\s*$', '', text, flags=re.I)
    return text.strip(' -–:') or str(value or '').strip()


def _quality(*values):
    """Extrae una calidad legible desde las celdas, formato o título del release.

    DonTorrent suele mostrar el badge (BluRay/WEB-DL/1080p) en una celda
    hermana del botón de descarga. DarkyTorrent lo recoge desde toda la fila;
    aquí hacemos lo mismo y normalizamos el texto para el selector de DARKY.
    """
    text = ' '.join(str(value or '') for value in values)
    if not text.strip():
        return ''
    source_patterns = (
        (r'\b(?:BLU[ -]?RAY|BLURAY)\b', 'BluRay'),
        (r'\bBD\s*REMUX\b|\bBDREMUX\b', 'BDRemux'),
        (r'\bBDRIP\b', 'BDRip'),
        (r'\bBRRIP\b', 'BRRip'),
        (r'\bWEB\s*[- ]?\s*DL\b', 'WEB-DL'),
        (r'\bWEB\s*[- ]?\s*RIP\b|\bWEBRIP\b', 'WEBRip'),
        (r'\bMICROHD\b', 'microHD'),
        (r'\bHDRIP\b', 'HDRip'),
        (r'\bHDTV\b', 'HDTV'),
        (r'\bDVD\s*[- ]?\s*RIP\b|\bDVDRIP\b', 'DVDRip'),
        (r'\bREMUX\b', 'Remux'),
    )
    source = ''
    for pattern, label in source_patterns:
        if re.search(pattern, text, re.I):
            source = label
            break
    resolution_match = re.search(r'(?<![a-z0-9])(?:2160p|1080p|720p|480p|360p|4k|uhd)(?![a-z0-9])', text, re.I)
    resolution = resolution_match.group(0).lower() if resolution_match else ''
    if resolution in ('4k', 'uhd'):
        resolution = '2160p'
    parts = [part for part in (source, resolution) if part]
    return ' '.join(parts)


def _make_release(item, detail, row, kind, season, episode, search_title, expected_year):
    context = ' '.join((search_title, detail.get('title', ''), detail.get('format', ''),
                        row.get('row_text', ''), row.get('label', '')))
    if not _is_spanish_spain_release(context):
        return None
    table = row.get('table', '')
    quality = _quality(
        row.get('quality'), row.get('row_text'), row.get('label'),
        detail.get('format'), item.get('format'), detail.get('title')
    )
    if kind == 'movie':
        if table not in ('peliculas', 'pelicula'):
            return None
        if expected_year and detail.get('year') and expected_year != detail.get('year'):
            return None
        result_year = detail.get('year') or expected_year
        title_parts = [_base_series_title(search_title or detail.get('title') or 'Película')]
        if result_year:
            title_parts.append('(%s)' % result_year)
        if quality:
            title_parts.append(quality)
        title_parts.append('SPANISH')
    else:
        if table not in ('series', 'documentales', 'documental'):
            return None
        episode_range = row.get('episode_range')
        if not episode_range or not season or not episode:
            return None
        row_season, first, last = episode_range
        if row_season != int(season) or not (first <= int(episode) <= last):
            return None
        title_parts = [_base_series_title(search_title or detail.get('title') or 'Serie')]
        episode_label = ('S%02dE%02d-E%02d' % (row_season, first, last)
                         if last > first else 'S%02dE%02d' % (row_season, first))
        title_parts.append(episode_label)
        if quality:
            title_parts.append(quality)
        title_parts.append('SPANISH')
    release_title = ' '.join(part for part in title_parts if part)
    return {
        'name': 'DonTorrent',
        'title': release_title,
        'quality': quality,
        'url': '',
        '_provider': 'DonTorrent',
        '_dontorrent': True,
        '_dontorrent_base': item.get('base_url') or '',
        '_dontorrent_table': table,
        '_dontorrent_content_id': row.get('content_id'),
        '_dontorrent_detail_url': item.get('url'),
        '_dontorrent_title': release_title,
    }


# ---------------------------------------------------------------------------
# Búsqueda y lectura de fichas.
# ---------------------------------------------------------------------------
def _remaining_search_timeout(deadline, default= _HTTP_TIMEOUT):
    if deadline is None:
        return default
    remaining = deadline - time.monotonic()
    if remaining <= 0.05:
        raise DonTorrentError('Se alcanzó el límite de búsqueda de fuentes.')
    return min(float(default), max(0.1, remaining))


def _search_query(base, query, kind, search_generation=None, deadline=None):
    key = (base, kind, _normalise_text(query))
    if search_generation is None:
        with _CACHE_LOCK:
            search_generation = _SEARCH_GENERATION
    now = time.time()
    with _CACHE_LOCK:
        cached = (_SEARCH_CACHE.get(key)
                  if search_generation == _SEARCH_GENERATION else None)
        if cached and now < cached[0]:
            return [dict(item) for item in cached[1]]
        if cached:
            _SEARCH_CACHE.pop(key, None)
    session = _new_session(base)
    try:
        url = base.rstrip('/') + '/buscar'
        form = {'valor': query, 'Buscar': 'Buscar'}
        page, final_url = _request_html(session, url, data=form, referer=base.rstrip('/') + '/', timeout=_remaining_search_timeout(deadline))
        final_parts = urllib.parse.urlsplit(final_url)
        current_base = '%s://%s' % (final_parts.scheme, final_parts.netloc)
        parsed_items = _parse_search_results(page, current_base)
        expected_media = 'pelicula' if kind == 'movie' else 'serie'
        items = [item for item in parsed_items if item.get('media') == expected_media]
        xbmc.log(
            '[Darky] DonTorrent: POST /buscar query=%r, página=%d caracteres, fichas=%d, tipo=%s.' %
            (query, len(page or ''), len(items), expected_media), xbmc.LOGINFO
        )
        for item in items:
            item['base_url'] = current_base
            item['search_url'] = final_url
            item['relevance'] = _result_relevance(query, item.get('title'))
        items.sort(key=lambda item: item.get('relevance', 0), reverse=True)
        with _CACHE_LOCK:
            if search_generation == _SEARCH_GENERATION:
                _SEARCH_CACHE[key] = (time.time() + 180, [dict(item) for item in items])
        return items
    finally:
        try:
            session.close()
        except Exception:
            pass


def _search_with_variants(base, query, kind, search_generation=None, deadline=None):
    for attempt in [query] + _variantes_query(query):
        if deadline is not None and time.monotonic() >= deadline:
            break
        items = _search_query(base, attempt, kind, search_generation, deadline)
        if items:
            return items
    return []


def _detail_for(item, search_generation=None, deadline=None):
    url = item.get('url') or ''
    if search_generation is None:
        with _CACHE_LOCK:
            search_generation = _SEARCH_GENERATION
    now = time.time()
    ttl = 86400 if item.get('media') == 'pelicula' else 1800
    with _CACHE_LOCK:
        cached = (_DETAIL_CACHE.get(url)
                  if search_generation == _SEARCH_GENERATION else None)
        if cached and now < cached[0]:
            return cached[1]
        if cached:
            _DETAIL_CACHE.pop(url, None)
    base = item.get('base_url') or _base_url()
    session = _new_session(base)
    try:
        page, final_url = _request_html(
            session, url, referer=item.get('search_url') or base,
            timeout=_remaining_search_timeout(deadline)
        )
        detail = _parse_detail(page, item.get('media'))
        with _CACHE_LOCK:
            if search_generation == _SEARCH_GENERATION:
                _DETAIL_CACHE[url] = (time.time() + ttl, detail)
                if len(_DETAIL_CACHE) > 160:
                    for old_key in list(_DETAIL_CACHE.keys())[:40]:
                        _DETAIL_CACHE.pop(old_key, None)
        return detail
    finally:
        try:
            session.close()
        except Exception:
            pass


def fetch(kind, imdb_id, season=None, episode=None, info=None,
          search_generation=None, deadline=None):
    """Devuelve fuentes DonTorrent dentro del tiempo global asignado por DARKY."""
    if not enabled():
        xbmc.log('[Darky] DonTorrent: proveedor desactivado en ajustes.', xbmc.LOGINFO)
        return [], None
    if search_generation is None:
        with _CACHE_LOCK:
            search_generation = _SEARCH_GENERATION
    started = time.monotonic()
    try:
        names = _titles(info)
        xbmc.log(
            '[Darky] DonTorrent: inicio de búsqueda tipo=%s títulos=%r temporada=%r episodio=%r.' %
            (kind, names, season, episode), xbmc.LOGINFO
        )
        if not names:
            message = 'DonTorrent: TMDb no ha proporcionado un título para buscar.'
            xbmc.log('[Darky] ' + message, xbmc.LOGWARNING)
            return [], message
        if deadline is not None and time.monotonic() >= deadline:
            return [], None
        base = _base_url(deadline=deadline)
        xbmc.log('[Darky] DonTorrent: dominio de búsqueda %s.' % base, xbmc.LOGINFO)
        expected_year = _release_year(info) if kind == 'movie' else ''
        all_results, errors, seen = [], [], set()
        refreshed_domain = False
        for query in names:
            try:
                candidates = _search_with_variants(
                    base, query, kind, search_generation, deadline
                )
                xbmc.log(
                    '[Darky] DonTorrent: consulta %r -> %d fichas candidatas.' %
                    (query, len(candidates)), xbmc.LOGINFO
                )
            except Exception as exc:
                xbmc.log('[Darky] DonTorrent: error de búsqueda para %r: %s' % (query, exc),
                         xbmc.LOGWARNING)
                # Si el dominio guardado ha dejado de responder, fuerza una
                # detección nueva y repite la búsqueda una sola vez.
                if not refreshed_domain:
                    refreshed_domain = True
                    refreshed = _discover_base_url(force=True, deadline=deadline)
                    if refreshed and refreshed.rstrip('/') != base.rstrip('/'):
                        try:
                            base = refreshed
                            candidates = _search_with_variants(base, query, kind, search_generation, deadline)
                        except Exception as retry_exc:
                            errors.append(str(retry_exc))
                            continue
                    else:
                        errors.append(str(exc))
                        continue
                else:
                    errors.append(str(exc))
                    continue
            for candidate in candidates:
                if candidate['url'] in seen:
                    continue
                seen.add(candidate['url'])
                if candidate.get('relevance', 0) >= 0.45:
                    all_results.append(candidate)
        if deadline is not None and time.monotonic() >= deadline:
            return [], None
        if not all_results:
            message = ('DonTorrent: no se encontraron coincidencias.' if not errors
                       else 'DonTorrent: ' + errors[0])
            xbmc.log('[Darky] %s' % message, xbmc.LOGWARNING if errors else xbmc.LOGINFO)
            return [], message
        all_results.sort(key=lambda item: item.get('relevance', 0), reverse=True)
        all_results = all_results[:12]
        output = []
        from concurrent.futures import ThreadPoolExecutor, wait, ALL_COMPLETED
        detail_pool = ThreadPoolExecutor(max_workers=min(4, len(all_results)))
        detail_futures = {
            detail_pool.submit(_detail_for, item, search_generation, deadline): item
            for item in all_results
        }
        detail_pending = set()
        try:
            detail_timeout = None
            if deadline is not None:
                detail_timeout = max(0.0, deadline - time.monotonic() - 0.10)
            detail_done, detail_pending = wait(
                tuple(detail_futures.keys()), timeout=detail_timeout,
                return_when=ALL_COMPLETED
            )
            for future in detail_pending:
                future.cancel()
            for future, candidate in detail_futures.items():
                if future not in detail_done or future.cancelled():
                    continue
                try:
                    detail = future.result()
                    xbmc.log(
                        '[Darky] DonTorrent: ficha %r -> %d enlaces protegidos.' %
                        (candidate.get('title') or 'sin título', len(detail.get('rows') or [])),
                        xbmc.LOGINFO
                    )
                    for row in (detail.get('rows') or []):
                        release = _make_release(
                            candidate, detail, row, kind,
                            int(season or 0), int(episode or 0),
                            candidate.get('title') or detail.get('title'), expected_year
                        )
                        if release:
                            release['_dontorrent_base'] = candidate.get('base_url') or base
                            output.append(release)
                except Exception as exc:
                    errors.append('%s: %s' % (candidate.get('title') or 'Ficha', exc))
        finally:
            detail_pool.shutdown(wait=False)
        unique, fingerprints = [], set()
        for item in output:
            key = (item.get('_dontorrent_table'), item.get('_dontorrent_content_id'))
            if key not in fingerprints:
                fingerprints.add(key)
                unique.append(item)
        xbmc.log('[Darky] DonTorrent (scraper DarkyTorrent): %d fuentes compatibles en %.2fs.' %
                 (len(unique), time.monotonic() - started), xbmc.LOGINFO)
        if deadline is not None and time.monotonic() >= deadline:
            return unique, None
        if not unique and errors:
            return [], 'DonTorrent: ' + errors[0]
        return unique, None
    except Exception as exc:
        if deadline is not None and time.monotonic() >= deadline:
            return [], None
        xbmc.log('[Darky] DonTorrent: %s' % exc, xbmc.LOGWARNING)
        return [], 'DonTorrent: %s' % exc


# ---------------------------------------------------------------------------
# Resolución del torrent: usa el protocolo real de scraper_dontorrent.py.
# ---------------------------------------------------------------------------
def _profile_dir():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    if not os.path.isdir(profile):
        os.makedirs(profile, exist_ok=True)
    folder = os.path.join(profile, 'darkytorrent_cache')
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    return folder



def clear_search_cache():
    """Limpia resultados y fichas al iniciar una nueva búsqueda de fuentes."""
    global _SEARCH_GENERATION
    with _CACHE_LOCK:
        _SEARCH_GENERATION += 1
        _SEARCH_CACHE.clear()
        _DETAIL_CACHE.clear()
        return _SEARCH_GENERATION


def clear_temporary_cache():
    """Limpia temporales exclusivos de DarkyTorrent al entrar en DARKY.

    No toca ajustes, bibliotecas ni cachés de otros proveedores. Si Kodi está
    reproduciendo vídeo, aplaza la limpieza para no borrar un .torrent que
    Elementum pudiera seguir necesitando durante la sesión activa.
    """
    global _SEARCH_GENERATION
    with _CACHE_LOCK:
        _SEARCH_GENERATION += 1
        _SEARCH_CACHE.clear()
        _DETAIL_CACHE.clear()
        _RESOLVE_CACHE.clear()

    try:
        if xbmc.Player().isPlaying():
            xbmc.log('[Darky] DarkyTorrent: limpieza aplazada porque hay una reproducción activa.', xbmc.LOGINFO)
            return 0
    except Exception:
        pass

    removed = 0
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))

    # Cache de URLs/torrents: carpeta actual y nombres de versiones anteriores.
    for dirname in ('darkytorrent_cache', 'dontorrent_cache'):
        folder = os.path.join(profile, dirname)
        if os.path.isdir(folder):
            try:
                for walk_root, dirs, files in os.walk(folder):
                    removed += len(files)
                shutil.rmtree(folder)
            except Exception as exc:
                xbmc.log('[Darky] DarkyTorrent: no se pudo limpiar %s: %s' % (dirname, exc), xbmc.LOGWARNING)

    # Cookies anti-bot y restos de escritura: no son ajustes del proveedor.
    for filename in (
        'darkytorrent_anubis_cache.json',
        'darkytorrent_anubis_cache.json.tmp',
        'dontorrent_anubis_cache.json',
        'dontorrent_anubis_cache.json.tmp',
    ):
        path = os.path.join(profile, filename)
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        except Exception as exc:
            xbmc.log('[Darky] DarkyTorrent: no se pudo borrar %s: %s' % (filename, exc), xbmc.LOGDEBUG)

    # Archivos .torrent creados por DARKY en special://temp. Se admite el
    # prefijo antiguo para retirar residuos de versiones previas.
    temp_dir = xbmcvfs.translatePath('special://temp/')
    try:
        for filename in os.listdir(temp_dir):
            low = filename.lower()
            if not low.startswith(('darkytorrent_dontorrent_', 'darky_dontorrent_')):
                continue
            path = os.path.join(temp_dir, filename)
            try:
                if os.path.isfile(path) and low.endswith(('.torrent', '.tmp', '.part')):
                    os.remove(path)
                    removed += 1
            except Exception as exc:
                xbmc.log('[Darky] DarkyTorrent: no se pudo borrar temporal %s: %s' % (filename, exc), xbmc.LOGDEBUG)
    except Exception as exc:
        xbmc.log('[Darky] DarkyTorrent: no se pudo revisar la carpeta temporal: %s' % exc, xbmc.LOGDEBUG)

    xbmc.log('[Darky] DarkyTorrent: limpieza automática completada (%d elementos).' % removed, xbmc.LOGINFO)
    return removed

def _resolve_cache_file():
    return os.path.join(_profile_dir(), 'darkytorrent_resolve_cache.json')


def _resolve_cache_get(base, table, content_id):
    key = '%s|%s|%s' % (base, table, content_id)
    now = time.time()
    with _CACHE_LOCK:
        entry = _RESOLVE_CACHE.get(key)
        if entry and now - entry.get('t', 0) < _RESOLVE_CACHE_TTL:
            return entry.get('u')
    try:
        with open(_resolve_cache_file(), 'r', encoding='utf-8') as stream:
            data = json.load(stream) or {}
        entry = data.get(key)
        if entry and now - float(entry.get('t') or 0) < _RESOLVE_CACHE_TTL:
            with _CACHE_LOCK:
                _RESOLVE_CACHE[key] = entry
            return entry.get('u')
    except Exception:
        pass
    return None


def _resolve_cache_put(base, table, content_id, url):
    key = '%s|%s|%s' % (base, table, content_id)
    now = time.time()
    with _CACHE_LOCK:
        _RESOLVE_CACHE[key] = {'u': url, 't': now}
    try:
        path = _resolve_cache_file()
        data = {}
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as stream:
                data = json.load(stream) or {}
        data = {k: v for k, v in data.items()
                if now - float(v.get('t') or 0) < _RESOLVE_CACHE_TTL}
        data[key] = {'u': url, 't': now}
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:
        xbmc.log('[Darky] DonTorrent: no se pudo guardar caché de descargas: %s' % exc, xbmc.LOGDEBUG)


def _dl_pow(challenge, difficulty=3, max_nonce=10000000):
    challenge = str(challenge or '')
    if not challenge:
        raise DonTorrentError('DonTorrent no devolvió el reto de descarga.')
    try:
        difficulty = int(difficulty)
    except Exception:
        difficulty = 3
    difficulty = max(1, min(6, difficulty))
    target = '0' * difficulty
    encoded = challenge.encode('utf-8')
    for nonce in range(max_nonce + 1):
        if hashlib.sha256(encoded + str(nonce).encode('ascii')).hexdigest().startswith(target):
            return nonce
    raise DonTorrentError('No se pudo resolver el reto SHA-256 dentro del límite de intentos.')


def _get_download_url(base, table, content_id, referer, session):
    api_url = base.rstrip('/') + '/api_validate_pow.php'
    # Este es el contrato utilizado por el scraper de DarkyTorrent: primero
    # generate con content_id/tabla, después validate con challenge/nonce.
    generated, final_api_url = _api_json(session, api_url, {
        'action': 'generate',
        'content_id': int(content_id),
        'tabla': table,
    }, referer)
    if str(generated.get('status') or '').lower() in ('captcha_required', 'captcha', 'blocked'):
        raise DonTorrentError('DonTorrent requiere una verificación manual para esta descarga.')
    if not generated.get('success'):
        raise DonTorrentError(str(generated.get('error') or generated.get('message') or 'DonTorrent no generó el reto de descarga.'))
    challenge = generated.get('challenge')
    nonce = _dl_pow(challenge, generated.get('difficulty', 3))
    validated, final_api_url = _api_json(session, final_api_url or api_url, {
        'action': 'validate',
        'challenge': challenge,
        'nonce': nonce,
    }, referer)
    status = str(validated.get('status') or '').lower()
    if status in ('captcha_required', 'captcha', 'blocked') or validated.get('captcha_image'):
        raise DonTorrentError('DonTorrent requiere un captcha o una verificación manual.')
    if not validated.get('success'):
        raise DonTorrentError(str(validated.get('error') or validated.get('message') or 'DonTorrent no autorizó la descarga.'))
    torrent_url = validated.get('download_url')
    if not torrent_url:
        raise DonTorrentError('DonTorrent no devolvió el enlace de descarga.')
    torrent_url = urllib.parse.urljoin(final_api_url or base + '/', str(torrent_url))
    parsed = urllib.parse.urlsplit(torrent_url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise DonTorrentError('DonTorrent devolvió una dirección de descarga no segura.')
    return torrent_url


def _save_torrent(raw, table, content_id):
    if not raw or len(raw) < 100 or raw[:1] != b'd' or b'<html' in raw[:500].lower():
        raise DonTorrentError('DonTorrent no devolvió un archivo .torrent válido.')
    # Igual que DarkyTorrent: el .torrent de reproducción se guarda en la carpeta
    # temporal de Kodi (special://temp), que es accesible para Elementum tanto
    # en Windows como en Android. La caché de URLs sigue en el perfil de DARKY.
    folder = xbmcvfs.translatePath('special://temp/')
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    cutoff = time.time() - (3 * 24 * 60 * 60)
    try:
        for name in os.listdir(folder):
            if not name.lower().startswith(('darkytorrent_dontorrent_', 'darky_dontorrent_')):
                continue
            path = os.path.join(folder, name)
            try:
                if name.lower().endswith('.torrent') and os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                    os.remove(path)
            except Exception:
                pass
    except Exception:
        pass
    safe_table = re.sub(r'[^a-z0-9_-]', '', str(table).lower()) or 'torrent'
    safe_id = re.sub(r'[^0-9]', '', str(content_id)) or str(int(time.time()))
    path = os.path.join(folder, 'darkytorrent_dontorrent_%s_%s_%s.torrent' % (safe_table, safe_id, int(time.time())))
    with open(path, 'wb') as stream:
        stream.write(raw)
    return path


def resolve_download(item):
    """Obtiene el .torrent y devuelve la ruta de archivo nativa para Elementum."""
    if not isinstance(item, dict) or not item.get('_dontorrent'):
        raise DonTorrentError('La fuente DonTorrent no contiene los datos necesarios.')
    base = (item.get('_dontorrent_base') or _base_url()).rstrip('/')
    table = str(item.get('_dontorrent_table') or '').strip().lower()
    content_id = str(item.get('_dontorrent_content_id') or '').strip()
    referer = item.get('_dontorrent_detail_url') or base + '/'
    if table not in ('peliculas', 'pelicula', 'series', 'documentales', 'documental') or not content_id.isdigit():
        raise DonTorrentError('El identificador de descarga de DonTorrent no es válido.')

    session = _new_session(base)
    try:
        torrent_url = _resolve_cache_get(base, table, content_id)
        was_cached = bool(torrent_url)
        if not torrent_url:
            torrent_url = _get_download_url(base, table, content_id, referer, session)
            _resolve_cache_put(base, table, content_id, torrent_url)

        try:
            raw, final_url, content_type = _request(
                session, 'GET', torrent_url, referer=referer,
                timeout=25, max_bytes=_MAX_TORRENT_BYTES,
                allow_anubis=True, allow_external_redirect=True
            )
            path = _save_torrent(raw, table, content_id)
        except DonTorrentError:
            if not was_cached:
                raise
            # Si el enlace cacheado ya no sirve, se renueva una sola vez con la API.
            key = '%s|%s|%s' % (base, table, content_id)
            with _CACHE_LOCK:
                _RESOLVE_CACHE.pop(key, None)
            try:
                cache_file = _resolve_cache_file()
                with open(cache_file, 'r', encoding='utf-8') as stream:
                    data = json.load(stream) or {}
                data.pop(key, None)
                with open(cache_file, 'w', encoding='utf-8') as stream:
                    json.dump(data, stream)
            except Exception:
                pass
            torrent_url = _get_download_url(base, table, content_id, referer, session)
            _resolve_cache_put(base, table, content_id, torrent_url)
            raw, final_url, content_type = _request(
                session, 'GET', torrent_url, referer=referer,
                timeout=25, max_bytes=_MAX_TORRENT_BYTES,
                allow_anubis=True, allow_external_redirect=True
            )
            path = _save_torrent(raw, table, content_id)

        # Elementum recibe en el parámetro "uri" la ruta local nativa, no una
        # URI file://. En Windows, file:///C:/... termina llegando literalmente
        # a CreateFile() y falla; en Android también es más seguro entregar la
        # ruta absoluta devuelta por el sistema de archivos de Kodi.
        local_path = os.path.normpath(os.path.abspath(path))
        if not os.path.isfile(local_path):
            raise DonTorrentError('El archivo torrent se descargó, pero no está disponible en el almacenamiento local.')
        try:
            torrent_size = os.path.getsize(local_path)
        except Exception:
            torrent_size = 0
        if torrent_size < 100:
            raise DonTorrentError('El archivo torrent local está vacío o incompleto.')
        xbmc.log('[Darky] DonTorrent (scraper DarkyTorrent): torrent preparado para %s/%s (%d bytes).' %
                 (table, content_id, torrent_size), xbmc.LOGINFO)
        return local_path
    finally:
        try:
            session.close()
        except Exception:
            pass
