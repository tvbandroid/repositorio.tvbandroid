# -*- coding: utf-8 -*-
"""
AllDebrid API v4 client for plugin.video.nebula.

Matches nebula/client/internal/alldebrid/client.go:
- Strips `#rb1.<token>` URL fragments before calling `/v4/link/unlock`.
- Supports delayed link polling via `/v4/link/delayed`.
- Rejects `v2w3x4.debrid.it` (CACHE_BYPASS) and 20 MiB exact trap files (20971520 bytes).
"""

import time
from urllib.parse import urlparse

import requests

BASE_URL = "https://api.alldebrid.com/v4"
USER_AGENT = "python-requests/2.32.5"
TRAP_FILE_BYTES = 20971520  # 20 MiB exactos (archivo trampa)
CACHE_BYPASS_HOST = "v2w3x4.debrid.it"


class AllDebridError(Exception):
    def __init__(self, code, message):
        self.code = code or "ERROR"
        self.message = message or "Error en AllDebrid"
        super().__init__(f"[{self.code}] {self.message}")


def is_cache_bypass_url(raw_url):
    try:
        host = (urlparse((raw_url or "").strip()).hostname or "").lower()
        return host == CACHE_BYPASS_HOST
    except Exception:
        return False


def strip_fragment(raw_url):
    return (raw_url or "").split("#", 1)[0].strip()


def _sleep_cancelable(seconds, cancel_cb=None):
    if cancel_cb is None:
        time.sleep(seconds)
        return False
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cancel_cb():
            return True
        time.sleep(min(0.25, max(0.0, end - time.monotonic())))
    return bool(cancel_cb())


