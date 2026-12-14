# -*- coding: utf-8 -*-
"""
Origen del catálogo (.sql local, URL o código de Nebula) e importación, sin interfaz.

Lo usan el plugin (con diálogo de progreso) y el servicio (en segundo plano, para
mantener el catálogo al día sin que el usuario tenga que hacer nada).
"""

import os
import sqlite3
import time
import uuid

import requests
import xbmcvfs

import nbxsync
from catalog import import_sql_stream

USER_AGENT = "NebulaKodiAddon/2.0"
AUTO_UPDATE_HOURS = {"0": 0, "1": 6, "2": 12, "3": 24}
# Con un código de Nebula solo se mira un índice de pocos KB: se puede comprobar mucho más a menudo.
NBX_CHECK_HOURS = {"0": 0, "1": 1, "2": 2, "3": 6}


class SyncBusy(Exception):
    """Ya hay otra sincronización del catálogo en curso."""


def _home_window():
    try:
        import xbmcgui
        return xbmcgui.Window(10000)
    except Exception:
        return None


class _SyncLock:
    """Bloqueo atómico por archivo + propiedad de Kodi entre `service.py` y `plugin.py`."""

    def __init__(self, db_path, wait=True, timeout=120.0, stale_seconds=600.0, progress_cb=None):
        self.lock_path = f"{db_path}.sync.lock"
        self.wait = wait
        self.timeout = timeout
        self.stale_seconds = stale_seconds
        self.progress_cb = progress_cb
        self.token = uuid.uuid4().hex
        self._acquired = False

    def _clear_if_stale(self):
        if not os.path.exists(self.lock_path):
            return
        win = _home_window()
        if win is not None and not win.getProperty("nebula.syncing"):
            # Sesión nueva de Kodi tras un cierre abrupto: el lock en disco es huérfano.
            try:
                os.remove(self.lock_path)
            except OSError:
                pass
            return
        try:
            age = time.time() - os.path.getmtime(self.lock_path)
            if age >= self.stale_seconds:
                os.remove(self.lock_path)
        except OSError:
            pass

    def _try_acquire(self):
        parent = os.path.dirname(os.path.abspath(self.lock_path))
        os.makedirs(parent, exist_ok=True)
        self._clear_if_stale()
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        except OSError:
            # Si el almacenamiento no permite O_EXCL, no bloqueamos la importación.
            self._acquired = False
            return True
        try:
            os.write(fd, f"{os.getpid()}:{self.token}\n".encode("ascii", errors="ignore"))
        finally:
            os.close(fd)
        win = _home_window()
        if win is not None:
            win.setProperty("nebula.syncing", self.token)
        self._acquired = True
        return True

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        notified = False
        while True:
            if self._try_acquire():
                return self
            if not self.wait:
                raise SyncBusy("Ya hay una actualización del catálogo en curso")
            if self.progress_cb:
                if self.progress_cb(1, 100, "Esperando a que termine la actualización en curso…") is False:
                    raise nbxsync.SyncCancelled("Cancelado")
                notified = True
            if time.monotonic() >= deadline:
                raise SyncBusy("Otra actualización del catálogo está tardando demasiado")
            time.sleep(0.25 if notified else 0.15)

    def __exit__(self, exc_type, exc, tb):
        if not self._acquired:
            return
        win = _home_window()
        if win is not None and win.getProperty("nebula.syncing") == self.token:
            win.clearProperty("nebula.syncing")
        try:
            os.remove(self.lock_path)
        except OSError:
            pass
        self._acquired = False


def read_source(addon, profile_dir):
    """El catálogo sale siempre del repo de GitHub que publica Nebula Manager (resources/sync.json)."""
    boot = nbxsync.load_bootstrap()
    return {
        "kind": "nbx",
        "path": "",
        "url": "",
        "admin_key": "",
        "code": (boot or {}).get("c") or "",
        "boot": boot,
    }


def is_configured(source):
    if source["kind"] == "nbx":
        return bool(source["boot"] and (source["code"] or source["boot"].get("ku")))
    return bool(source["url"] if source["kind"] == "url" else source["path"])


