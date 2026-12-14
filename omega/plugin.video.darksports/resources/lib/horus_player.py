# -*- coding: utf-8 -*-
# Reproductor Acestream embebido — basado en Horus by Caperucitaferoz (GPL v3)
# https://github.com/Caperucitaferoz/Horus
#
# Adaptado para funcionar como módulo interno del addon, sin instalar Horus
# por separado. Soporta Android TV, Windows y Linux de forma transparente.

import sys
import os
import re
import time
import subprocess
import glob

import xbmc
import xbmcgui
import xbmcplugin
import xbmcaddon

# ---------------------------------------------------------------------------
# Detección de plataforma
# ---------------------------------------------------------------------------

def _platform():
    if xbmc.getCondVisibility('System.Platform.Android'):
        return 'android'
    if xbmc.getCondVisibility('System.Platform.Windows'):
        return 'windows'
    return 'linux'


# ---------------------------------------------------------------------------
# Punto de entrada público
# ---------------------------------------------------------------------------

def play(acestream_id, title='', port=6878, ace_path='', timeout=30):
    """
    Reproduce un canal acestream de forma nativa y sin depedencias externas.

    - Android TV : lanza la app Acestream instalada mediante Intent.
    - PC (Windows / Linux) : conecta al HTTP Engine local; si se proporciona
      ace_path y el motor no está corriendo, lo arranca automáticamente.
      Muestra diálogo de progreso durante el prebuffering.

    Parámetros
    ----------
    acestream_id : str   ID hexadecimal de 40 caracteres del canal.
    title        : str   Título que se muestra en el reproductor.
    port         : int   Puerto del Acestream Engine (por defecto 6878).
    ace_path     : str   Carpeta de instalación de Acestream en PC (opcional).
    timeout      : int   Segundos máximos de espera al engine / prebuffering.
    """
    platform = _platform()

    if platform == 'android':
        _play_android(acestream_id)
    else:
        _play_desktop(acestream_id, title, int(port), ace_path, int(timeout))


# ---------------------------------------------------------------------------
# Android
# ---------------------------------------------------------------------------

def _play_android(acestream_id):
    """Abre el gestor registrado para acestream:// (AceServe o AceStream)."""
    uri = "acestream://{}".format(acestream_id)
    xbmc.log("[AcePlayer] Lanzando URI " + uri, xbmc.LOGINFO)
    xbmc.executebuiltin(
        'StartAndroidActivity("",'
        '"android.intent.action.VIEW",'
        '"",'
        '"{}")'.format(uri)
    )

# ---------------------------------------------------------------------------
# PC (Windows / Linux)
# ---------------------------------------------------------------------------

