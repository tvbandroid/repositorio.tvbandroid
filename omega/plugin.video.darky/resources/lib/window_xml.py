# -*- coding: utf-8 -*-
"""Resolucion robusta de ventanas XML de DARKY para Windows y otras plataformas."""
import os
import re
import xbmc
import xbmcvfs


def resolve_window_xml(xml_file, script_path, default_skin='Default', default_res='1080i'):
    """Devuelve una ruta local traducida y una resolucion que contiene el XML.

    Kodi puede recibir special:// desde WindowXML, pero en algunas instalaciones
    Windows la resolucion de la ventana y la ruta virtual no se resuelven igual.
    Se traduce siempre la raiz del addon, se prioriza la resolucion real y se
    comprueba fisicamente el XML antes de construir la ventana.
    """
    raw_path = script_path or ''
    try:
        translated = xbmcvfs.translatePath(raw_path) if raw_path else ''
    except Exception:
        translated = ''
    root = os.path.normpath(translated or raw_path)

    preferred = default_res or '1080i'
    try:
        screen = xbmc.getInfoLabel('System.ScreenResolution') or ''
        match = re.search(r'(\d{3,5})\s*[xX]\s*(\d{3,5})', screen)
        if match:
            width, height = int(match.group(1)), int(match.group(2))
            preferred = '1080i' if width >= 1600 or height >= 900 else '720p'
    except Exception:
        pass

    order = [preferred]
    for candidate in ('1080i', '720p'):
        if candidate not in order:
            order.append(candidate)

    checked = []
    for resolution in order:
        candidate = os.path.join(
            root, 'resources', 'skins', default_skin, resolution, xml_file
        )
        checked.append(candidate)
        try:
            if os.path.isfile(candidate) or xbmcvfs.exists(candidate):
                xbmc.log(
                    '[Darky][XML] Ventana %s: resolucion=%s ruta=%s' %
                    (xml_file, resolution, candidate), xbmc.LOGDEBUG
                )
                return root, default_skin, resolution
        except Exception:
            if os.path.isfile(candidate):
                return root, default_skin, resolution

    xbmc.log(
        '[Darky][XML] ERROR: no se encuentra %s. Rutas comprobadas: %s' %
        (xml_file, ' | '.join(checked)), xbmc.LOGERROR
    )
    # Dejar que Kodi emita su error nativo, pero con la ruta traducida y el
    # diagnostico exacto ya escrito en kodi.log.
    return root, default_skin, preferred
