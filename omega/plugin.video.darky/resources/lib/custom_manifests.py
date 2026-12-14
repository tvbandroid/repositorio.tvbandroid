# -*- coding: utf-8 -*-
"""Gestión de complementos Stremio añadidos manualmente."""
import json
import os
import re
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
from .window_xml import resolve_window_xml

ADDON = xbmcaddon.Addon()


def _path():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    if not xbmcvfs.exists(profile):
        xbmcvfs.mkdirs(profile)
    return os.path.join(profile, 'custom_manifests.json')


def _normalise(url):
    url = (url or '').strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('Introduce una URL válida que comience por http:// o https://')
    # Se valida el último segmento de la ruta, no el texto completo:
    # así también se aceptan URLs con parámetros de consulta.
    path = (parsed.path or '').rstrip('/').lower()
    if not (path == '/manifest.json' or path.endswith('/manifest.json')):
        raise ValueError('La dirección debe terminar en manifest.json')
    # Los separadores de configuración Stremio en la ruta deben viajar como %7C.
    # Así la URL directa usa el mismo formato que los manifests generados para TorBox.
    path = (parsed.path or '').replace('|', '%7C')
    url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ''))
    return url


def _legacy_items():
    """Migra una sola vez las URLs guardadas en el antiguo campo multilínea."""
    raw = ADDON.getSetting('custom_manifests') or ''
    items = []
    for line in re.split(r'[\r\n]+', raw):
        line = line.strip()
        if not line:
            continue
        if '|' in line and not line.lower().startswith(('http://', 'https://')):
            name, url = line.split('|', 1)
            name, url = name.strip(), url.strip()
        else:
            url = line
            name = urllib.parse.urlsplit(url).netloc or 'Complemento personalizado'
        try:
            url = _normalise(url)
        except Exception:
            continue
        items.append({'name': name or 'Complemento personalizado', 'url': url})
    # El campo antiguo queda siempre vacío; no se usa como almacenamiento visible.
    if raw:
        ADDON.setSetting('custom_manifests', '')
    return items