def _windows_engine_path():
    """Busca automáticamente ace_engine.exe en ubicaciones habituales de Windows."""
    candidates = []

    # Variables de entorno y ubicaciones habituales de Ace Stream.
    appdata = os.environ.get('APPDATA', '')
    localappdata = os.environ.get('LOCALAPPDATA', '')
    programfiles = os.environ.get('PROGRAMFILES', r'C:\\Program Files')
    programfilesx86 = os.environ.get('PROGRAMFILES(X86)', r'C:\\Program Files (x86)')
    for root in (appdata, localappdata, programfiles, programfilesx86,
                 r'C:\\AceStream', r'C:\\ACEStream'):
        if root:
            candidates.extend([
                os.path.join(root, 'ACEStream', 'engine', 'ace_engine.exe'),
                os.path.join(root, 'Ace Stream', 'engine', 'ace_engine.exe'),
                os.path.join(root, 'ACEStream', 'ace_engine.exe'),
                os.path.join(root, 'AceStream', 'engine', 'ace_engine.exe'),
            ])

    # Consultar el registro de Windows por si la instalación está en otra carpeta.
    try:
        import winreg
        registry_roots = (
            (winreg.HKEY_CURRENT_USER, r'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall'),
            (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall'),
            (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall'),
        )
        for hive, key_path in registry_roots:
            try:
                with winreg.OpenKey(hive, key_path) as root_key:
                    count = winreg.QueryInfoKey(root_key)[0]
                    for i in range(count):
                        try:
                            subname = winreg.EnumKey(root_key, i)
                            with winreg.OpenKey(root_key, subname) as subkey:
                                values = {}
                                for value_name in ('DisplayName', 'InstallLocation', 'DisplayIcon'):
                                    try:
                                        values[value_name] = winreg.QueryValueEx(subkey, value_name)[0]
                                    except OSError:
                                        pass
                                display = str(values.get('DisplayName', '')).lower()
                                if 'ace stream' in display or 'acestream' in display:
                                    install = str(values.get('InstallLocation', '')).strip().strip('"')
                                    icon = str(values.get('DisplayIcon', '')).strip().strip('"')
                                    if install:
                                        candidates.extend([
                                            os.path.join(install, 'ace_engine.exe'),
                                            os.path.join(install, 'engine', 'ace_engine.exe'),
                                        ])
                                    if icon.lower().endswith('.exe'):
                                        candidates.append(icon.split(',')[0])
                        except OSError:
                            continue
            except OSError:
                continue
    except ImportError:
        pass

    # Si se ha instalado en una ruta poco habitual, búsqueda limitada bajo las
    # carpetas de usuario y de programas (sin recorrer todo el disco).
    for root in (appdata, localappdata, programfiles, programfilesx86):
        if root and os.path.isdir(root):
            for pattern in (
                os.path.join(root, 'ACEStream', '**', 'ace_engine.exe'),
                os.path.join(root, 'Ace Stream', '**', 'ace_engine.exe'),
                os.path.join(root, 'AceStream', '**', 'ace_engine.exe'),
            ):
                try:
                    candidates.extend(glob.glob(pattern, recursive=True)[:100])
                except Exception:
                    pass

    seen = set()
    for candidate in candidates:
        candidate = os.path.normpath(os.path.expandvars(candidate))
        if candidate.lower() not in seen and os.path.isfile(candidate):
            seen.add(candidate.lower())
            return candidate
    return ''


def _play_desktop(acestream_id, title, port, ace_path, timeout):
    from acestream.server import Server
    from acestream.stream import Stream
    from acestream.engine import Engine

    server = Server('127.0.0.1', port)

    # --- Arrancar el engine si no está corriendo ---
    engine = None
    if not server.available:
        platform = _platform()
        executable = ''
        if ace_path:
            if platform == 'windows':
                executable = os.path.join(ace_path, 'ace_engine.exe')
            else:
                executable = os.path.join(ace_path, 'acestream.start')

        # En Windows, detectar el ejecutable automáticamente si no se configuró
        # una ruta manual o si esa ruta ya no existe.
        if platform == 'windows' and not os.path.isfile(executable):
            executable = _windows_engine_path()
            if executable:
                xbmc.log('[AcestreamPlayer] Ace Stream detectado automáticamente: ' + executable, xbmc.LOGINFO)

        if executable and os.path.isfile(executable):
            try:
                engine = Engine(executable)
                engine.start()
                xbmc.log('[AcestreamPlayer] Engine arrancado: ' + executable, xbmc.LOGDEBUG)
            except Exception as exc:
                xbmc.log('[AcestreamPlayer] No se pudo arrancar el engine: ' + str(exc), xbmc.LOGERROR)

    # --- Esperar a que el engine esté disponible ---
    if not server.available:
        dlg = xbmcgui.DialogProgress()
        dlg.create('Acestream', 'Iniciando motor...')
        deadline = time.time() + timeout

        while not dlg.iscanceled() and not server.available and time.time() < deadline:
            remaining = int(deadline - time.time())
            pct = max(0, min(100, int((timeout - remaining) * 100 / timeout)))
            try:
                dlg.update(pct, 'Esperando Acestream Engine...', '{} seg'.format(remaining))
            except Exception:
                dlg.update(pct)
            time.sleep(1)

        dlg.close()

        if dlg.iscanceled():
            return

        if not server.available:
            xbmcgui.Dialog().notification(
                'Acestream',
                'Motor no disponible en localhost:{}'.format(port),
                '', 5000
            )
            return

    # --- Iniciar el stream ---
    try:
        stream = Stream(server, id=acestream_id)
        stream.start()
    except Exception as exc:
        xbmc.log('[AcestreamPlayer] Error iniciando stream: ' + str(exc), xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Acestream', 'Error: ' + str(exc), '', 5000)
        return

    if not stream.playback_url:
        xbmcgui.Dialog().notification('Acestream', 'No se recibió URL de reproducción', '', 5000)
        return

    # --- Esperar prebuffering ---
    dlg = xbmcgui.DialogProgress()
    dlg.create('Acestream', 'Conectando...')
    deadline = time.time() + timeout

    while not dlg.iscanceled() and time.time() < deadline:
        status = stream.status                  # actualizado por _on_stats_update
        progress = stream.stats.progress
        speed    = stream.stats.speed_down
        peers    = stream.stats.peers

        if status == 'dl':
            break

        if status == 'prebuf':
            # ampliar timeout mientras prebufferiza
            deadline = time.time() + 100
            try:
                dlg.update(
                    int(progress),
                    'Prebuffering {}%'.format(int(progress)),
                    'Velocidad: {} kb/s'.format(speed),
                    'Peers: {}'.format(peers)
                )
            except Exception:
                dlg.update(int(progress))
        else:
            remaining = int(deadline - time.time())
            pct = max(0, min(100, int((timeout - remaining) * 100 / timeout)))
            try:
                dlg.update(pct, 'Conectando...', '{} seg restantes'.format(remaining))
            except Exception:
                dlg.update(pct)

        time.sleep(0.25)

    dlg.close()

    if dlg.iscanceled():
        try:
            stream.stop()
        except Exception:
            pass
        return

    if stream.status != 'dl':
        xbmcgui.Dialog().notification('Acestream', 'Tiempo de espera agotado', '', 4000)
        try:
            stream.stop()
        except Exception:
            pass
        return

    # --- Reproducir ---
    handle = int(sys.argv[1])
    li = xbmcgui.ListItem(label=title, path=stream.playback_url)
    li.setMimeType('video/mp4')
    li.setContentLookup(False)
    xbmcplugin.setResolvedUrl(handle, True, li)
    xbmc.log('[AcestreamPlayer] Reproduciendo: ' + stream.playback_url, xbmc.LOGDEBUG)
