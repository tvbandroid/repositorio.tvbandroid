# -*- coding: utf-8 -*-
"""Entrada de Darky para Kodi 21.3."""
import os
import sys
import traceback
import urllib.parse
import json

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from resources.lib import ui
from resources.lib import custom_manifests
from resources.lib import telegram

ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1
BASE = sys.argv[0] if sys.argv else 'plugin://plugin.video.darky/'


def _finish_directory():
    """Finaliza la raíz del plugin sin crear elementos visibles."""
    if HANDLE >= 0:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)


def _configure_upnext_simple_mode():
    """Fuerza Up Next al modo Simple para que su aviso sea más compacto."""
    try:
        upnext = xbmcaddon.Addon('service.upnext')
        current = str(upnext.getSetting('simpleMode') or '').strip()
        if current != '0':
            upnext.setSetting('simpleMode', '0')
            xbmc.sleep(100)
        configured = str(upnext.getSetting('simpleMode') or '').strip()
        autoplay_mode = str(upnext.getSetting('autoPlayMode') or '').strip()
        if autoplay_mode == '0':
            xbmc.log('[Darky] Up Next: acción automática Play next activada (autoPlayMode=0).', xbmc.LOGINFO)
        else:
            xbmc.log('[Darky] Up Next: autoPlayMode=%s; para reproducir al terminar la cuenta atrás debe estar en 0 (Play next).' % autoplay_mode, xbmc.LOGWARNING)
        if configured == '0':
            xbmc.log('[Darky] Up Next configurado en modo Simple (aviso compacto).', xbmc.LOGINFO)
            return True
        xbmc.log('[Darky] No se pudo confirmar el modo Simple de Up Next (valor=%s).' % configured,
                 xbmc.LOGWARNING)
    except Exception as exc:
        xbmc.log('[Darky] No se pudo configurar Up Next en modo Simple: %s' % exc, xbmc.LOGWARNING)
    return False



def _disable_legacy_nextup_notification():
    """Disable the obsolete Nextup notifier to prevent a second popup.

    DARKY uses service.upnext only. The legacy service has its own timer and
    can show an earlier notification in addition to Up Next, even when both
    are installed. Set its internal flag and disable the service itself.
    """
    addon_id = 'service.nextup.notification'
    try:
        if not xbmc.getCondVisibility('System.HasAddon(%s)' % addon_id):
            xbmc.log('[Darky] El notificador antiguo no está instalado; solo se usará Up Next.', xbmc.LOGINFO)
            return False

        try:
            legacy = xbmcaddon.Addon(addon_id)
            legacy.setSetting('disableNextUp', 'true')
            saved = str(legacy.getSetting('disableNextUp') or '').strip().lower()
            xbmc.log('[Darky] disableNextUp del notificador antiguo=%s.' % saved, xbmc.LOGINFO)
        except Exception as setting_exc:
            xbmc.log('[Darky] No se pudo guardar disableNextUp: %s' % setting_exc, xbmc.LOGWARNING)

        # Comprobar el estado real de Kodi y apagar el servicio antiguo si aún
        # está habilitado. service.upnext NO se modifica.
        get_req = {
            'jsonrpc': '2.0', 'method': 'Addons.GetAddonDetails',
            'params': {'addonid': addon_id, 'properties': ['enabled']}, 'id': 1
        }
        state = json.loads(xbmc.executeJSONRPC(json.dumps(get_req)) or '{}')
        enabled = bool(state.get('result', {}).get('addon', {}).get('enabled'))
        if enabled:
            disable_req = {
                'jsonrpc': '2.0', 'method': 'Addons.SetAddonEnabled',
                'params': {'addonid': addon_id, 'enabled': False}, 'id': 2
            }
            result = json.loads(xbmc.executeJSONRPC(json.dumps(disable_req)) or '{}')
            if result.get('error'):
                xbmc.log('[Darky] Kodi no pudo desactivar el notificador antiguo: %s' % result['error'], xbmc.LOGWARNING)
            else:
                xbmc.log('[Darky] Servicio antiguo desactivado; Up Next moderno permanece activo.', xbmc.LOGINFO)
        else:
            xbmc.log('[Darky] Servicio antiguo ya estaba desactivado.', xbmc.LOGINFO)
        return True
    except Exception as exc:
        xbmc.log('[Darky] No se pudo comprobar/desactivar el notificador antiguo: %s' % exc, xbmc.LOGWARNING)
        return False


def _return_to_caller_before_home():
    """Retira el contenedor vacío de Kodi antes de abrir la interfaz modal."""
    if HANDLE >= 0:
        # La interfaz XML es un diálogo modal. Si se deja abierta la carpeta raíz
        # vacía del plugin debajo, Kodi enseña su elemento padre «..» al cerrar
        # Darky o al pasar al reproductor. Volvemos primero a la pantalla desde
        # la que se abrió el addon y mostramos Darky encima de esa pantalla.
        xbmc.executebuiltin('Action(Back)', True)
        xbmc.sleep(300)


