# -*- coding: utf-8 -*-
"""Catálogo cifrado publicado en GitHub (u otros espejos) por Nebula Manager.

Lo mismo que manager/internal/catsync, del lado del addon:

- Manifiesto firmado (Ed25519) con la clave de datos envuelta para cada código de acceso.
- Segmentos (rangos de ID, inmutables) y deltas (cambios desde la última compactación), cifrados con
  AES-128-CTR + HMAC-SHA256 y comprimidos con zlib.
- Solo se descarga lo que falta: el manifiesto (KB), los deltas nuevos y los segmentos que hayan cambiado.

No necesita nada que el addon no tenga ya (AES-CTR de crypto_ctr, hashlib, hmac, zlib, requests).
"""

import base64
import hashlib
import hmac
import io
import json
import os
import random
import re
import sqlite3
import struct
import tarfile
import time
import zlib

import requests

import crypto_ctr

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
BOOT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sync.json")
_GITLAB_RAW_RE = re.compile(r"^(https?://[^/]+/.+/([^/]+))/-/raw/([^/]+)/?$")
_MAX_429_WAIT_SEC = 25.0
_GITLAB_MIN_GAP_SEC = 0.35


def _sleep_cancelable(seconds, cancel_cb=None):
    deadline = time.monotonic() + max(0.0, float(seconds))
    while True:
        if cancel_cb and cancel_cb():
            raise SyncCancelled("Cancelado")
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.25, left))


def _retry_after_seconds(resp):
    raw = (resp.headers.get("Retry-After") or "").strip()
    if raw:
        try:
            return max(1.0, float(raw))
        except ValueError:
            pass
    reset = (resp.headers.get("RateLimit-Reset") or resp.headers.get("ratelimit-reset") or "").strip()
    if reset:
        try:
            return max(1.0, float(reset) - time.time())
        except ValueError:
            pass
    return 10.0


