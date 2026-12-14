# -*- coding: utf-8 -*-
"""
Resolución de enlaces públicos de Nebula contra el servidor (sv7).

El catálogo público ya no contiene URLs de 1fichier: cada enlace lleva una
referencia opaca `nebula://<public_id>`. Justo al reproducir, el addon pide el
enlace real a `GET /api/v1/public/resolve/<public_id>` y luego lo desbloquea
en AllDebrid desde la IP residencial del usuario.
"""

import hashlib
import hmac
import platform
import time

import requests

DEFAULT_RESOLVER_URL = "https://nebula.dns.army"
NEBULA_SCHEME = "nebula://"


class ResolverError(Exception):
    def __init__(self, code, message, http_status=0):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def is_nebula_ref(url):
    return isinstance(url, str) and url.strip().startswith(NEBULA_SCHEME)


def extract_public_id(url):
    if not is_nebula_ref(url):
        return ""
    return url.strip()[len(NEBULA_SCHEME):].strip("/")


def build_signature(secret, public_id, ts=None):
    """Genera (X-Nebula-Ts, X-Nebula-Sig) = HMAC-SHA256(secret, '<ts>:<public_id>')."""
    ts_str = str(int(time.time() if ts is None else ts))
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{ts_str}:{public_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return ts_str, sig


def get_resolver_config(boot=None):
    """Obtiene URL base y secreto HMAC opcional desde sync.json."""
    boot = boot if isinstance(boot, dict) else {}
    base_url = (boot.get("r") or DEFAULT_RESOLVER_URL).strip().rstrip("/")
    app_secret = (boot.get("rs") or "").strip()
    return base_url, app_secret


def build_user_agent(addon_version="", kodi_version=""):
    av = (addon_version or "0.1.4").strip()
    kv = (kodi_version or "").strip().split(" ")[0]
    os_name = platform.system() or "Linux"
    if kv:
        return f"NebulaKodiAddon/{av} (Kodi/{kv}; {os_name})"
    return f"NebulaKodiAddon/{av} ({os_name})"


def resolve_link(
    public_id,
    base_url=None,
    app_secret="",
    addon_version="",
    kodi_version="",
    language="es-ES",
    timeout=15,
    cancel_cb=None,
    session=None,
):
    """Pide a sv7 la URL real de 1fichier para un `public_id` opaco."""
    if cancel_cb and cancel_cb():
        raise ResolverError("CANCELLED", "Cancelado")

    pid = (public_id or "").strip()
    if not pid:
        raise ResolverError("INVALID_ID", "Identificador de enlace vacío.")

    root = (base_url or DEFAULT_RESOLVER_URL).strip().rstrip("/")
    endpoint = f"{root}/api/v1/public/resolve/{pid}"

    headers = {
        "User-Agent": build_user_agent(addon_version, kodi_version),
        "Accept": "application/json",
        "Accept-Language": language or "es-ES",
        "X-Nebula-Client": "kodi",
    }
    if addon_version:
        headers["X-Nebula-Version"] = str(addon_version).strip()
    if app_secret:
        ts_str, sig = build_signature(app_secret, pid)
        headers["X-Nebula-Ts"] = ts_str
        headers["X-Nebula-Sig"] = sig

    http = session or requests
    try:
        resp = http.get(endpoint, headers=headers, timeout=timeout)
    except requests.Timeout:
        raise ResolverError("TIMEOUT", "El servidor de Nebula tarda demasiado en responder. Inténtalo de nuevo.")
    except requests.RequestException as err:
        raise ResolverError("NETWORK", f"No se pudo conectar con el servidor de Nebula: {err}")

    if cancel_cb and cancel_cb():
        raise ResolverError("CANCELLED", "Cancelado")

    payload = {}
    try:
        payload = resp.json() if resp.content else {}
    except ValueError:
        payload = {}

    if resp.status_code == 200:
        url = (payload.get("url") or "").strip()
        if not url:
            raise ResolverError("EMPTY_URL", "El servidor de Nebula no devolvió ningún enlace.", 200)
        return {
            "id": payload.get("id") or pid,
            "url": url,
            "previous_url": (payload.get("previous_url") or "").strip(),
            "filename": (payload.get("filename") or "").strip(),
            "quota": payload.get("quota") or {},
        }

    srv_err = (payload.get("error") or "").strip()
    srv_status = (payload.get("status") or "").strip().upper()

    if resp.status_code == 404:
        raise ResolverError(
            srv_status or "NOT_FOUND",
            srv_err or "Este enlace ya no está disponible en el servidor. Actualiza el catálogo.",
            404,
        )
    if resp.status_code == 429:
        raise ResolverError(
            srv_status or "RATE_LIMITED",
            srv_err or "Has alcanzado el límite de desbloqueos. Inténtalo más tarde.",
            429,
        )
    if resp.status_code == 403:
        raise ResolverError(
            srv_status or "FORBIDDEN",
            srv_err or "Acceso denegado por el servidor de Nebula.",
            403,
        )
    if resp.status_code == 503:
        raise ResolverError(
            srv_status or "MAINTENANCE",
            srv_err or "El servidor de Nebula está en mantenimiento temporal.",
            503,
        )

    raise ResolverError(
        srv_status or f"HTTP_{resp.status_code}",
        srv_err or f"Error del servidor de Nebula (HTTP {resp.status_code}).",
        resp.status_code,
    )