class AllDebridClient:
    def __init__(self, api_key, base_url=BASE_URL, timeout=30, session=None):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.timeout = timeout
        self._session = session or requests.Session()

    def _headers(self):
        return {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }

    def get_account_info(self):
        if not self.api_key:
            raise AllDebridError("NO_APIKEY", "Clave API de AllDebrid no configurada")

        try:
            resp = self._session.get(
                f"{self.base_url}/user",
                headers=self._headers(),
                timeout=self.timeout,
            )
            payload = resp.json()
        except requests.RequestException as exc:
            raise AllDebridError("NETWORK", f"Error de red con AllDebrid: {exc}") from exc
        except ValueError as exc:
            raise AllDebridError(
                f"HTTP_{getattr(resp, 'status_code', 0)}",
                "Respuesta no valida de AllDebrid",
            ) from exc

        if payload.get("status") != "success":
            err = payload.get("error") or {}
            raise AllDebridError(
                err.get("code") or "AUTH_BAD_APIKEY",
                err.get("message") or "AllDebrid rechazo la clave API",
            )

        user = (payload.get("data") or {}).get("user") or {}
        is_premium = bool(user.get("isPremium"))
        return {
            "username": user.get("username") or "",
            "email": user.get("email") or "",
            "is_premium": is_premium,
            "premium_until": int(user.get("premiumUntil") or 0),
            "status": "premium" if is_premium else "free",
        }

    def unlock_link(self, raw_url, cancel_cb=None):
        if not self.api_key:
            raise AllDebridError("NO_APIKEY", "Clave API de AllDebrid no configurada")

        clean_url = strip_fragment(raw_url)
        if not clean_url:
            raise AllDebridError("EMPTY_URL", "URL vacia")

        last_err = None
        for attempt in range(1, 4):
            if cancel_cb and cancel_cb():
                raise AllDebridError("CANCELLED", "Operacion cancelada por el usuario")

            try:
                resp = self._session.post(
                    f"{self.base_url}/link/unlock",
                    headers=self._headers(),
                    data={"link": clean_url},
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_err = AllDebridError("NETWORK", f"Error de red con AllDebrid: {exc}")
                if attempt < 3:
                    if _sleep_cancelable(attempt * 1.5, cancel_cb):
                        raise AllDebridError("CANCELLED", "Operacion cancelada por el usuario") from exc
                    continue
                raise last_err from exc

            if resp.status_code == 429:
                last_err = AllDebridError("HTTP_429", "AllDebrid pide frenar (demasiadas peticiones)")
                if attempt < 3:
                    if _sleep_cancelable(attempt * 3.0, cancel_cb):
                        raise AllDebridError("CANCELLED", "Operacion cancelada por el usuario")
                    continue
                raise last_err

            try:
                payload = resp.json()
            except ValueError as exc:
                last_err = AllDebridError(
                    f"HTTP_{resp.status_code}",
                    "Respuesta no valida de AllDebrid",
                )
                if attempt < 3:
                    continue
                raise last_err from exc

            if payload.get("status") != "success":
                err = payload.get("error") or {}
                raise AllDebridError(
                    err.get("code") or "ERROR",
                    err.get("message") or "Error al desbloquear enlace en AllDebrid",
                )

            data = payload.get("data") or {}
            direct_link = str(data.get("link") or "").strip()
            filename = str(data.get("filename") or "")
            try:
                filesize = int(data.get("filesize") or 0)
            except (TypeError, ValueError):
                filesize = 0
            host = str(data.get("host") or "")

            if not direct_link:
                try:
                    delayed_id = int(data.get("delayed") or 0)
                except (TypeError, ValueError):
                    delayed_id = 0
                if delayed_id > 0:
                    direct_link = self._poll_delayed(delayed_id, cancel_cb=cancel_cb)

            if not direct_link:
                raise AllDebridError("NO_LINK", "AllDebrid no devolvio enlace directo")

            if is_cache_bypass_url(direct_link):
                raise AllDebridError(
                    "CACHE_BYPASS",
                    "CACHE_BYPASS detectado en AllDebrid (host v2w3x4.debrid.it)",
                )

            if filesize == TRAP_FILE_BYTES:
                raise AllDebridError(
                    "TRAP_FILE",
                    "Archivo trampa de 20 MiB (20971520 bytes) rechazado",
                )

            return {
                "link": direct_link,
                "filename": filename,
                "filesize": filesize,
                "host": host,
            }

        raise last_err or AllDebridError("ERROR", "Fallo desbloqueando enlace en AllDebrid")

    def _poll_delayed(self, delayed_id, cancel_cb=None, max_wait_sec=120.0, poll_interval=3.0):
        deadline = time.monotonic() + max_wait_sec
        while time.monotonic() < deadline:
            if _sleep_cancelable(poll_interval, cancel_cb):
                raise AllDebridError("CANCELLED", "Operacion cancelada por el usuario")

            try:
                resp = self._session.post(
                    f"{self.base_url}/link/delayed",
                    headers=self._headers(),
                    data={"id": str(delayed_id)},
                    timeout=self.timeout,
                )
                payload = resp.json()
            except Exception:
                continue

            if payload.get("status") == "success":
                data = payload.get("data") or {}
                status = int(data.get("status") or 0)
                link = str(data.get("link") or "").strip()
                if status == 2 and link:
                    return link
                if status == 3:
                    raise AllDebridError(
                        "DELAYED_FAILED",
                        "AllDebrid no pudo preparar el enlace (delayed status=3)",
                    )

        raise AllDebridError(
            "DELAYED_TIMEOUT",
            "AllDebrid tardo demasiado en preparar el enlace",
        )


# ---------------------------------------------------------------------------
# Vinculación por PIN (sin teclear la clave en la tele)
#   1. pin_get()  -> el usuario entra en alldebrid.com/pin y escribe el PIN
#   2. pin_check() cada pocos segundos hasta que devuelve la clave API
# ---------------------------------------------------------------------------
PIN_BASE_URL = "https://api.alldebrid.com/v4.1"
PIN_AGENT = "nebula"


def pin_get(session=None, base_url=PIN_BASE_URL, timeout=15):
    sess = session or requests.Session()
    try:
        resp = sess.get(
            f"{base_url.rstrip('/')}/pin/get",
            params={"agent": PIN_AGENT},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
        )
        payload = resp.json()
    except requests.RequestException as exc:
        raise AllDebridError("NETWORK", f"Error de red con AllDebrid: {exc}") from exc
    except ValueError as exc:
        raise AllDebridError("BAD_RESPONSE", "Respuesta no válida de AllDebrid") from exc
    if payload.get("status") != "success":
        err = payload.get("error") or {}
        raise AllDebridError(err.get("code") or "PIN_ERROR", err.get("message") or "No se pudo pedir el PIN")
    data = payload.get("data") or {}
    if not data.get("pin") or not data.get("check"):
        raise AllDebridError("PIN_ERROR", "AllDebrid no devolvió un PIN")
    return {
        "pin": str(data["pin"]),
        "check": str(data["check"]),
        "user_url": str(data.get("user_url") or f"https://alldebrid.com/pin/?pin={data['pin']}"),
        "base_url": str(data.get("base_url") or "https://alldebrid.com/pin/"),
        "expires_in": int(data.get("expires_in") or 600),
    }


def pin_check(check, pin, session=None, base_url=PIN_BASE_URL, timeout=15):
    """Devuelve la clave API cuando el usuario ha validado el PIN; None si aún no."""
    sess = session or requests.Session()
    try:
        resp = sess.post(
            f"{base_url.rstrip('/')}/pin/check",
            data={"check": check, "pin": pin, "agent": PIN_AGENT},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
        )
        payload = resp.json()
    except (requests.RequestException, ValueError):
        return None  # error transitorio: se reintenta en la siguiente vuelta
    if payload.get("status") != "success":
        err = payload.get("error") or {}
        raise AllDebridError(err.get("code") or "PIN_EXPIRED", err.get("message") or "El PIN ha caducado")
    data = payload.get("data") or {}
    if data.get("activated") and data.get("apikey"):
        return str(data["apikey"])
    return None
