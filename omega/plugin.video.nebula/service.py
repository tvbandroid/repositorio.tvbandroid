# -*- coding: utf-8 -*-
"""
Servicio en segundo plano de Nebula:

- Seguimiento de la reproducción: punto de reanudación, vistos y «Seguir viendo».
- Siguiente episodio automático con cuenta atrás cancelable.
- Actualización automática del catálogo (URL o archivo local) sin molestar.
"""

import json
import os
import sys
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = "plugin.video.nebula"
HOME = xbmcgui.Window(10000)


def _addon():
    return xbmcaddon.Addon(ADDON_ID)


def _add_lib_path():
    lib_dir = os.path.join(_addon().getAddonInfo("path"), "resources", "lib")
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)


_add_lib_path()

import catalog_source  # noqa: E402
from userdata import UserData, episode_key  # noqa: E402


def log(msg, level=xbmc.LOGINFO):
    xbmc.log(f"Nebula Service: {msg}", level=level)


def profile_dir():
    raw = _addon().getAddonInfo("profile")
    try:
        path = xbmcvfs.translatePath(raw)
    except AttributeError:
        path = xbmc.translatePath(raw)
    os.makedirs(path, exist_ok=True)
    return path


def _icon():
    return os.path.join(_addon().getAddonInfo("path"), "icon.png")


def _refresh_if_inside():
    if xbmc.getInfoLabel("Container.FolderPath").startswith("plugin://plugin.video.nebula"):
        xbmc.executebuiltin("Container.Refresh")


# =============================================================================
# Seguimiento de reproducción
# =============================================================================
class NebulaPlayer(xbmc.Player):
    SAVE_EVERY = 20.0

    def __init__(self):
        super().__init__()
        self.current = None
        self.position = 0.0
        self.total = 0.0
        self.last_save = 0.0
        self._lock = threading.Lock()
        self._ud = None

    @property
    def ud(self):
        if self._ud is None:
            self._ud = UserData(os.path.join(profile_dir(), "user.sqlite"))
        return self._ud

    # -- eventos de Kodi
    def onAVStarted(self):
        raw = HOME.getProperty("nebula.pending")
        if not raw:
            return
        try:
            info = json.loads(raw)
        except ValueError:
            HOME.clearProperty("nebula.pending")
            return
        try:
            playing = self.getPlayingFile()
        except RuntimeError:
            playing = ""
        fresh = time.time() - float(info.get("ts") or 0) < 120
        if not (info.get("url") and info["url"] in playing) and not fresh:
            return
        HOME.clearProperty("nebula.pending")
        with self._lock:
            self.current = info
            self.position = 0.0
            self.total = 0.0
            self.last_save = time.time()
        resume = float(info.get("resume") or 0)
        if resume > 0:
            try:
                self.seekTime(resume)
            except Exception as exc:
                log(f"no se pudo reanudar: {exc}", xbmc.LOGWARNING)

    def onPlayBackStopped(self):
        self._finish(ended=False)

    def onPlayBackEnded(self):
        self._finish(ended=True)

    def onPlayBackError(self):
        self._finish(ended=False)

    # -- llamado desde el bucle del servicio
    def tick(self):
        with self._lock:
            if not self.current:
                return
        try:
            if not self.isPlayingVideo():
                return
            pos = float(self.getTime())
            total = float(self.getTotalTime())
        except RuntimeError:
            return
        with self._lock:
            if pos > 0:
                self.position = pos
            if total > 0:
                self.total = total
            due = time.time() - self.last_save >= self.SAVE_EVERY
        if due:
            self._save(ended=False)

    def _save(self, ended):
        with self._lock:
            info = self.current
            pos, total = self.position, self.total
            self.last_save = time.time()
        if not info:
            return False
        try:
            return self.ud.record(
                info["key"], info["title_id"], info["media_type"], pos, total,
                season=info.get("season"), episode=info.get("episode"), link_id=info.get("link_id"), ended=ended,
            )
        except Exception as exc:
            log(f"no se pudo guardar el progreso: {exc}", xbmc.LOGWARNING)
            return False

    def _finish(self, ended):
        with self._lock:
            info = self.current
        if not info:
            return
        watched = self._save(ended=ended)
        with self._lock:
            self.current = None
        if ended and watched and info.get("media_type") == "series" and info.get("next"):
            threading.Thread(target=self._up_next, args=(info,), daemon=True).start()
        else:
            xbmc.sleep(400)
            _refresh_if_inside()

    def _up_next(self, info):
        addon = _addon()
        if addon.getSetting("upnext") == "false":
            _refresh_if_inside()
            return
        season, episode = info["next"]
        if (self.ud.get(episode_key(info["title_id"], season, episode)) or {}).get("watched"):
            _refresh_if_inside()
            return
        try:
            seconds = int(addon.getSetting("upnext_seconds") or "10")
        except ValueError:
            seconds = 10
        xbmc.sleep(700)  # deja que Kodi cierre el reproductor
        dp = xbmcgui.DialogProgress()
        dp.create("Siguiente episodio", "")
        cancelled = False
        steps = seconds * 4
        for i in range(steps, 0, -1):
            left = (i + 3) // 4
            dp.update(
                int(100 * i / steps),
                f"[B]{info.get('name') or ''}[/B]  {season}x{episode:02d}\n"
                f"Empieza en [B][COLOR FFB79CFF]{left}[/COLOR][/B] s.  Pulsa Cancelar para quedarte aquí.",
            )
            if dp.iscanceled():
                cancelled = True
                break
            xbmc.sleep(250)
        dp.close()
        if cancelled:
            _refresh_if_inside()
            return
        url = (f"plugin://plugin.video.nebula/?action=play&title_id={info['title_id']}"
               f"&season={season}&episode={episode}&auto=1")
        xbmc.executebuiltin(f"RunPlugin({url})")