def read_meta(db_path):
    if not os.path.exists(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            try:
                rows = conn.execute("SELECT key, value FROM _nebula_meta").fetchall()
            except sqlite3.OperationalError:
                # Catálogos generados antes del cambio de nombre (Reborn).
                rows = conn.execute("SELECT key, value FROM _reborn_meta").fetchall()
            return {k: v for k, v in rows}
        finally:
            conn.close()
    except Exception:
        return None


def title_ids(db_path):
    meta = read_meta(db_path) or {}
    table = meta.get("titles_table") or ""
    if not table or not table.replace("_", "").isalnum():
        return set()
    try:
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            return {r[0] for r in conn.execute(f'SELECT id FROM "{table}"').fetchall()}
        finally:
            conn.close()
    except Exception:
        return set()


def local_stat(path):
    st = xbmcvfs.Stat(path)
    return int(st.st_size() or 0), int(st.st_mtime() or 0)


def needs_import(source, db_path, max_age_hours=0):
    """Motivo por el que hay que (re)importar, o '' si el catálogo está al día."""
    meta = read_meta(db_path)
    if meta is None:
        return "missing"
    if source["kind"] == "nbx":
        if meta.get("source_type") != "nbx" or not source["boot"] or meta.get("nbx_fpr") != source["boot"]["f"]:
            return "changed"
        if max_age_hours:
            try:
                age = time.time() - int(meta.get("nbx_checked_at") or meta.get("imported_at") or 0)
            except ValueError:
                age = 1e12
            if age >= max_age_hours * 3600:
                return "stale"
        return ""
    if source["kind"] == "url":
        if meta.get("source_type") != "url" or meta.get("source_path") != source["url"]:
            return "changed"
        if max_age_hours:
            try:
                age = time.time() - int(meta.get("imported_at") or 0)
            except ValueError:
                age = 1e12
            if age >= max_age_hours * 3600:
                return "stale"
        return ""
    if not source["path"] or not xbmcvfs.exists(source["path"]):
        return ""
    size, mtime = local_stat(source["path"])
    if (
        meta.get("source_type") != "local"
        or meta.get("source_path") != source["path"]
        or meta.get("source_size") != str(size)
        or meta.get("source_mtime") != str(mtime)
    ):
        return "changed"
    return ""


def run_import(source, db_path, progress_cb=None, wait_for_lock=True):
    """Importa el catálogo. Lanza excepción con un mensaje claro si algo falla."""
    with _SyncLock(db_path, wait=wait_for_lock, progress_cb=progress_cb):
        if source["kind"] == "nbx":
            return _import_nbx(source, db_path, progress_cb)
        if source["kind"] == "url":
            return _import_url(source, db_path, progress_cb)
        return _import_local(source, db_path, progress_cb)


def _import_nbx(source, db_path, progress_cb):
    if not source["boot"] or not (source["code"] or source["boot"].get("ku")):
        raise ValueError("Este addon no trae los datos del catálogo (resources/sync.json). Instala la versión oficial.")
    cb = None
    if progress_cb:
        def cb(pct, text):
            return progress_cb(max(0, pct), 100, text)
    meta, summary = nbxsync.sync(db_path, source["code"], source["boot"], progress_cb=cb)
    _touch_checked(db_path)
    meta = read_meta(db_path) or meta
    meta["_nbx_summary"] = summary
    return meta


def _touch_checked(db_path):
    try:
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            conn.execute("INSERT OR REPLACE INTO _nebula_meta (key, value) VALUES ('nbx_checked_at', ?)",
                         (str(int(time.time())),))
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass


def _import_local(source, db_path, progress_cb):
    path = source["path"]
    if not path:
        raise ValueError("No has elegido ningún archivo .sql.")
    if not xbmcvfs.exists(path):
        raise ValueError(f"No encuentro el archivo .sql:\n{path}")
    size, mtime = local_stat(path)
    vf = xbmcvfs.File(path)
    try:
        def _read(n):
            data = vf.readBytes(n)
            return bytes(data) if isinstance(data, bytearray) else data

        return import_sql_stream(
            _read,
            size,
            db_path,
            source_meta={
                "source_type": "local",
                "source_path": path,
                "source_size": str(size),
                "source_mtime": str(mtime),
            },
            progress_cb=progress_cb,
        )
    finally:
        try:
            vf.close()
        except Exception:
            pass


def _import_url(source, db_path, progress_cb):
    url = source["url"]
    if not url:
        raise ValueError("No has escrito la URL del catálogo.")
    headers = {"User-Agent": USER_AGENT}
    if source.get("admin_key"):
        headers["X-Admin-Key"] = source["admin_key"]
    resp = requests.get(url, headers=headers, stream=True, timeout=(15, 120))
    try:
        if resp.status_code in (401, 403):
            raise ValueError("El servidor ha rechazado la descarga (revisa la clave X-Admin-Key).")
        if resp.status_code == 404:
            raise ValueError("No hay ningún catálogo en esa URL (error 404).")
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length") or 0)
        it = resp.iter_content(chunk_size=256 * 1024)

        def _read(_n):
            for chunk in it:
                if chunk:
                    return chunk
            return b""

        return import_sql_stream(
            _read,
            total,
            db_path,
            source_meta={
                "source_type": "url",
                "source_path": url,
                "source_size": str(total),
                "source_mtime": "0",
            },
            progress_cb=progress_cb,
        )
    finally:
        resp.close()