def _format_rate_limit_error(wait_sec):
    mins = max(1, int((wait_sec + 59) // 60))
    return SyncError(f"Límite de peticiones de GitLab alcanzado; espera {mins} min e inténtalo de nuevo")


def _gitlab_archive_url(base):
    m = _GITLAB_RAW_RE.match((base or "").strip())
    if not m:
        return None
    prefix, repo, branch = m.group(1), m.group(2), m.group(3)
    return f"{prefix}/-/archive/{branch}/{repo}-{branch}.tar.gz"


def _request_with_retry(session, url, timeout, headers=None, cancel_cb=None, stream=False, min_gap=0.0, pacing_state=None):
    for attempt in range(3):
        if cancel_cb and cancel_cb():
            raise SyncCancelled("Cancelado")
        if min_gap > 0 and pacing_state is not None:
            now = time.monotonic()
            wait = min_gap - (now - pacing_state.get("last", 0.0))
            if wait > 0:
                _sleep_cancelable(wait, cancel_cb)
            pacing_state["last"] = time.monotonic()
        try:
            kwargs = {"timeout": timeout}
            if headers is not None:
                kwargs["headers"] = headers
            if stream:
                kwargs["stream"] = True
            r = session.get(url, **kwargs)
        except requests.RequestException as exc:
            raise SyncError(f"No se pudo descargar ({exc})") from exc
        if r.status_code == 429:
            wait_sec = _retry_after_seconds(r)
            try:
                r.close()
            except Exception:
                pass
            if wait_sec > _MAX_429_WAIT_SEC or attempt >= 2:
                raise _format_rate_limit_error(wait_sec)
            _sleep_cancelable(wait_sec, cancel_cb)
            continue
        return r
    raise _format_rate_limit_error(60)


class SyncError(Exception):
    pass


class SyncCancelled(SyncError):
    pass


# =============================================================================
# Ed25519 (solo verificar), RFC 8032, en Python puro
# =============================================================================
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _recover_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _I % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_BY = 4 * pow(5, _P - 2, _P) % _P
_BX = _recover_x(_BY, 0)
_B = (_BX, _BY, 1, _BX * _BY % _P)


def _add(p, q):
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(s, p):
    q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _decompress(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _equal(p, q):
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (p[1] * q[2] - q[1] * p[2]) % _P == 0


def ed25519_verify(pub, msg, sig):
    if len(pub) != 32 or len(sig) != 64:
        return False
    a = _decompress(pub)
    r = _decompress(sig[:32])
    if a is None or r is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % _L
    return _equal(_mul(s, _B), _add(r, _mul(h, a)))


# =============================================================================
# Sobres
# =============================================================================
def _hm(key, *parts):
    h = hmac.new(key, digestmod=hashlib.sha256)
    for p in parts:
        h.update(p)
    return h.digest()


def derive(k):
    return _hm(k, b"nbx/enc")[:16], _hm(k, b"nbx/mac")


def _ctr(key, iv, data):
    stream = crypto_ctr.create_ctr_stream(key.hex(), iv.hex())
    try:
        return stream.decrypt(data)
    finally:
        stream.close()


def open_box(keys, box):
    enc, mac = keys
    if len(box) < 32:
        raise SyncError("Archivo dañado")
    iv, ct, tag = box[:16], box[16:-16], box[-16:]
    if not hmac.compare_digest(_hm(mac, iv, ct)[:16], tag):
        raise SyncError("Archivo dañado o clave incorrecta")
    return _ctr(enc, iv, ct)


def unpack(plain):
    if len(plain) < 4:
        raise SyncError("Archivo dañado")
    n = struct.unpack(">I", plain[:4])[0]
    if n > len(plain) - 4:
        raise SyncError("Archivo dañado")
    return zlib.decompress(plain[4:4 + n])


# =============================================================================
# Códigos
# =============================================================================
def normalize_code(code):
    c = (code or "").strip().upper().replace("-", "").replace(" ", "")
    return c.replace("0", "O").replace("1", "I").replace("8", "B")


def slot_keys(code):
    c = normalize_code(code).encode()
    return _hm(c, b"nbx/slot-id")[:6].hex(), derive(_hm(c, b"nbx/slot-key"))


def load_bootstrap():
    """Huella, espejos, código opcional y URLs de clave diaria (resources/sync.json)."""
    try:
        with open(BOOT_FILE, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("f") and d.get("m"):
            return {
                "f": str(d["f"]),
                "m": [str(x) for x in d["m"]],
                "c": normalize_code(d.get("c") or ""),
                "ku": [str(x) for x in (d.get("ku") or []) if x],
            }
    except (OSError, ValueError):
        pass
    return None


def fetch_remote_code(key_urls, fpr, timeout=20, session=None, cancel_cb=None):
    """Descarga key.json firmado con Ed25519 desde las URLs de clave diaria y devuelve el código más reciente."""
    if not key_urls:
        raise SyncError("No hay URLs configuradas para obtener la clave del catálogo")
    s = session or requests.Session()
    headers = {"User-Agent": USER_AGENT}
    best_code, best_ts, last_err = None, -1, None
    stamp = str(int(time.time() // 60))
    for raw_url in list(key_urls):
        if cancel_cb and cancel_cb():
            raise SyncCancelled("Cancelado")
        url = raw_url + ("&" if "?" in raw_url else "?") + "_=" + stamp
        try:
            r = _request_with_retry(s, url, timeout=timeout, headers=headers, cancel_cb=cancel_cb)
        except SyncCancelled:
            raise
        except SyncError as exc:
            last_err = exc
            continue
        if r.status_code != 200:
            last_err = SyncError(f"No se pudo descargar la clave (HTTP {r.status_code})")
            continue
        try:
            payload = _verify_manifest(r.content, fpr)
            code = normalize_code(payload.get("c") or "")
            if len(code) != 20 or any(ch not in B32 for ch in code):
                raise SyncError("La clave recibida no tiene un formato válido")
            ts = int(payload.get("ts") or 0)
        except (SyncError, ValueError, TypeError) as exc:
            last_err = exc
            continue
        if best_code is None or ts > best_ts:
            best_code, best_ts = code, ts
    if not best_code:
        raise last_err if isinstance(last_err, SyncError) else SyncError("No se pudo obtener la clave diaria del catálogo")
    return best_code


def parse_code(text):
    """Acepta el código corto (20 caracteres) o el largo «NBX1:…». Devuelve (código, bootstrap o None)."""
    t = (text or "").strip()
    if t.upper().startswith("NBX1:"):
        raw = t[5:].strip()
        try:
            d = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise SyncError("El código largo no es válido") from exc
        code = normalize_code(d.get("c") or "")
        boot = {"f": str(d.get("f") or ""), "m": [str(x) for x in (d.get("m") or [])]}
        if len(code) != 20 or not boot["f"] or not boot["m"]:
            raise SyncError("El código largo no es válido")
        return code, boot
    code = normalize_code(t)
    if len(code) != 20 or any(ch not in B32 for ch in code):
        raise SyncError("El código tiene que tener 20 letras y números (p. ej. ABCD-EFGH-IJKL-MNOP-QRST)")
    return code, None


# =============================================================================
# Descargas
# =============================================================================
class Fetcher:
    def __init__(self, bases, timeout=30, session=None, cancel_cb=None):
        self.bases = [b if b.endswith("/") else b + "/" for b in bases if b]
        random.shuffle(self.bases)
        self.timeout = timeout
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT})
        self.cancel_cb = cancel_cb
        self.bytes = 0
        self._pacing = {}
        self._archive_cache = {}

    def get_one(self, base, path, fresh=False):
        if self.cancel_cb and self.cancel_cb():
            raise SyncCancelled("Cancelado")
        url = base + path
        if fresh:
            url += ("&" if "?" in url else "?") + "_=" + str(int(time.time() // 60))
        min_gap = _GITLAB_MIN_GAP_SEC if _gitlab_archive_url(base) else 0.0
        pacing_state = self._pacing.setdefault(base, {})
        r = _request_with_retry(
            self.s, url, timeout=self.timeout, cancel_cb=self.cancel_cb,
            min_gap=min_gap, pacing_state=pacing_state,
        )
        if r.status_code != 200:
            raise SyncError(f"No se pudo descargar (HTTP {r.status_code})")
        self.bytes += len(r.content)
        return r.content

    def get_cached(self, path):
        return self._archive_cache.get(path)

    def prefetch_archive(self, progress_cb=None):
        """Descarga el archivo .tar.gz del repositorio GitLab en una sola petición para evitar rate limits."""
        for base in list(self.bases):
            arch_url = _gitlab_archive_url(base)
            if not arch_url:
                continue
            try:
                r = _request_with_retry(
                    self.s, arch_url, timeout=max(self.timeout, 60),
                    cancel_cb=self.cancel_cb, stream=True,
                    min_gap=_GITLAB_MIN_GAP_SEC, pacing_state=self._pacing.setdefault(base, {}),
                )
            except SyncCancelled:
                raise
            except SyncError:
                continue
            if r.status_code != 200:
                try:
                    r.close()
                except Exception:
                    pass
                continue
            buf = io.BytesIO()
            total_len = 0
            try:
                total_len = int(r.headers.get("Content-Length") or 0)
            except ValueError:
                total_len = 0
            try:
                for chunk in r.iter_content(chunk_size=65536):
                    if self.cancel_cb and self.cancel_cb():
                        raise SyncCancelled("Cancelado")
                    if not chunk:
                        continue
                    buf.write(chunk)
                    if progress_cb and total_len > 0:
                        pct = min(45, 5 + int(40 * buf.tell() / total_len))
                        progress_cb(pct, "Descargando paquete del catálogo…")
            except requests.RequestException:
                continue
            finally:
                try:
                    r.close()
                except Exception:
                    pass
            raw = buf.getvalue()
            self.bytes += len(raw)
            loaded = 0
            try:
                with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
                    for member in tf.getmembers():
                        if not member.isfile():
                            continue
                        parts = member.name.split("/", 1)
                        rel = parts[1] if len(parts) == 2 else parts[0]
                        if rel.startswith("o/"):
                            fh = tf.extractfile(member)
                            if fh is not None:
                                self._archive_cache[rel] = fh.read()
                                loaded += 1
            except (tarfile.TarError, OSError, EOFError):
                continue
            if loaded > 0:
                self.prefer(base)
                return loaded
        return 0

    def prefer(self, base):
        if base in self.bases:
            self.bases.remove(base)
            self.bases.insert(0, base)

    def get(self, path, fresh=False):
        last = None
        for base in list(self.bases):
            try:
                data = self.get_one(base, path, fresh)
            except SyncCancelled:
                raise
            except SyncError as exc:
                last = str(exc)
                continue
            self.prefer(base)  # el que funciona, primero la próxima vez
            return data
        raise SyncError(last or "No se pudo descargar (sin espejos)")


def _verify_manifest(raw, fpr):
    try:
        outer = json.loads(raw.decode("utf-8"))
        p = base64.b64decode(outer["p"])
        sig = base64.b64decode(outer["s"])
        pub = base64.b64decode(outer["k"])
    except (ValueError, KeyError, UnicodeDecodeError) as exc:
        raise SyncError("El índice del catálogo no es válido") from exc
    if hashlib.sha256(pub).digest()[:8].hex() != fpr:
        raise SyncError("El índice no es de este catálogo")
    if not ed25519_verify(pub, p, sig):
        raise SyncError("La firma del índice no es válida")
    return json.loads(p.decode("utf-8"))


def read_manifest(fetcher, fpr, code):
    """Pide el índice a todos los espejos y se queda con el más reciente que tenga la firma buena.

    Un espejo con caché (jsDelivr) puede servir uno viejo un rato: así no se usa si otro ya tiene el nuevo.
    """
    best, best_base, last = None, None, None
    for base in list(fetcher.bases):
        try:
            head = _verify_manifest(fetcher.get_one(base, fpr, fresh=True), fpr)
        except SyncCancelled:
            raise
        except (SyncError, ValueError) as exc:
            last = exc
            continue
        if best is None or (int(head.get("t") or 0), int(head.get("q") or 0)) > (int(best.get("t") or 0), int(best.get("q") or 0)):
            best, best_base = head, base
    if best is None:
        raise last if isinstance(last, SyncError) else SyncError("No se pudo descargar el índice del catálogo")
    fetcher.prefer(best_base)
    head = best
    slot, sk = slot_keys(code)
    wrap = (head.get("w") or {}).get(slot)
    if not wrap:
        raise SyncError("Código no válido o revocado")
    data_key = open_box(sk, base64.b64decode(wrap))
    keys = derive(data_key)
    body = json.loads(unpack(open_box(keys, base64.b64decode(head["b"]))).decode("utf-8"))
    return head, body, keys


def fetch_object(fetcher, keys, ref):
    rel = "o/" + ref["n"]
    box = fetcher.get_cached(rel)
    if box is not None and hashlib.sha256(box).digest()[:16].hex() == ref["h"]:
        return json.loads(unpack(open_box(keys, box)).decode("utf-8"))
    box = fetcher.get(rel)
    if hashlib.sha256(box).digest()[:16].hex() != ref["h"]:
        raise SyncError("Un archivo del catálogo no coincide (espejo dañado)")
    return json.loads(unpack(open_box(keys, box)).decode("utf-8"))


# =============================================================================
# Base de datos local (las mismas tablas que importa el .sql)
# =============================================================================
def _q(name):
    if not name.replace("_", "").isalnum():
        raise SyncError("Nombre de tabla no válido")
    return '"' + name + '"'


def _create_tables(conn, schema):
    for t in schema:
        cols = []
        for c in t["cols"]:
            typ = "INTEGER PRIMARY KEY" if c == "id" else ""
            cols.append(f"{_q(c)} {typ}".strip())
        conn.execute(f"CREATE TABLE IF NOT EXISTS {_q(t['name'])} ({', '.join(cols)})")
    names = [t["name"] for t in schema]
    conn.execute(f"CREATE INDEX IF NOT EXISTS _nebula_titles_mt_title ON {_q(names[0])} (media_type, title COLLATE NOCASE)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS _nbx_titles_tmdb ON {_q(names[0])} (media_type, tmdb_id)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS _nbx_movie_title ON {_q(names[1])} (title_id)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS _nbx_ep_title ON {_q(names[2])} (title_id, season, episode)")
    conn.execute("CREATE TABLE IF NOT EXISTS _nebula_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def _insert(conn, t, rows):
    if not rows:
        return
    ph = ", ".join("?" * len(t["cols"]))
    conn.executemany(f"INSERT OR REPLACE INTO {_q(t['name'])} VALUES ({ph})", [tuple(r) for r in rows])


def _apply_segment(conn, schema, seg):
    t = schema[seg["t"]]
    lo = seg["k"] * t["seg"]
    conn.execute(f"DELETE FROM {_q(t['name'])} WHERE id >= ? AND id < ?", (lo, lo + t["seg"]))
    _insert(conn, t, seg["r"])


def _apply_delta(conn, schema, delta, dirty):
    for ti, rows in delta.get("u") or []:
        t = schema[ti]
        _insert(conn, t, rows)
        for r in rows:
            dirty.add(f"{ti}:{int(r[0]) // t['seg']}")
    for ti, ids in delta.get("d") or []:
        t = schema[ti]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            conn.execute(f"DELETE FROM {_q(t['name'])} WHERE id IN ({', '.join('?' * len(chunk))})", chunk)
        for i in ids:
            dirty.add(f"{ti}:{int(i) // t['seg']}")


def _counts(conn, schema):
    tt, tm, te = (_q(t["name"]) for t in schema)
    movies = conn.execute(
        f"SELECT COUNT(*) FROM {tt} t WHERE t.media_type = 'movie' AND EXISTS (SELECT 1 FROM {tm} l WHERE l.title_id = t.id)"
    ).fetchone()[0]
    series = conn.execute(
        f"SELECT COUNT(*) FROM {tt} t WHERE t.media_type = 'series' AND EXISTS (SELECT 1 FROM {te} l WHERE l.title_id = t.id)"
    ).fetchone()[0]
    links = conn.execute(f"SELECT (SELECT COUNT(*) FROM {tm}) + (SELECT COUNT(*) FROM {te})").fetchone()[0]
    return movies, series, links


def _read_meta(db_path):
    if not os.path.exists(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path)
        try:
            return dict(conn.execute("SELECT key, value FROM _nebula_meta").fetchall())
        finally:
            conn.close()
    except sqlite3.Error:
        return None


# =============================================================================
# Sincronizar
# =============================================================================
def sync(db_path, code, boot, progress_cb=None, extra_meta=None, session=None):
    """Pone al día `db_path`. Devuelve (meta, resumen); resumen = None si no había nada nuevo.

    progress_cb(pct, texto) puede devolver False para cancelar.
    """
    def progress(pct, text):
        if progress_cb and progress_cb(int(pct), text) is False:
            raise SyncCancelled("Cancelado")

    local = _read_meta(db_path) or {}
    try:
        saved_mirrors = json.loads(local.get("nbx_mirrors") or "[]")
    except ValueError:
        saved_mirrors = []
    bases = list(dict.fromkeys(list(boot.get("m") or []) + (saved_mirrors if local.get("nbx_fpr") == boot["f"] else [])))
    fetcher = Fetcher(bases, session=session)
    key_urls = list(boot.get("ku") or [])
    active_code = normalize_code(code) or normalize_code(local.get("nbx_code") or "")

    progress(2, "Comprobando el catálogo…")
    if not active_code:
        if not key_urls:
            raise SyncError("No hay código de catálogo disponible")
        active_code = fetch_remote_code(key_urls, boot["f"], session=session)

    try:
        head, body, keys = read_manifest(fetcher, boot["f"], active_code)
    except SyncError as exc:
        if "Código no válido o revocado" in str(exc) and key_urls:
            progress(3, "Obteniendo nueva clave del catálogo…")
            fresh_code = fetch_remote_code(key_urls, boot["f"], session=session)
            active_code = fresh_code
            head, body, keys = read_manifest(fetcher, boot["f"], active_code)
        else:
            raise
    if local.get("source_type") == "nbx" and local.get("nbx_fpr") == boot["f"]:
        try:
            if int(head.get("t") or 0) < int(local.get("nbx_t") or 0):
                return local, None  # todos los espejos tienen uno más viejo que el nuestro: nada que hacer
        except ValueError:
            pass
    schema = body["schema"]
    for i, t in enumerate(schema):
        t["i"] = i

    same = (
        local.get("source_type") == "nbx"
        and local.get("nbx_fpr") == boot["f"]
        and local.get("nbx_gen") == str(body["g"])
        and local.get("nbx_v") == str(body["v"])
    )
    try:
        local_segs = json.loads(local.get("nbx_segs") or "{}") if same else {}
        dirty = set(json.loads(local.get("nbx_dirty") or "[]")) if same else set()
    except ValueError:
        same, local_segs, dirty = False, {}, set()
    local_comp = int(local.get("nbx_comp") or -1) if same else -1
    local_q = int(local.get("nbx_q") or 0) if same else 0

    body["seg"] = body.get("seg") or []
    body["dl"] = body.get("dl") or []
    want = {f"{s['t']}:{s['k']}": s for s in body["seg"]}
    if body["c"] != local_comp:
        need = [s for key, s in want.items() if local_segs.get(key) != s["n"] or key in dirty]
        drop = [key for key in local_segs if key not in want]
        deltas = list(body["dl"])
        new_dirty = set()
    else:
        need = [s for key, s in want.items() if local_segs.get(key) != s["n"]]
        drop = [key for key in local_segs if key not in want]
        deltas = [d for d in body["dl"] if d["q"] > local_q]
        new_dirty = set(dirty)

    if same and not need and not drop and not deltas:
        if active_code and local.get("nbx_code") != active_code:
            try:
                conn_k = sqlite3.connect(db_path, timeout=10)
                try:
                    conn_k.execute("INSERT OR REPLACE INTO _nebula_meta (key, value) VALUES ('nbx_code', ?)", (active_code,))
                    conn_k.commit()
                finally:
                    conn_k.close()
            except sqlite3.Error:
                pass
            local["nbx_code"] = active_code
        return local, None

    if len(need) + len(deltas) >= 5:
        progress(5, "Descargando paquete del catálogo…")
        fetcher.prefetch_archive(progress_cb=progress)

    total = sum(s["s"] for s in need) + sum(d["s"] for d in deltas) or 1
    done = 0
    tmp = None
    if same:
        conn = sqlite3.connect(db_path)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        from catalog import unique_temp_path
        tmp = unique_temp_path(db_path, "nbx")
        conn = sqlite3.connect(tmp)
        conn.execute("PRAGMA journal_mode = MEMORY")
        conn.execute("PRAGMA synchronous = OFF")
    try:
        conn.execute("BEGIN")
        _create_tables(conn, schema)
        for key in drop:
            ti, k = (int(x) for x in key.split(":"))
            t = schema[ti]
            conn.execute(f"DELETE FROM {_q(t['name'])} WHERE id >= ? AND id < ?", (k * t["seg"], (k + 1) * t["seg"]))
            local_segs.pop(key, None)
        for s in need:
            progress(5 + 90 * done / total, f"Descargando el catálogo… {done * 100 // total} %")
            seg = fetch_object(fetcher, keys, s)
            _apply_segment(conn, schema, seg)
            key = f"{s['t']}:{s['k']}"
            local_segs[key] = s["n"]
            new_dirty.discard(key)
            done += s["s"]
        for d in sorted(deltas, key=lambda x: x["q"]):
            progress(5 + 90 * done / total, f"Aplicando novedades… {done * 100 // total} %")
            _apply_delta(conn, schema, fetch_object(fetcher, keys, d), new_dirty)
            done += d["s"]

        progress(97, "Indexando búsqueda…")
        movies, series, links = _counts(conn, schema)
        imported_at = str(int(time.time()))
        from catalog import build_search_index
        search_ver = build_search_index(conn, schema[0]["name"], schema[1]["name"], schema[2]["name"])
        new_meta = dict(local) if same else {}
        new_meta.update({
            "titles_table": schema[0]["name"],
            "movie_links_table": schema[1]["name"],
            "episode_links_table": schema[2]["name"],
            "has_keys": "0",
            "has_previous": "1",
            "movie_count": str(movies),
            "series_count": str(series),
            "link_count": str(links),
            "imported_at": imported_at,
            "search_index_ver": search_ver,
            "search_index_at": imported_at,
            "source_type": "nbx",
            "source_path": "",
            "nbx_fpr": boot["f"],
            "nbx_code": active_code,
            "nbx_v": str(body["v"]),
            "nbx_gen": str(body["g"]),
            "nbx_comp": str(body["c"]),
            "nbx_q": str(body["q"]),
            "nbx_t": str(head.get("t") or 0),
            "nbx_segs": json.dumps(local_segs, separators=(",", ":")),
            "nbx_dirty": json.dumps(sorted(new_dirty), separators=(",", ":")),
            "nbx_mirrors": json.dumps(list(dict.fromkeys(list(body.get("m") or []) + list(boot.get("m") or [])))),
            "nbx_published_at": str(body.get("at") or ""),
        })
        for k, v in (extra_meta or {}).items():
            new_meta[str(k)] = "" if v is None else str(v)
        conn.execute("DELETE FROM _nebula_meta")
        conn.executemany("INSERT INTO _nebula_meta (key, value) VALUES (?, ?)", list(new_meta.items()))
        conn.commit()
        if tmp:
            try:
                conn.execute("PRAGMA journal_mode = DELETE")
            except sqlite3.Error:
                pass
    except BaseException:
        conn.rollback()
        conn.close()
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
        raise
    conn.close()
    if tmp:
        from catalog import safe_replace_file
        try:
            safe_replace_file(tmp, db_path)
        except BaseException:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            raise
    summary = {
        "full": not same,
        "segments": len(need),
        "deltas": len(deltas),
        "bytes": fetcher.bytes,
    }
    progress(100, "Catálogo al día")
    return new_meta, summary