# =============================================================================
# Actualización automática del catálogo
# =============================================================================
class CatalogUpdater:
    CHECK_EVERY = 30 * 60
    MIN_FORCED_GAP = 5 * 60  # si falla (sin red), no reintentar en cada entrada al menú

    def __init__(self):
        self.next_check = time.time() + 45  # deja arrancar Kodi tranquilo
        self.running = False
        self.last_forced = 0.0

    def maybe_run(self, player):
        # El plugin pide una comprobación inmediata al entrar si el catálogo lleva tiempo sin mirarse.
        if HOME.getProperty("nebula.check_now"):
            HOME.clearProperty("nebula.check_now")
            if not self.running and time.time() - self.last_forced >= self.MIN_FORCED_GAP:
                self.last_forced = time.time()
                self.next_check = 0
        if self.running or time.time() < self.next_check:
            return
        self.next_check = time.time() + self.CHECK_EVERY
        hours = catalog_source.NBX_CHECK_HOURS.get(_addon().getSetting("auto_update") or "2", 2)
        if not hours:
            return
        if player.isPlayingVideo():
            self.next_check = time.time() + 5 * 60  # nunca durante una película
            return
        self.running = True
        threading.Thread(target=self._run, args=(hours,), daemon=True).start()

    def _run(self, hours):
        try:
            addon = _addon()
            pdir = profile_dir()
            source = catalog_source.read_source(addon, pdir)
            db_path = os.path.join(pdir, "catalog.sqlite")
            if not catalog_source.is_configured(source) or catalog_source.read_meta(db_path) is None:
                return
            reason = catalog_source.needs_import(source, db_path, max_age_hours=hours)
            if not reason:
                return
            before = catalog_source.title_ids(db_path)
            log(f"actualizando catálogo ({reason})")
            meta = catalog_source.run_import(source, db_path, wait_for_lock=False)
            new = len(catalog_source.title_ids(db_path) - before)
            log(f"catálogo actualizado: {meta.get('movie_count')} películas, {meta.get('series_count')} series")
            if new:
                xbmcgui.Dialog().notification(
                    "Nebula", f"{new} {'novedad' if new == 1 else 'novedades'} en el catálogo", _icon(), 5000
                )
                _refresh_if_inside()
        except catalog_source.SyncBusy:
            log("actualización omitida: ya hay otra sincronización en curso")
        except Exception as exc:
            log(f"no se pudo actualizar el catálogo: {exc}", xbmc.LOGWARNING)
        finally:
            self.running = False


# =============================================================================
def main():
    monitor = xbmc.Monitor()
    player = NebulaPlayer()
    updater = CatalogUpdater()
    log("iniciado")
    try:
        while not monitor.waitForAbort(1.0):
            player.tick()
            updater.maybe_run(player)
    finally:
        try:
            player._save(ended=False)
        except Exception:
            pass
        for prop in ("nebula.pending", "nebula.check_now"):
            try:
                HOME.clearProperty(prop)
            except Exception:
                pass
        log("detenido")


if __name__ == "__main__":
    main()