def load():
    try:
        with open(_path(), 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        items = data if isinstance(data, list) else []
    except Exception:
        items = []
    if not items:
        legacy = _legacy_items()
        if legacy:
            save(legacy)
            return legacy
    valid_items = [x for x in items if isinstance(x, dict) and x.get('url')]
    cleaned_items = [x for x in valid_items if not x.get('generated_linkanyol')]
    if len(cleaned_items) != len(valid_items):
        save(cleaned_items)
    return cleaned_items


def save(items):
    with open(_path(), 'w', encoding='utf-8') as fh:
        json.dump(items, fh, ensure_ascii=False, indent=2)


_DEBRID_SERVICES = (
    ('Real-Debrid', 'realdebrid', 'RD'),
    ('TorBox', 'torbox', 'TB'),
    ('AllDebrid', 'alldebrid', 'AD'),
)


def _build_debrid_manifests(service_key, api_key):
    """Genera Torrentio y Peerflix conservando los filtros internos de DARKY."""
    token = (api_key or '').strip()
    if not token:
        raise ValueError('La API no puede estar vacía.')
    if re.search(r'\s', token):
        raise ValueError('La API contiene espacios o saltos de línea. Pégala de nuevo.')
    if service_key not in ('realdebrid', 'torbox', 'alldebrid'):
        raise ValueError('Servicio Debrid no reconocido.')

    # Se codifica la ruta completa una sola vez. Las barras, pipes y caracteres
    # especiales de la API no pueden alterar la estructura de la URL.
    torrentio_config = '|'.join((
        'providers=mejortorrent,wolfmax4k',
        'language=spanish',
        'qualityfilter=cam,unknown,480p,other,scr,threed',
        '%s=%s' % (service_key, token),
    ))
    peerflix_config = '|'.join((
        'language=es',
        'qualityfilter=threed,vhs,screener,unknown',
        'sort=seed-desc',
        '%s=%s' % (service_key, token),
    ))

    torrentio_path = urllib.parse.quote(torrentio_config, safe='=,')
    peerflix_path = urllib.parse.quote(peerflix_config, safe='=,')
    torrentio_url = 'https://torrentio.strem.fun/%s/manifest.json' % torrentio_path
    peerflix_url = 'https://addon.peerflix.mov/%s/manifest.json' % peerflix_path
    return (
        ('Torrentio', torrentio_url),
        ('Peerflix', peerflix_url),
    )




def _get_manifest(url):
    """Descarga y valida el manifest Stremio sin registrar la URL (puede llevar API)."""
    request = urllib.request.Request(
        url,
        headers={
            'User-Agent': 'Kodi-Darky/4.1.0 (Stremio compatible)',
            'Accept': 'application/json',
        },
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('El manifest supera el tamaño máximo permitido (1 MB).')
    try:
        manifest = json.loads(raw.decode('utf-8-sig', 'replace'))
    except Exception:
        raise ValueError('La URL no devuelve un manifest.json válido.')
    if not isinstance(manifest, dict) or not manifest.get('id') or not manifest.get('name'):
        raise ValueError('El manifest no contiene los campos obligatorios id y name.')

    resources = manifest.get('resources') or []
    global_types = manifest.get('types') or []
    if isinstance(global_types, str):
        global_types = [global_types]
    global_prefixes = manifest.get('idPrefixes') or []
    if isinstance(global_prefixes, str):
        global_prefixes = [global_prefixes]

    stream_resource = False
    supported_stream = False
    imdb_compatible_stream = False
    non_imdb_stream = False
    for resource in resources:
        if resource == 'stream':
            resource_types = global_types
            prefixes = global_prefixes
        elif isinstance(resource, dict) and resource.get('name') == 'stream':
            resource_types = resource.get('types') or global_types
            prefixes = resource.get('idPrefixes', global_prefixes)
        else:
            continue

        stream_resource = True
        if isinstance(resource_types, str):
            resource_types = [resource_types]
        if isinstance(prefixes, str):
            prefixes = [prefixes]
        if not set(resource_types or []).intersection({'movie', 'series'}):
            continue
        supported_stream = True
        # An absent/empty prefix list allows every ID. Otherwise the resource
        # must accept the IMDb IDs (tt...) that DARKY resolves from TMDb.
        if not prefixes or any('tt1234567'.startswith(str(prefix)) for prefix in prefixes if prefix):
            imdb_compatible_stream = True
        else:
            non_imdb_stream = True

    if not stream_resource:
        raise ValueError('Este complemento no declara el recurso stream; no puede entregar fuentes de vídeo.')
    if not supported_stream:
        raise ValueError('El manifest no declara streams para películas o series.')
    if not imdb_compatible_stream and non_imdb_stream:
        raise ValueError('Este complemento usa identificadores distintos de IMDb. DARKY necesita que admita IDs tt... para buscar sus fuentes.')
    return manifest


def add_manifest_from_prompt():
    """Añade cualquier complemento Stremio usando su URL completa manifest.json."""
    dialog = xbmcgui.Dialog()
    keyboard = xbmc.Keyboard('', 'Pega la URL completa del manifest.json', False)
    try:
        keyboard.setHiddenInput(False)
    except Exception:
        pass
    keyboard.doModal()
    if not keyboard.isConfirmed():
        return

    try:
        url = _normalise(keyboard.getText())
        manifest = _get_manifest(url)
        items = load()
        normalized = url.rstrip('/').lower()
        for item in items:
            if (item.get('url') or '').rstrip('/').lower() == normalized:
                dialog.notification('DARKY', 'Ese complemento ya está añadido.',
                                     xbmcgui.NOTIFICATION_INFO, 3500)
                return
        name = str(manifest.get('name') or urllib.parse.urlsplit(url).netloc).strip()
        # Se conserva la URL completa: algunos servicios incluyen la API/token
        # en la ruta o en la query del propio manifest.json.
        items.append({
            'name': name,
            'url': url,
            'manifest_id': str(manifest.get('id') or ''),
            'manifest_version': str(manifest.get('version') or ''),
            'custom_stremio': True,
        })
        save(items)
        xbmc.log('[DARKY] Complemento Stremio añadido: %s (%s).' %
                 (name, urllib.parse.urlsplit(url).netloc), xbmc.LOGINFO)
        dialog.notification('DARKY', 'Añadido: %s' % name,
                            xbmcgui.NOTIFICATION_INFO, 4500)
    except Exception as exc:
        xbmc.log('[DARKY] No se pudo añadir el manifest Stremio: %s' % exc, xbmc.LOGWARNING)
        dialog.ok('DARKY', str(exc))


def add_from_prompt():
    """Compatibilidad con la acción de Ajustes: añade una URL manifest.json."""
    return add_manifest_from_prompt()

def add_debrid_from_prompt():
    """Pide una API Debrid y configura Torrentio y Peerflix."""
    dialog = xbmcgui.Dialog()
    services = [item[0] for item in _DEBRID_SERVICES]
    selected = dialog.select('Selecciona tu servicio Debrid', services)
    if selected < 0 or selected >= len(_DEBRID_SERVICES):
        return

    service_name, service_key, service_code = _DEBRID_SERVICES[selected]
    keyboard = xbmc.Keyboard('', 'Introduce la API de %s' % service_name, False)
    try:
        keyboard.setHiddenInput(False)
    except Exception:
        pass
    keyboard.doModal()
    if not keyboard.isConfirmed():
        return

    api_key = (keyboard.getText() or '').strip()
    if not api_key:
        dialog.notification('DARKY', 'No has introducido ninguna API.',
                            xbmcgui.NOTIFICATION_INFO, 3500)
        return
    if re.search(r'\s', api_key):
        dialog.ok('DARKY', 'La API contiene espacios o saltos de línea. Pégala de nuevo.')
        return

    try:
        generated = list(_build_debrid_manifests(service_key, api_key))
        items = load()

        # Solo puede quedar activa una configuración automática de
        # Torrentio y Peerflix con el mismo servicio Debrid.
        previous_pair = [x for x in items if x.get('generated_debrid_pair')]
        if previous_pair:
            if not dialog.yesno(
                'DARKY',
                'Ya hay una API Debrid configurada para Torrentio y Peerflix.\n'
                '¿Quieres sustituirla por %s?' % service_name
            ):
                return
            items = [x for x in items if not x.get('generated_debrid_pair')]

        for provider_name, url in generated:
            items = [x for x in items
                     if (x.get('url') or '').rstrip('/').lower() != url.rstrip('/').lower()]
            items.append({
                'name': provider_name,
                'url': url,
                'replaces': provider_name,
                'generated_debrid_pair': True,
                'debrid_service': service_key,
            })

        save(items)
        xbmc.log('[DARKY] API %s configurada para Torrentio y Peerflix.' % service_code,
                 xbmc.LOGINFO)
        dialog.notification(
            'DARKY',
            'Configurados Torrentio y Peerflix con %s.' % service_name,
            xbmcgui.NOTIFICATION_INFO, 5500
        )
    except Exception as exc:
        xbmc.log('[DARKY] No se pudo completar la configuración Debrid de Torrentio y Peerflix: %s' % exc,
                 xbmc.LOGERROR)
        dialog.ok('DARKY', str(exc))


class _RemoveManifestDialog(xbmcgui.WindowXMLDialog):
    """Diálogo único con lista seleccionable y botones Eliminar / Cancelar.

    WindowXMLDialog es una clase C++ de Kodi. Sus argumentos XML deben llegar
    en la propia llamada de construcción; no basta con pasarlos después desde
    __init__, porque Kodi valida la firma antes de ejecutar ese método.
    """
    def __init__(self, xml_file, script_path, default_skin='Default', default_res='1080i'):
        script_path, default_skin, default_res = resolve_window_xml(
            xml_file, script_path, default_skin, default_res
        )
        xbmcgui.WindowXMLDialog.__init__(self, xml_file, script_path, default_skin, default_res)
        self.items = []
        self.selected_urls = set()
        self.deleted_urls = []

    def set_items(self, items):
        self.items = list(items or [])
        self.selected_urls = set()
        self.deleted_urls = []

    def onInit(self):
        control = self.getControl(100)
        rows = []
        for item in self.items:
            name = item.get('name') or 'Complemento personalizado'
            host = urllib.parse.urlsplit(item.get('url', '')).netloc
            li = xbmcgui.ListItem(label='[ ]  ' + name)
            li.setLabel2(host)
            li.setProperty('darky.custom.url', item.get('url', ''))
            li.setProperty('darky.custom.name', name)
            rows.append(li)
        control.addItems(rows)
        if rows:
            self.setFocus(control)
        else:
            self.setFocus(self.getControl(102))

    def onAction(self, action):
        if action.getId() in (9, 10, 92):
            self.close()
            return True
        return False

    def onClick(self, control_id):
        if control_id == 101:
            if not self.selected_urls:
                xbmcgui.Dialog().notification(
                    'Darky', 'Marca uno o varios complementos para eliminarlos.',
                    xbmcgui.NOTIFICATION_INFO, 3000
                )
                return
            self.deleted_urls = list(self.selected_urls)
            self.close()
        elif control_id == 102:
            self.close()
        elif control_id == 100:
            # OK/clic sobre una fila marca o desmarca ese complemento.
            control = self.getControl(100)
            selected = control.getSelectedPosition()
            if selected < 0 or selected >= len(self.items):
                return
            row = control.getListItem(selected)
            url = row.getProperty('darky.custom.url')
            name = row.getProperty('darky.custom.name') or 'Complemento personalizado'
            if url in self.selected_urls:
                self.selected_urls.remove(url)
                row.setLabel('[ ]  ' + name)
            else:
                self.selected_urls.add(url)
                row.setLabel('[X]  ' + name)


def remove_from_list():
    items = load()
    if not items:
        xbmcgui.Dialog().ok('Darky', 'No hay complementos personalizados añadidos.')
        return
    dialog = _RemoveManifestDialog(
        'darky-custom-remove.xml', ADDON.getAddonInfo('path'), 'Default', '1080i'
    )
    dialog.set_items(items)
    dialog.doModal()
    selected_urls = set(url.rstrip('/').lower() for url in dialog.deleted_urls if url)
    del dialog
    if not selected_urls:
        return

    kept, removed = [], []
    for item in items:
        url = (item.get('url') or '').rstrip('/').lower()
        if url in selected_urls:
            removed.append(item.get('name') or 'Complemento personalizado')
        else:
            kept.append(item)

    if not removed:
        xbmcgui.Dialog().notification(
            'Darky', 'Los complementos seleccionados ya no están en la lista.',
            xbmcgui.NOTIFICATION_INFO, 3000
        )
        return
    save(kept)
    if len(removed) == 1:
        message = 'Complemento eliminado: %s' % removed[0]
    else:
        message = 'Se han eliminado %d complementos personalizados.' % len(removed)
    xbmcgui.Dialog().notification('Darky', message, xbmcgui.NOTIFICATION_INFO, 4000)