def main():
    params = {}
    if len(sys.argv) > 2 and sys.argv[2]:
        params = dict(urllib.parse.parse_qsl(sys.argv[2].lstrip('?')))
    mode = params.get('mode', 'home')
    # No modificar servicios ni ajustes mientras Up Next está ejecutando el
    # callback de reproducción; en la entrada normal se mantiene Simple Mode.
    if mode != 'upnext_play':
        _configure_upnext_simple_mode()
        _disable_legacy_nextup_notification()
    if mode == 'upnext_play':
        # Up Next ejecuta este play_url cuando el usuario confirma o cuando
        # termina la cuenta atrás con la acción predeterminada "Play next".
        # Dejamos la petición al bucle de reproducción de DARKY para que abra
        # el selector de fuentes. El IMDb es opcional: se puede resolver por TMDb.
        try:
            request = {
                'tmdb_id': str(params.get('tmdb_id') or ''),
                'imdb_id': str(params.get('imdb_id') or ''),
                'season': int(params.get('season') or 0),
                'episode': int(params.get('episode') or 0),
                'source': 'service.upnext',
                'accepted': True,
            }
            if not request['tmdb_id'] or request['season'] <= 0 or request['episode'] <= 0:
                raise ValueError('Faltan TMDb ID, temporada o episodio en el callback Up Next.')
            window = xbmcgui.Window(10000)
            window.setProperty('darky.upnext.play_request', json.dumps(request))
            xbmc.log('[Darky] Callback Up Next recibido: TMDb %s T%02d E%02d (IMDb=%s).' %
                     (request['tmdb_id'], request['season'], request['episode'], bool(request['imdb_id'])), xbmc.LOGINFO)
            # Up Next abre play_url mediante Player.Open. Si el callback termina
            # una carpeta vacía (endOfDirectory), Kodi interpreta el resultado
            # como una reproducción fallida y muestra su aviso. Primero detenemos
            # el episodio anterior y devolvemos un clip interno válido muy breve.
            # Ese clip solo hace de acuse de recibo: al terminar, el monitor de
            # DARKY recoge la petición guardada y abre el selector de fuentes.
            xbmc.executebuiltin('PlayerControl(Stop)', True)
            if HANDLE >= 0:
                ack_path = os.path.join(
                    ADDON.getAddonInfo('path'), 'resources', 'media', 'upnext_ack.mp4'
                )
                if not os.path.isfile(ack_path):
                    raise IOError('No existe el recurso interno de retorno de Up Next: %s' % ack_path)
                ack_item = xbmcgui.ListItem(label='DARKY', path=ack_path)
                ack_item.setProperty('IsPlayable', 'true')
                ack_item.setInfo('video', {'title': ' '})
                xbmcplugin.setResolvedUrl(HANDLE, True, ack_item)
            else:
                _finish_directory()
            xbmc.log('[Darky] Callback Up Next resuelto correctamente; el monitor abrirá las fuentes.', xbmc.LOGINFO)
            return
        except Exception as exc:
            xbmc.log('[Darky] Error atendiendo callback Up Next: %s' % exc, xbmc.LOGERROR)
            _finish_directory()
            return
    if mode == 'telegram_login':
        telegram.configure()
        _finish_directory()
        return
    if mode == 'telegram_logout':
        telegram.disconnect()
        _finish_directory()
        return
    if mode == 'settings':
        ADDON.openSettings()
        if HANDLE >= 0:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
        return
    if mode == 'add_custom_manifest':
        custom_manifests.add_manifest_from_prompt()
        if HANDLE >= 0:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
        return
    if mode == 'add_debrid_pair':
        custom_manifests.add_debrid_from_prompt()
        if HANDLE >= 0:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
        return
    if mode == 'remove_custom_manifest':
        custom_manifests.remove_from_list()
        if HANDLE >= 0:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
        return

    # Limpia temporales exclusivos de DarkyTorrent al entrar en la pantalla principal.
    # La función aplaza el borrado si existe una reproducción activa.
    if mode == 'home':
        try:
            from resources.lib import dontorrent
            dontorrent.clear_temporary_cache()
        except Exception as cleanup_exc:
            xbmc.log('[Darky] DarkyTorrent: error en la limpieza automática: %s' % cleanup_exc, xbmc.LOGWARNING)
    # Cerramos el contenedor vacío antes de abrir la interfaz modal. Así la
    # ventana subyacente es el menú de Kodi desde el que se lanzó Darky, no una
    # carpeta del plugin que solo contiene el elemento padre «..».
    _finish_directory()
    _return_to_caller_before_home()
    ui.open_home()
    return


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        xbmc.log('[Darky] Error de entrada: %s\n%s' % (exc, traceback.format_exc()), xbmc.LOGERROR)
        xbmcgui.Dialog().ok('Darky', str(exc))
        if HANDLE >= 0:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)
