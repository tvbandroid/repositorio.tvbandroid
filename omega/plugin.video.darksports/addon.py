# -*- coding: utf-8 -*-
# Plugin: Nada que ver
# Addon de canales y agenda de fútbol vía Acestream para Kodi

import sys
import os
import json
import re
import datetime

from urllib.parse import urlencode, parse_qsl, unquote_plus, quote
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError

import xbmc
import xbmcgui
import xbmcplugin
import xbmcaddon

# ---------------------------------------------------------------------------
# Constantes del addon
# ---------------------------------------------------------------------------
ADDON         = xbmcaddon.Addon()
ADDON_ID      = ADDON.getAddonInfo('id')
ADDON_NAME    = ADDON.getAddonInfo('name')
ADDON_VERSION = ADDON.getAddonInfo('version')
ADDON_PATH    = ADDON.getAddonInfo('path')
ICON          = os.path.join(ADDON_PATH, 'icon.png')
FANART        = os.path.join(ADDON_PATH, 'fanart.jpg')

HANDLE   = int(sys.argv[1])
BASE_URL = sys.argv[0]
PARAMS   = dict(parse_qsl(sys.argv[2][1:]))

# Añadir resources/lib al path para las libs de acestream integradas
_LIB_PATH = os.path.join(ADDON_PATH, 'resources', 'lib')
if _LIB_PATH not in sys.path:
    sys.path.insert(0, _LIB_PATH)


def _get_setting(key, default=''):
    val = ADDON.getSetting(key)
    return val if val else default


ACESTREAM_PORT   = _get_setting('acestream_port', '6878')
ACESTREAM_PATH   = _get_setting('acestream_path', '')

AGENDA_URLS = [
    
    'https://ciriaco.onrender.com/',
    'https://eventos-eight-dun.vercel.app/',
    'https://uk.4everproxy.com/secure/KpUm_WoxDYiMMqOAdEZifdMMb0AJKLdAbBX9Yf65kU_CCoqpUvCnHfFaTVnwEkBz',
]


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def log(msg, level=xbmc.LOGDEBUG):
    xbmc.log('[{}-{}]: {}'.format(ADDON_ID, ADDON_VERSION, msg), level)


def build_url(params):
    return '{}?{}'.format(BASE_URL, urlencode(params))


def fetch_url(url):
    """Realiza una petición HTTP y devuelve el contenido como texto."""
    try:
        headers = {
            'User-Agent': (
                'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/120.0.0.0 Safari/537.36'
            )
        }
        req      = Request(url, headers=headers)
        response = urlopen(req, timeout=15)
        data     = response.read().decode('utf-8', errors='ignore')
        response.close()
        return data
    except (URLError, HTTPError) as e:
        log('Error fetching {}: {}'.format(url, str(e)), xbmc.LOGERROR)
        #xbmcgui.Dialog().notification(
        #    ADDON_NAME, 'Error de conexión: {}'.format(str(e)), ICON, 5000
        #)
        return None


def add_menu_item(label, mode, is_folder=True, icon=None, description=''):
    """Añade un elemento de directorio al menú."""
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'fanart': FANART})
    li.setInfo('video', {'title': label, 'plot': description})
    url = build_url({'mode': mode})
    xbmcplugin.addDirectoryItem(HANDLE, url, li, is_folder)


# ---------------------------------------------------------------------------
# Menú principal
# ---------------------------------------------------------------------------
def main_menu():
    xbmcplugin.setPluginCategory(HANDLE, ADDON_NAME)
    xbmcplugin.setContent(HANDLE, 'videos')
    _add_nba_notice('***Puede ser necesario el uso de VPN para mostrar la agenda***')

    add_menu_item(
        label       = '[B][COLOR yellow]AGENDA[/COLOR][/B]',
        mode        = 'agenda',
        description = 'Partidos y eventos programados'
    )
    add_menu_item(
        label       = '[B][COLOR cyan]CANALES[/COLOR][/B]',
        mode        = 'canales',
        description = 'Canales de televisión en directo'
    )
    add_menu_item(
        label       = '[B][COLOR blue]NBA[/COLOR]DARK[COLOR red]REPLAY[/COLOR][/B]',
        mode        = 'nba',
        description = 'Partidos NBA en diferido'
    )

    # Avisos informativos también en el menú principal.
    
    _add_nba_notice('**Addon cedido para Acción Mutante**')

    xbmcplugin.endOfDirectory(HANDLE)


    
# ---------------------------------------------------------------------------
# Ruta del canales.json local empaquetado en el addon (copia de seguridad)
_CANALES_LOCAL = os.path.join(ADDON_PATH, 'resources', 'data', 'canales.json')


# ---------------------------------------------------------------------------
# Cache en memoria para no descargar canales.json en cada apertura de carpeta
# ---------------------------------------------------------------------------
_canales_cache = None


def _get_categorias():
    """Lee siempre el canales.json incluido en resources/data. No descarga una lista remota."""
    global _canales_cache
    if _canales_cache is not None:
        return _canales_cache

    try:
        with open(_CANALES_LOCAL, 'r', encoding='utf-8') as f:
            data = json.load(f)
        cats = data.get('categorias', [])
        if isinstance(cats, list) and cats:
            _canales_cache = cats
            log('Canales cargados desde archivo local: {} categorías, {} canales'.format(
                len(cats), sum(len(c.get('canales', [])) for c in cats)))
            return _canales_cache
        log('El canales.json local no contiene categorías válidas', xbmc.LOGERROR)
    except Exception as e:
        log('Error leyendo canales.json local: {}'.format(str(e)), xbmc.LOGERROR)
    return []


# ---------------------------------------------------------------------------
# Sección CANALES  → muestra las subcategorías
# ---------------------------------------------------------------------------
def show_canales():
    xbmcplugin.setPluginCategory(HANDLE, 'Canales')
    xbmcplugin.setContent(HANDLE, 'files')

    categorias = _get_categorias()
    for cat in categorias:
        nombre = cat['nombre']
        total  = len(cat.get('canales', []))
        label  = '[COLOR FF00FFFF]{}[/COLOR]  ({})'.format(nombre, total)

        li = xbmcgui.ListItem(label)
        li.setArt({'icon': ICON, 'thumb': ICON, 'fanart': FANART})
        li.setInfo('video', {'title': nombre})
        url = build_url({'mode': 'categoria', 'cat': nombre})
        xbmcplugin.addDirectoryItem(HANDLE, url, li, True)

    xbmcplugin.endOfDirectory(HANDLE)


# ---------------------------------------------------------------------------
# Sección de CATEGORÍA  → muestra todos los enlaces de esa categoría
# formato: "NOMBRE short_id --> FUENTE"  (igual que KodispainTV)
# ---------------------------------------------------------------------------
def show_categoria(cat_nombre):
    xbmcplugin.setPluginCategory(HANDLE, cat_nombre)
    xbmcplugin.setContent(HANDLE, 'videos')

    categorias = _get_categorias()
    canales = []
    for cat in categorias:
        if cat['nombre'].upper() == cat_nombre.upper():
            canales = cat.get('canales', [])
            break

    if not canales:
        xbmcgui.Dialog().notification(ADDON_NAME, 'No hay canales en esta categoría', ICON, 3000)
        xbmcplugin.endOfDirectory(HANDLE)
        return

    for canal in canales:
        nombre       = canal.get('nombre', '')
        acestream_id = canal.get('acestream_id', '')
        short_id     = canal.get('short_id', acestream_id[:4] if acestream_id else '')
        fuente       = canal.get('fuente', 'ELCANO')

        # Formato idéntico al de KodispainTV: "NOMBRE short_id --> FUENTE"
        label = '{} {} --> {}'.format(nombre, short_id, fuente)

        li = xbmcgui.ListItem(label)
        li.setArt({'icon': ICON, 'thumb': ICON, 'fanart': FANART})
        li.setInfo('video', {'title': label, 'genre': cat_nombre, 'mediatype': 'video'})
        li.setProperty('IsPlayable', 'true')

        ace_url = build_url({'mode': 'play', 'acestream_id': acestream_id, 'title': label})
        xbmcplugin.addDirectoryItem(HANDLE, ace_url, li, False)

    xbmcplugin.endOfDirectory(HANDLE)


# ---------------------------------------------------------------------------
# Agenda deportiva — helpers de scraping
# ---------------------------------------------------------------------------

def _strip_html(raw):
    """Elimina tags HTML y normaliza espacios."""
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', raw)).strip()


def _fetch_agenda_html(url, index):
    """Descarga el HTML de una URL de agenda usando urllib (sin dependencias externas)."""
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    xbmcgui.Dialog().notification(
        'Agenda', 'Probando servidor {}...'.format(index + 1),
        xbmcgui.NOTIFICATION_INFO, 1000
    )

    # 1 — Directo
    try:
        req = Request(url, headers=headers)
        r = urlopen(req, timeout=10)
        html = r.read().decode('utf-8', errors='ignore')
        r.close()
        log('Agenda servidor {}: {} bytes'.format(index + 1, len(html)))
        if len(html) > 500:
            return html
    except Exception as e:
        log('Agenda servidor {} directo fallido: {}'.format(index + 1, e), xbmc.LOGWARNING)

    # 2 — allorigins.win
    try:
        proxy_url = 'https://api.allorigins.win/get?url={}'.format(quote(url))
        req = Request(proxy_url, headers=headers)
        r = urlopen(req, timeout=15)
        data = json.loads(r.read().decode('utf-8', errors='ignore'))
        r.close()
        if data.get('contents') and len(data['contents']) > 500:
            log('Agenda allorigins servidor {}: {} bytes'.format(index + 1, len(data['contents'])))
            return data['contents']
    except Exception as e:
        log('Agenda allorigins servidor {} fallido: {}'.format(index + 1, e), xbmc.LOGWARNING)

    # 3 — corsproxy.io
    try:
        proxy_url = 'https://corsproxy.io/?{}'.format(quote(url))
        req = Request(proxy_url, headers=headers)
        r = urlopen(req, timeout=15)
        html = r.read().decode('utf-8', errors='ignore')
        r.close()
        log('Agenda corsproxy servidor {}: {} bytes'.format(index + 1, len(html)))
        if len(html) > 500:
            return html
    except Exception as e:
        log('Agenda corsproxy servidor {} fallido: {}'.format(index + 1, e), xbmc.LOGWARNING)

    log('Agenda: todos los metodos fallaron para servidor {} ({})'.format(index + 1, url), xbmc.LOGERROR)
    return None


def _parse_agenda_events(html):
    """
    Extrae eventos del HTML del servidor de agenda.
    Usa parser regex (sin dependencias externas).
    """
    return _parse_agenda_regex(html)


def _parse_agenda_bs4(html):
    """Parseo robusto con BeautifulSoup."""
    from bs4 import BeautifulSoup
    today = datetime.datetime.now().strftime('%d/%m/%Y')
    soup  = BeautifulSoup(html, 'html.parser')

    # Buscar tabla del día de hoy
    table = None
    for h2 in soup.find_all('h2', class_='fecha'):
        if today in h2.get_text():
            table = h2.find_next_sibling('table')
            break
    if not table:
        table = soup.find('table')
    if not table:
        log('Agenda BS4: no se encontró tabla', xbmc.LOGWARNING)
        return []

    events = []
    for row in table.find_all('tr'):
        cols = row.find_all('td')
        if len(cols) < 5:
            continue

        if len(cols) == 5:
            time_val    = cols[0].get_text(strip=True)
            sport       = cols[1].get_text(strip=True)
            competition = cols[2].get_text(strip=True)
            event_name  = cols[3].get_text(strip=True)
            links_col   = cols[4]
        else:
            time_val    = cols[1].get_text(strip=True)
            sport       = cols[2].get_text(strip=True)
            competition = cols[3].get_text(strip=True)
            event_name  = cols[4].get_text(strip=True)
            links_col   = cols[5]

        if not time_val and not event_name:
            continue

        links = []
        for a in links_col.find_all('a'):
            href = a.get('href', '')
            m = re.search(r'acestream://([a-f0-9]{40})', href)
            if m:
                name = a.get_text(strip=True).replace('\u25b6', '').strip() or 'Ver'
                links.append({'id': m.group(1), 'name': name})

        if links:
            events.append({
                'time'        : time_val,
                'sport'       : sport,
                'competition' : competition,
                'event_name'  : event_name,
                'links'       : links,
            })

    log('Agenda BS4: {} eventos encontrados'.format(len(events)))
    return events


def _parse_agenda_regex(html):
    """Parseo de fallback con regex."""
    today = datetime.datetime.now().strftime('%d/%m/%Y')

    table_html = None
    for m in re.finditer(
        r'<h2[^>]*class=["\'][^"\']*fecha[^"\']*["\'][^>]*>(.*?)</h2>',
        html, re.IGNORECASE | re.DOTALL
    ):
        if today in m.group(1):
            rest = html[m.end():]
            t = re.search(r'<table[\s\S]*?</table>', rest, re.IGNORECASE)
            if t:
                table_html = t.group(0)
            break

    if not table_html:
        t = re.search(r'<table[\s\S]*?</table>', html, re.IGNORECASE)
        table_html = t.group(0) if t else None

    if not table_html:
        log('Agenda regex: no se encontró tabla', xbmc.LOGWARNING)
        return []

    href_re = re.compile(r'href=["\']?acestream://([a-f0-9]{40})["\']?', re.IGNORECASE)
    events  = []

    for row_m in re.finditer(r'<tr[^>]*>([\s\S]*?)</tr>', table_html, re.IGNORECASE):
        cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', row_m.group(1), re.IGNORECASE)
        if len(cells) < 5:
            continue

        if len(cells) == 5:
            time_val, sport, competition, event_name, links_html = (
                _strip_html(cells[0]), _strip_html(cells[1]),
                _strip_html(cells[2]), _strip_html(cells[3]), cells[4]
            )
        else:
            time_val, sport, competition, event_name, links_html = (
                _strip_html(cells[1]), _strip_html(cells[2]),
                _strip_html(cells[3]), _strip_html(cells[4]), cells[5]
            )

        if not time_val and not event_name:
            continue

        links = []
        for a_m in re.finditer(r'<a[^>]*>([\s\S]*?)</a>', links_html, re.IGNORECASE):
            id_m = href_re.search(a_m.group(0))
            if id_m:
                name = _strip_html(a_m.group(1)).replace('\u25b6', '').strip() or 'Ver'
                links.append({'id': id_m.group(1), 'name': name})

        if links:
            events.append({
                'time'        : time_val,
                'sport'       : sport,
                'competition' : competition,
                'event_name'  : event_name,
                'links'       : links,
            })

    log('Agenda regex: {} eventos encontrados'.format(len(events)))
    return events


# ---------------------------------------------------------------------------
# Sección NBA
# ---------------------------------------------------------------------------


    xbmcplugin.endOfDirectory(HANDLE)


# ---------------------------------------------------------------------------
# Sección AGENDA
# ---------------------------------------------------------------------------
def show_agenda():
    xbmcplugin.setPluginCategory(HANDLE, 'Agenda')
    xbmcplugin.setContent(HANDLE, 'videos')

    events = []
    failed_urls = []
    for i, url in enumerate(AGENDA_URLS):
        log('Agenda: probando servidor {} ({})'.format(i + 1, url))
        html = _fetch_agenda_html(url, i)
        if not html:
            failed_urls.append(str(i + 1))
            continue
        events = _parse_agenda_events(html)
        if events:
            log('Agenda: {} eventos cargados desde servidor {}'.format(len(events), i + 1))
            break
        else:
            log('Agenda: HTML recibido pero 0 eventos parseados en servidor {}'.format(i + 1), xbmc.LOGWARNING)

    if not events:
        detail = 'Servidores fallidos: {}'.format(', '.join(failed_urls)) if failed_urls else 'Parse fallido'
        log('Agenda: FALLO TOTAL - {}'.format(detail), xbmc.LOGERROR)
        xbmcgui.Dialog().ok(
            ADDON_NAME,
            'No se ha podido cargar la agenda deportiva.\n\n{}\n\nRevisa el log de Kodi para más detalles.'.format(detail)
        )
        xbmcplugin.endOfDirectory(HANDLE)
        return

    for ev in events:
        time_val    = ev['time']
        sport       = ev['sport']
        competition = ev['competition']
        event_name  = ev['event_name']
        links       = ev['links']

        label = '[COLOR FFFFFF00][{}][/COLOR] [COLOR FF32CD32][{}][/COLOR] {} [I]({})[/I]'.format(
            time_val, sport, event_name, competition
        )

        if len(links) == 1:
            li = xbmcgui.ListItem(label)
            li.setArt({'icon': ICON, 'thumb': ICON, 'fanart': FANART})
            li.setInfo('video', {'title': event_name, 'plot': competition, 'mediatype': 'video'})
            li.setProperty('IsPlayable', 'true')
            url_item = build_url({'mode': 'play', 'acestream_id': links[0]['id'], 'title': label})
            xbmcplugin.addDirectoryItem(HANDLE, url_item, li, False)
        else:
            label_multi = label + ' [COLOR FFFFFF00]({} canales)[/COLOR]'.format(len(links))
            li = xbmcgui.ListItem(label_multi)
            li.setArt({'icon': ICON, 'thumb': ICON, 'fanart': FANART})
            li.setInfo('video', {'title': event_name, 'plot': competition})
            url_item = build_url({
                'mode'  : 'event_links',
                'links' : json.dumps(links),
                'title' : event_name,
            })
            xbmcplugin.addDirectoryItem(HANDLE, url_item, li, True)

    xbmcplugin.endOfDirectory(HANDLE)


def show_event_links(links_json, title):
    """Muestra los canales disponibles para un evento con múltiples enlaces."""
    xbmcplugin.setPluginCategory(HANDLE, title)
    xbmcplugin.setContent(HANDLE, 'videos')

    try:
        links = json.loads(links_json)
    except (ValueError, TypeError):
        xbmcplugin.endOfDirectory(HANDLE)
        return

    for link in links:
        name   = link.get('name', 'Ver')
        ace_id = link.get('id', '')
        label  = '[COLOR FF00FF00]Ver en:[/COLOR] {}'.format(name)
        li = xbmcgui.ListItem(label)
        li.setArt({'icon': ICON, 'thumb': ICON, 'fanart': FANART})
        li.setInfo('video', {'title': title, 'mediatype': 'video'})
        li.setProperty('IsPlayable', 'true')
        url_item = build_url({'mode': 'play', 'acestream_id': ace_id, 'title': title})
        xbmcplugin.addDirectoryItem(HANDLE, url_item, li, False)

    xbmcplugin.endOfDirectory(HANDLE)


# ---------------------------------------------------------------------------
# Reproducción vía Acestream — delegado en horus_player embebido
# ---------------------------------------------------------------------------
def play_acestream(acestream_id, title=''):
    from horus_player import play
    play(acestream_id, title=title, port=int(ACESTREAM_PORT), ace_path=ACESTREAM_PATH)


# ---------------------------------------------------------------------------
# NBA DARK REPLAY — integrado dentro de addon.py
# No ejecuta un segundo archivo Python: comparte HANDLE, ADDON y el enrutador
# del plugin principal. Icono/fanart propios desde resources/lib/nbamedia.
# ---------------------------------------------------------------------------
import time
import urllib.parse
import urllib.request
import html
import xbmcvfs

NBA_BASE = 'https://basketballreplays.net/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125 Safari/537.36'
ICON_PATH = os.path.join(ADDON_PATH, 'resources', 'lib', 'nbamedia', 'icon.png')
if not os.path.isfile(ICON_PATH):
    ICON_PATH = os.path.join(ADDON_PATH, 'icon.png')
FANART_PATH = os.path.join(ADDON_PATH, 'resources', 'lib', 'nbamedia', 'fanart.jpg')
if not os.path.isfile(FANART_PATH):
    FANART_PATH = os.path.join(ADDON_PATH, 'fanart.jpg')

def get_page(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': NBA_BASE, 'Cache-Control': 'no-cache, no-store', 'Pragma': 'no-cache'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode('utf-8', 'replace')

def clean(s):
    s = re.sub(r'<[^>]+>', ' ', s)
    s = html.unescape(s)
    return re.sub(r'\s+', ' ', s).strip()

def make_url(action, **kwargs):
    return build_url(dict(mode='nba', action=action, **kwargs))


def _return_marker_path():
    """Ruta del marcador que evita reabrir el cuadro de búsqueda al volver del vídeo."""
    try:
        profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    except Exception:
        profile = xbmc.translatePath('special://profile/addon_data/plugin.video.nbadarkreplay/')
    return os.path.join(profile, 'return_root_after_search_v3.flag')


def _mark_return_to_root():
    try:
        path = _return_marker_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as marker:
            marker.write(str(time.time()))
    except Exception as e:
        xbmc.log('Nba Darkreplay: no se pudo guardar marca de retorno: %s' % e, xbmc.LOGDEBUG)


def _return_marker_state():
    """No redirigir durante la inicialización del vídeo; hacerlo al volver después."""
    path = _return_marker_path()
    try:
        if not os.path.isfile(path):
            return 'none'
        age = time.time() - os.path.getmtime(path)
        # Kodi puede volver a consultar el directorio padre justo al iniciar el
        # elemento resuelto. Si la marca acaba de crearse, no navegar ni volver
        # a abrir el diálogo de búsqueda: cerrar esta consulta vacía y conservar
        # la marca para la restauración real tras detener el vídeo.
        if 0 <= age < 15:
            xbmc.log('Nba Darkreplay: marca de retorno reciente (%ds); no interrumpir inicio del vídeo' % int(age), xbmc.LOGDEBUG)
            return 'recent'
        try:
            os.remove(path)
        except Exception:
            pass
        return 'return' if 15 <= age <= 4 * 60 * 60 else 'expired'
    except Exception as e:
        xbmc.log('Nba Darkreplay: error comprobando marca de retorno: %s' % e, xbmc.LOGDEBUG)
        return 'none'


def _clear_return_marker():
    try:
        path = _return_marker_path()
        if os.path.isfile(path):
            os.remove(path)
    except Exception:
        pass


def _redirect_root_and_finish():
    # La ruta de resultados sigue siendo action=search; al restaurarla tras el
    # vídeo, sustituimos esa carpeta por el menú raíz antes de mostrar otro diálogo.
    xbmc.executebuiltin('Container.Update(%s,replace)' % make_url('root'))
    xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)


def add_item(label, url, folder=True, info=None, art=None):
    li = xbmcgui.ListItem(label=label)
    li.setInfo('video', info or {'title': label, 'mediatype': 'video' if not folder else 'videos'})
    # Mantener el icono y el fanart del addon en todas las carpetas y resultados.
    artwork = {'icon': ICON_PATH, 'thumb': ICON_PATH, 'poster': ICON_PATH, 'fanart': FANART_PATH}
    if art:
        artwork.update(art)
    li.setArt(artwork)
    li.setProperty('IsPlayable', 'true' if not folder else 'false')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)

def list_links(page_url, season=False):
    source = get_page(page_url)
    anchors = re.findall(r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>', source, re.I|re.S)
    seen = set(); games=[]; seasons=[]; page_links=[]
    for before, raw_href, after, label_html in anchors:
        label = clean(label_html)
        attrs = (before + ' ' + after).lower()
        href = urllib.parse.urljoin(page_url, html.unescape(raw_href)).split('#')[0]
        if not label or not href.startswith(('https://basketballreplays.net/','http://basketballreplays.net/')): continue
        if href.rstrip('/') == NBA_BASE.rstrip('/') and not re.search(r'^(home|nba full game replays?)$', label, re.I): continue
        if re.search(r'\b(?:rel=["\']?next|next-page|pagination-next)\b', attrs, re.I) or label in ('»','›','Next','Next »'):
            page_links.append((label, href, True))
            continue
        if re.fullmatch(r'\d+', label):
            page_links.append((label, href, False))
            continue
        if href in seen: continue
        seen.add(href)
        if re.search(r'NBA\s+20\d\d-\d\d', label, re.I) or re.search(r'NBA\s+20\d\d-\d\d', href, re.I):
            seasons.append((label,href)); continue
        # No tratar el título/cabecera genérico de la web como si fuese un partido.
        if re.fullmatch(r'NBA\s+Full\s+Game\s+Replays?', label, re.I):
            continue
        if re.search(r'NBA.*(Full Game Replay|Replay)', label, re.I) or re.search(r'full.game.replay', href, re.I):
            games.append((label,href))
    # Mostrar solo el enlace de avance, nunca todos los números de paginación.
    next_pages = [(label, href) for label, href, is_next in page_links if is_next]
    if not next_pages:
        current = 1
        path = urllib.parse.urlparse(page_url).path
        m = re.search(r'(?:/page/|/page-)(\d+)', path, re.I)
        if m: current = int(m.group(1))
        else:
            q = urllib.parse.parse_qs(urllib.parse.urlparse(page_url).query)
            try: current = int((q.get('page') or ['1'])[0])
            except Exception: current = 1
        nums = []
        for label, href, _ in page_links:
            if label.isdigit() and int(label) > current:
                nums.append((int(label), href))
        if nums:
            next_pages = [(str(min(nums, key=lambda x: x[0])[0]), min(nums, key=lambda x: x[0])[1])]
    pages = next_pages[:1]
    return source, games, seasons, pages

def _add_nba_notice(text):
    # Entrada informativa no reproducible, sin icono y sin acción al pulsarla.
    item = xbmcgui.ListItem(label='[COLOR orange][B]{}[/B][/COLOR]'.format(text))
    item.setArt({'icon': 'None', 'thumb': 'None', 'poster': 'None', 'fanart': FANART_PATH})
    item.setInfo('video', {'title': text, 'plot': ''})
    item.setProperty('IsPlayable', 'false')
    xbmcplugin.addDirectoryItem(
        handle=HANDLE,
        url=make_url('notice'),
        listitem=item,
        isFolder=False
    )

def root_menu():
    # BasketballReplays.net es la única agenda. Basketball-Video se consulta
    # únicamente en segundo plano para añadir el servidor Dailymotion al partido.
    # Aviso superior.
    _add_nba_notice('***Puede ser necesario el uso de VPN para reproducir partidos***')

    add_item('[B][COLOR yellow]Partidos NBA[/COLOR][/B]', make_url('listing', url=NBA_BASE), True,
             {'plot':'Agenda diaria de partidos'})
    add_item('[B][COLOR cyan]Buscar partidos[/COLOR][/B]', make_url('search', back=make_url('root')), True,
             {'plot':'Buscar partidos de un equipo'})

    xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)


def _search_date(item):
    """Fecha del partido en el título o URL; las fechas desconocidas quedan al final."""
    import datetime
    title, href = item
    text_to_scan = html.unescape((title or '') + ' ' + (href or ''))
    months = {'january':1,'february':2,'march':3,'april':4,'may':5,'june':6,
              'july':7,'august':8,'september':9,'october':10,'november':11,'december':12}
    m = re.search(r'\b(\d{1,2})[- ]+(January|February|March|April|May|June|July|August|September|October|November|December)[- ,]+(20\d{2})\b', text_to_scan, re.I)
    if m:
        try:
            return datetime.date(int(m.group(3)), months[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            pass
    m = re.search(r'\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b', text_to_scan)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    # Formato habitual en Basketball-Video y algunas páginas: October 22, 2026
    m = re.search(r'\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(20\d{2})\b', text_to_scan, re.I)
    if m:
        try:
            return datetime.date(int(m.group(3)), months[m.group(1).lower()], int(m.group(2)))
        except ValueError:
            pass
    return datetime.date(1970, 1, 1)


def _team_query_matches(query, title, href):
    """Coincidencia flexible: acepta las primeras 3 letras de cualquier equipo."""
    aliases = {
        'atl':'atlanta hawks', 'bos':'boston celtics', 'bkn':'brooklyn nets',
        'cha':'charlotte hornets', 'chi':'chicago bulls', 'cle':'cleveland cavaliers',
        'dal':'dallas mavericks', 'den':'denver nuggets', 'det':'detroit pistons',
        'gsw':'golden state warriors', 'gs':'golden state warriors', 'hou':'houston rockets',
        'ind':'indiana pacers', 'lac':'la clippers', 'lal':'los angeles lakers',
        'mem':'memphis grizzlies', 'mia':'miami heat', 'mil':'milwaukee bucks',
        'min':'minnesota timberwolves', 'nop':'new orleans pelicans', 'nyk':'new york knicks',
        'okc':'oklahoma city thunder', 'orl':'orlando magic', 'phi':'philadelphia 76ers',
        'phx':'phoenix suns', 'por':'portland trail blazers', 'sac':'sacramento kings',
        'sas':'san antonio spurs', 'tor':'toronto raptors', 'uta':'utah jazz',
        'was':'washington wizards',
    }
    q = clean(query).lower()
    if len(q) < 3:
        return False
    hay = clean((title or '') + ' ' + urllib.parse.urlparse(href or '').path.replace('-', ' ')).lower()
    hay = re.sub(r'[^a-z0-9]+', ' ', hay).strip()
    qnorm = re.sub(r'[^a-z0-9]+', ' ', q).strip()
    if qnorm in hay:
        return True
    # Un código NBA de tres letras también busca el nombre completo del equipo.
    compact = re.sub(r'[^a-z0-9]', '', q)
    if compact in aliases and aliases[compact] in hay:
        return True
    qparts = qnorm.split()
    hparts = hay.split()
    # Cada palabra introducida debe coincidir con el comienzo de una palabra del partido.
    # Así "lak" encuentra Lakers, "gold sta" encuentra Golden State, etc.
    return all(any(token.startswith(part) for token in hparts) for part in qparts if len(part) >= 3) and any(len(part) >= 3 for part in qparts)


def search_menu(query=None, page_url=None, back_url=None):
    if query is None:
        query = xbmcgui.Dialog().input(
            'Buscar equipo NBA (mínimo 3 caracteres)',
            type=xbmcgui.INPUT_ALPHANUM
        )
        if not query or not query.strip():
            # Al cancelar la ventana, vuelve a la carpeta desde la que se abrió el buscador.
            xbmc.executebuiltin('Container.Update(%s, replace)' % (back_url or make_url('root')))
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
            return
        query = query.strip()
        if len(query) < 3:
            xbmcgui.Dialog().ok('Nba Darkreplay', 'Escribe al menos 3 caracteres del nombre o código del equipo.')
            xbmc.executebuiltin('Container.Update(%s, replace)' % make_url('search', back=back_url or make_url('root')))
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
            return
        # Ejecutar la búsqueda en esta misma invocación. Container.Update aquí hacía que
        # Kodi cerrase el directorio antes de pintar los resultados en algunas versiones.
        return search_menu(query=query, page_url=NBA_BASE, back_url=back_url)

    try:
        query = str(query or '').strip()
        if len(query) < 3:
            xbmcgui.Dialog().notification('Nba Darkreplay', 'La búsqueda necesita al menos 3 caracteres.', xbmcgui.NOTIFICATION_INFO, 4000)
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
            return

        current_url = page_url or NBA_BASE
        visited = set()
        matches = []
        max_pages = 45
        for page_num in range(max_pages):
            if not current_url or current_url in visited:
                break
            visited.add(current_url)
            try:
                source, games, seasons, pages = list_links(current_url)
            except Exception as page_error:
                xbmc.log('Nba Darkreplay: error leyendo página de búsqueda %s: %s' % (current_url, page_error), xbmc.LOGWARNING)
                break

            # Si la detección habitual del listado no reconoce el texto del tema,
            # recoger también enlaces de partidos por URL y título, sin incluir paginación.
            if not games:
                anchors = re.findall(r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>', source, re.I | re.S)
                for before, raw_href, after, label_html in anchors:
                    label = clean(label_html)
                    href = urllib.parse.urljoin(current_url, html.unescape(raw_href)).split('#')[0]
                    if not label or not href.startswith(('https://basketballreplays.net/', 'http://basketballreplays.net/')):
                        continue
                    if re.search(r'/(?:page|category|tag|search)(?:/|$)', urllib.parse.urlparse(href).path, re.I):
                        continue
                    if re.search(r'(?:full.game.replay|nba_full_game_replay|nba.full.game.replay)', href + ' ' + label, re.I):
                        games.append((label, href))

            for title, href in games:
                if _team_query_matches(query, title, href):
                    matches.append((_search_date((title, href)), title, href))

            next_links = _pagination_links(source, current_url)
            next_url = next_links[0][1] if next_links else None
            if not next_url or next_url in visited:
                break
            current_url = next_url

        matches.sort(key=lambda item: (item[0], item[1].lower()), reverse=True)
        shown = set()
        count = 0
        for date_value, label, href in matches:
            key = re.sub(r'[^a-z0-9]+', ' ', label.lower()).strip()
            if key in shown:
                continue
            shown.add(key)
            add_item('[B][COLOR cyan]%s[/COLOR][/B]' % label,
                     make_url('game', url=href, from_search=1), False,
                     {'title': label, 'plot': 'Partido completo de la NBA', 'mediatype': 'video'})
            count += 1

        if not count:
            xbmcgui.Dialog().notification(
                'Nba Darkreplay',
                'No se encontraron partidos para «%s» en las %d páginas consultadas.' % (query, len(visited)),
                xbmcgui.NOTIFICATION_INFO, 5000)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
    except Exception as e:
        xbmc.log('Nba Darkreplay search error: %s' % e, xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Nba Darkreplay', 'Error al procesar la lista de partidos.', xbmcgui.NOTIFICATION_ERROR, 5000)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)


def _pagination_links(source, page_url):
    links=[]
    anchors = re.findall(r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>', source, re.I|re.S)
    numeric=[]
    for before, raw_href, after, label_html in anchors:
        label=clean(label_html)
        attrs=(before+' '+after).lower()
        href=urllib.parse.urljoin(page_url,html.unescape(raw_href)).split('#')[0]
        if not href.startswith(('https://basketballreplays.net/','http://basketballreplays.net/')):
            continue
        if href.rstrip('/') == page_url.rstrip('/'):
            continue
        is_next = bool(re.search(r'rel\s*=\s*["\']?[^"\']*next|pagination-next|next-page|older|next posts', attrs+' '+label.lower(), re.I))
        if label.lower().strip() in ('»','›','next','next »','older posts','older','next page','previous entries'):
            is_next = True
        if is_next:
            links.append(('[B][COLOR orange]Página siguiente[/COLOR][/B]', href, True))
        elif label.isdigit():
            numeric.append((int(label),href))
    if links:
        return links[:1]

    # Fallback por paginación numérica de WordPress: coger el número inmediatamente posterior.
    path=urllib.parse.urlparse(page_url).path
    m=re.search(r'(?:/page/|/page-)(\d+)',path,re.I)
    current=int(m.group(1)) if m else 1
    for n,h in sorted(numeric):
        if n == current+1:
            return [('[B][COLOR orange]Página siguiente[/COLOR][/B]',h,True)]
    # Fallback común cuando la URL de página 2+ no incluye /page/N.
    if current == 1 and numeric:
        greater=[(n,h) for n,h in numeric if n > 1]
        if greater:
            n,h=min(greater)
            return [('[B][COLOR orange]Página siguiente[/COLOR][/B]',h,True)]
    return []

def listing(url):
    try:
        # Siempre consultar la página al entrar, sin reutilizar una carpeta almacenada.
        source, games, seasons, pages = list_links(url)
        def listing_date(item):
            text_to_scan = item[0] + ' ' + item[1]
            m = re.search(r'\b(\d{1,2})[- ]+(January|February|March|April|May|June|July|August|September|October|November|December)[- ,]+(20\d{2})\b', text_to_scan, re.I)
            if m:
                months = {'january':1,'february':2,'march':3,'april':4,'may':5,'june':6,'july':7,'august':8,'september':9,'october':10,'november':11,'december':12}
                return (int(m.group(3)), months[m.group(2).lower()], int(m.group(1)))
            m = re.search(r'\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b', text_to_scan)
            return (int(m.group(1)),int(m.group(2)),int(m.group(3))) if m else (0,0,0)
        games.sort(key=listing_date, reverse=True)
        # Deduplicar por título normalizado además de por URL; evitar que enlaces repetidos
        # del tema de la web dupliquen un mismo partido en Kodi.
        shown_titles = set()
        for label, href in games:
            title_key = re.sub(r'[^a-z0-9]+', ' ', label.lower()).strip()
            if title_key in shown_titles:
                continue
            shown_titles.add(title_key)
            add_item('[B][COLOR cyan]%s[/COLOR][/B]' % label, make_url('game', url=href), False, {'title':label,'plot':'Partido completo de la NBA','mediatype':'video'})
        # Las categorías de temporada se omiten: la agenda principal es la fuente dinámica.
        for label, href, is_next in _pagination_links(source, url):
            add_item(label, make_url('listing', url=href), True)
        if not games:
            xbmcgui.Dialog().notification('Nba Darkreplay','No se detectaron partidos en esta página. La web puede no haber publicado nuevos encuentros todavía.', xbmcgui.NOTIFICATION_INFO, 5000)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
    except Exception as e:
        xbmc.log('Nba Darkreplay listing error: %s' % e, xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Nba Darkreplay','No se pudo cargar la lista. Comprueba tu conexión.', xbmcgui.NOTIFICATION_ERROR, 5000)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)

def bvideo_listing(url):
    try:
        page = get_page(url)
        anchors = re.findall(r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>', page, re.I|re.S)
        games=[]; seen=set(); next_url=None
        for before, raw, after, label_html in anchors:
            label=clean(label_html); href=urllib.parse.urljoin(url, html.unescape(raw)).split('#')[0]
            host=(urllib.parse.urlparse(href).hostname or '').lower()
            if host not in ('basketball-video.com','www.basketball-video.com') or not label or href.rstrip('/')==BVIDEO.rstrip('/'): continue
            attrs=(before+' '+after).lower()
            if re.search(r'rel=["\']?next|pagination-next',attrs,re.I) or label.strip() in ('»','›','Next','Next »'):
                if href != url: next_url=href
                continue
            if not re.search(r'(nba|replay|full.game)', label+' '+urllib.parse.urlparse(href).path, re.I): continue
            if href not in seen: seen.add(href); games.append((label,href))
        games.sort(key=lambda x:_search_date(x), reverse=True)
        for label,href in games:
            add_item('[B][COLOR cyan]%s[/COLOR][/B]' % label, make_url('game_bvideo',url=href), False, {'title':label,'plot':'Partido NBA - Basketball-Video','mediatype':'video'})
        if next_url: add_item('[B][COLOR orange]Página siguiente[/COLOR][/B]',make_url('bvideo_listing',url=next_url),True)
        if not games: xbmcgui.Dialog().notification('Nba Darkreplay','No se detectaron partidos en Basketball-Video.',xbmcgui.NOTIFICATION_INFO,4000)
        xbmcplugin.endOfDirectory(HANDLE,succeeded=True,cacheToDisc=False)
    except Exception as e:
        xbmc.log('Nba Darkreplay Basketball-Video listing error: %s' % e,xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Nba Darkreplay','No se pudo cargar Basketball-Video.',xbmcgui.NOTIFICATION_ERROR,4000)
        xbmcplugin.endOfDirectory(HANDLE,succeeded=False,cacheToDisc=False)


def _dailymotion_urls_from_page(page, page_url):
    """Extrae enlaces/iframes Dailymotion de HTML y de configuraciones JS."""
    decoded = html.unescape(page).replace('\\/', '/').replace('\\u0026', '&')
    found = []
    patterns = [
        r'<iframe\b[^>]*\b(?:src|data-src|data-embed|data-url)=["\']([^"\']+)',
        r'<(?:a|source|video|embed|div)\b[^>]*\b(?:href|src|data-src|data-url|data-embed|data-link|data-video)=["\']([^"\']+)',
        r'((?:https?:)?//(?:www\.)?(?:dailymotion\.com/(?:embed/video|video)/[\w-]+|dai\.ly/[\w-]+)(?:[^"\'\s<>]*)?)',
        r'["\'](?:url|file|link|embed|src|video_url)["\']\s*:\s*["\']([^"\']*(?:dailymotion\.com|dai\.ly)[^"\']*)',
        r'(?:dailymotion\.com/(?:embed/video|video)/)([\w-]+)',
    ]
    for pattern in patterns:
        for raw in re.findall(pattern, decoded, re.I):
            raw = html.unescape(raw.strip()).replace('\\/', '/')
            if pattern.endswith(r'([\w-]+)') and re.fullmatch(r'[\w-]+', raw):
                raw = 'https://www.dailymotion.com/video/' + raw
            if raw.startswith('//'):
                raw = 'https:' + raw
            if raw.startswith(('http://','https://')):
                u = urllib.parse.urljoin(page_url, raw)
                host = (urllib.parse.urlparse(u).hostname or '').lower()
                if host == 'dai.ly' or host.endswith('dailymotion.com'):
                    if u not in found:
                        found.append(u)
    return found


def _bvideo_server_targets(page, page_url):
    """Extrae enlaces únicamente del bloque de cada servidor de Basketball-Video.

    No busca enlaces Watch por toda la página: ese comportamiento asociaba anuncios
    y enlaces antiguos de otras webs con los servidores OK/DM del partido actual.
    """
    found = {'ok': [], 'fm': [], 'dm': [], 'lulu': []}
    markers = list(re.finditer(r'Server\s*#?\s*([123])', page, re.I))
    if not markers:
        xbmc.log('Nba Darkreplay: no se detectaron cabeceras Server #1/#2 en %s' % page_url, xbmc.LOGWARNING)
        return found
    for i, marker in enumerate(markers):
        block_start = marker.start()
        block_end = markers[i + 1].start() if i + 1 < len(markers) else len(page)
        block = page[block_start:block_end]
        # El nombre del servidor puede aparecer dentro de una etiqueta cercana.
        header = clean(block[:900]).lower()
        kind = None
        # Primero identificar LuluStream por el nombre visible del servidor o por
        # sus dominios alternativos; si no, Server #3 podría clasificarse como FM.
        if re.search(r'lulustream|luluvdo|luluvdoo|luluvid|lulucdn', header, re.I):
            kind = 'lulu'
        elif re.search(r'\b(?:ok\.ru|okru|server\s*#?\s*1\s*\(?\s*ok)\b', header):
            kind = 'ok'
        elif re.search(r'filemoon|\bfm\b|server\s*#?\s*3\s*\(?\s*fm', header):
            kind = 'fm'
        elif re.search(r'\b(?:dailymotion|\bdm\b|server\s*#?\s*2\s*\(?\s*dm)\b', header):
            kind = 'dm'
        # Server #1/#2 son los identificadores publicados por el sitio; usar el
        # número solo si el texto no expone el proveedor en el encabezado.
        if kind is None:
            kind = 'ok' if marker.group(1) == '1' else ('dm' if marker.group(1) == '2' else 'fm')
        if kind is None:
            continue
        for before, raw_href, after, label_html in re.findall(
                r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>', block, re.I | re.S):
            label = clean(label_html).lower()
            attrs = (before + ' ' + after).lower()
            # Aceptar solo controles de reproducción dentro del bloque del servidor.
            # Los enlaces Lulu a veces solo muestran el nombre del host o un botón
            # genérico; aceptarlos únicamente dentro del bloque Lulu identificado.
            is_lulu_href = _is_lulustream_url(urllib.parse.urljoin(page_url, html.unescape(raw_href.strip())))
            is_lulu_label = bool(re.search(r'lulustream|luluvdo|luluvdoo|luluvid|lulucdn', label + ' ' + attrs, re.I))
            if not (re.search(r'\bwatch\b|\bplay\b|\bver\b|\bpart\s*[12]\b|\bfull\s*hd\b', label)
                    or re.search(r'watch|player|video|embed', attrs)
                    or (kind == 'lulu' and (is_lulu_href or is_lulu_label))):
                continue
            href = urllib.parse.urljoin(page_url, html.unescape(raw_href.strip()))
            if not href.startswith(('http://', 'https://')):
                continue
            target_kind = 'lulu' if (kind == 'lulu' or is_lulu_href or is_lulu_label) else kind
            target_label = 'LuluStream' if target_kind == 'lulu' else (label or ('Watch ' + kind.upper()))
            item = (href, target_label)
            if item not in found[target_kind]:
                found[target_kind].append(item)
        # Algunos diseños colocan el iframe directamente en el bloque del servidor.
        for raw in re.findall(r'<iframe\b[^>]*\b(?:src|data-src)=["\']([^"\']+)', block, re.I):
            href = urllib.parse.urljoin(page_url, html.unescape(raw.strip()))
            host = (urllib.parse.urlparse(href).hostname or '').lower()
            if _is_lulustream_url(href):
                item = (href, 'LuluStream')
                if item not in found['lulu']: found['lulu'].append(item)
            elif kind == 'ok' and ('ok.ru' in host or 'odnoklassniki' in host):
                item = (href, 'OK.ru')
                if item not in found['ok']: found['ok'].append(item)
            elif kind == 'dm' and (host == 'dai.ly' or host.endswith('dailymotion.com')):
                item = (href, 'Dailymotion')
                if item not in found['dm']: found['dm'].append(item)
            elif kind == 'fm' and ('filemoon' in host or 'fm' == host.split('.')[0]):
                item = (href, 'FileMoon')
                if item not in found['fm']: found['fm'].append(item)
            elif kind == 'lulu' and (_is_lulustream_url(href) or re.search(r'lulustream|luluvdo|luluvdoo|luluvid|lulucdn', header, re.I)):
                item = (href, 'LuluStream')
                if item not in found['lulu']: found['lulu'].append(item)
        # Algunas fichas guardan el embed Lulu como URL en JavaScript y no en iframe.
        block_decoded = html.unescape(block).replace('\\/', '/').replace('\\u0026', '&')
        raw_pattern = r'https?://[^"\'\s<>]*(?:lulustream|luluvdo|luluvdoo|luluvid|lulucdn)[^"\'\s<>]*'
        for raw in re.findall(raw_pattern, block_decoded, re.I):
            u = urllib.parse.urljoin(page_url, raw.strip())
            if _is_lulustream_url(u):
                item = (u, 'LuluStream')
                if item not in found['lulu']: found['lulu'].append(item)
    return found


def _bvideo_player_urls(target, kind, referer):
    """Obtiene URLs del reproductor indicado; no devuelve páginas de anuncios."""
    urls = []
    host = (urllib.parse.urlparse(target).hostname or '').lower()
    if kind == 'dm' and (host == 'dai.ly' or host.endswith('dailymotion.com')):
        return [target]
    if kind == 'ok' and (host == 'ok.ru' or host.endswith('.ok.ru') or 'odnoklassniki' in host):
        return [target]
    if kind == 'fm' and ('filemoon' in host or host.startswith('fm.')):
        return [target]
    if kind == 'lulu' and _is_lulustream_url(target):
        return [target]
    # Basketball-Video puede redirigir sus botones a páginas intermedias como
    # nhlgamestoday.com o nbaontv.com; inspeccionarlas porque ahí está el embed.
    try:
        req = urllib.request.Request(target, headers={
            'User-Agent': UA, 'Referer': referer,
            'Accept': 'text/html,application/xhtml+xml,*/*',
            'Cache-Control': 'no-cache'})
        with urllib.request.urlopen(req, timeout=15) as response:
            page = response.read().decode('utf-8', 'replace')
            final_url = response.geturl()
    except Exception as e:
        xbmc.log('Nba Darkreplay: no se pudo abrir el enlace %s: %s' % (target, e), xbmc.LOGDEBUG)
        return []
    if kind == 'dm':
        # Conservar todos los vídeos Dailymotion del bloque seleccionado: algunos
        # partidos están legítimamente divididos en Parte 1 y Parte 2.
        urls.extend(_dailymotion_urls_from_page(page, final_url))
        unique_dm = []
        for item in urls:
            host_item = (urllib.parse.urlparse(item).hostname or '').lower()
            if (host_item == 'dai.ly' or host_item.endswith('dailymotion.com')) and item not in unique_dm:
                unique_dm.append(item)
        urls = unique_dm
        final_host = (urllib.parse.urlparse(final_url).hostname or '').lower()
        if not urls and (final_host == 'dai.ly' or final_host.endswith('dailymotion.com')):
            urls.append(final_url)
    elif kind == 'fm':
        # Encontrar enlaces/iframes FileMoon en la página intermedia, sin devolver
        # la propia página de anuncios como si fuera un vídeo.
        decoded = html.unescape(page).replace('\\/', '/')
        for raw in re.findall(r'<iframe\b[^>]*\b(?:src|data-src)= ["\']([^"\']+)', decoded, re.I):
            u = urllib.parse.urljoin(final_url, raw.strip())
            h = (urllib.parse.urlparse(u).hostname or '').lower()
            if 'filemoon' in h and u not in urls: urls.append(u)
        for raw in re.findall(r'<a\b[^>]*\bhref=["\']([^"\']+)', decoded, re.I):
            u = urllib.parse.urljoin(final_url, html.unescape(raw.strip()))
            h = (urllib.parse.urlparse(u).hostname or '').lower()
            if 'filemoon' in h and u not in urls: urls.append(u)
        for raw in re.findall(r'https?://[^"\'\s<>]*filemoon[^"\'\s<>]*', decoded, re.I):
            if raw not in urls: urls.append(raw)
        final_host = (urllib.parse.urlparse(final_url).hostname or '').lower()
        if not urls and 'filemoon' in final_host: urls.append(final_url)
    elif kind == 'lulu':
        # Extraer enlaces Lulu desde la página del servidor seleccionado, incluidos
        # iframes diferidos y URLs guardadas en JavaScript.
        decoded = html.unescape(page).replace('\\/', '/').replace('\\u0026', '&')
        attr_pattern = r'<(?:iframe|a|source|embed|video|div)\b[^>]*\b(?:src|href|data-src|data-url|data-embed|data-link|data-video)=["\']([^"\']+)'
        for raw in re.findall(attr_pattern, decoded, re.I):
            u = urllib.parse.urljoin(final_url, html.unescape(raw.strip()).replace('\\/', '/'))
            if _is_lulustream_url(u) and u not in urls:
                urls.append(u)
        raw_pattern = r'https?://[^"\'\s<>]*(?:lulustream|luluvdo|luluvdoo|luluvid|lulucdn)[^"\'\s<>]*'
        for raw in re.findall(raw_pattern, decoded, re.I):
            u = html.unescape(raw).replace('\\/', '/')
            if _is_lulustream_url(u) and u not in urls:
                urls.append(u)
        final_host = (urllib.parse.urlparse(final_url).hostname or '').lower()
        if not urls and _is_lulustream_url(final_url):
            urls.append(final_url)
    else:
        decoded = html.unescape(page).replace('\\/', '/')
        for raw in re.findall(r'(?:src|href|data-src|data-embed)=["\']([^"\']*(?:ok\.ru/(?:video|videoembed)/\d+|odnoklassniki\.ru/videoembed/\d+)[^"\']*)', decoded, re.I):
            u = urllib.parse.urljoin(final_url, raw)
            if u not in urls: urls.append(u)
        for raw in re.findall(r'https?://(?:www\.)?(?:ok\.ru/(?:video|videoembed)/\d+|odnoklassniki\.ru/videoembed/\d+)[^"\'\s<>]*', decoded, re.I):
            if raw not in urls: urls.append(raw)
        for raw in re.findall(r'<iframe\b[^>]*\b(?:src|data-src)=["\']([^"\']+)', page, re.I):
            u = urllib.parse.urljoin(final_url, html.unescape(raw.strip()))
            h = (urllib.parse.urlparse(u).hostname or '').lower()
            if ('ok.ru' in h or 'odnoklassniki' in h) and u not in urls: urls.append(u)
    # Fallback controlado: el enlace pertenece al bloque del servidor seleccionado.
    # _resolve_server inspeccionará sus iframes y solo aceptará un flujo de vídeo real.
    if not urls and host in ('nhlgamestoday.com', 'www.nhlgamestoday.com', 'nbaontv.com', 'www.nbaontv.com'):
        urls.append(target)
    return urls


def play_bvideo(game_url):
    """Reproduce solo un flujo resuelto de los servidores #1 OK.ru o #2 DM."""
    try:
        page = get_page(game_url)
        servers = _bvideo_server_targets(page, game_url)
        choices = []
        # Mantener orden solicitado: OK.ru primero y Dailymotion después.
        for kind, title in (('ok', 'Server #1 (OK.ru)'), ('dm', 'Server #2 (DM / Dailymotion)')):
            for target, label in servers[kind]:
                players = _bvideo_player_urls(target, kind, game_url)
                for player_url in players:
                    entry = (kind, title + (' - ' + label if label.lower() not in ('watch', 'watch ok', 'watch dm') else ''), player_url)
                    if entry not in choices: choices.append(entry)
        if not choices:
            xbmc.log('Nba Darkreplay: no se encontraron enlaces válidos OK.ru/DM en los bloques de servidor: %s' % game_url, xbmc.LOGWARNING)
            xbmcgui.Dialog().ok('Nba Darkreplay', 'No se encontraron enlaces válidos de OK.ru o Dailymotion en los servidores de este partido. No se abrirán páginas externas que no correspondan al vídeo.')
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return
        labels = [x[1] for x in choices]
        idx = xbmcgui.Dialog().select('Selecciona servidor NBA', labels, preselect=0)
        if idx < 0:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return
        kind, label, target = choices[idx]
        xbmc.log('Nba Darkreplay: abriendo %s: %s' % (label, target), xbmc.LOGINFO)
        resolved = _resolve_server(target, referer=game_url)
        # No entregar una página de Dailymotion/OK.ru a VideoPlayer como si fuese un archivo.
        if not resolved or not (resolved.startswith('http://') or resolved.startswith('https://')):
            xbmc.log('Nba Darkreplay: el servidor no devolvió un flujo reproducible (%s)' % target, xbmc.LOGWARNING)
            xbmcgui.Dialog().ok('Nba Darkreplay', 'El servidor seleccionado no ha proporcionado un flujo de vídeo compatible. Prueba el otro servidor si está disponible.')
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return
        media_url = resolved.split('|', 1)[0]
        if not (_is_media_url(media_url) or 'googlevideo.com/videoplayback' in media_url.lower() or 'manifest' in media_url.lower()):
            xbmc.log('Nba Darkreplay: se rechaza URL que no parece un flujo: %s' % media_url, xbmc.LOGWARNING)
            xbmcgui.Dialog().ok('Nba Darkreplay', 'El servidor solo devolvió una página web, no una URL de vídeo. Se ha cancelado para evitar el cierre de Kodi.')
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return
        li = xbmcgui.ListItem(label='NBA Replay - ' + label, path=resolved)
        li.setContentLookup(False)
        li.setProperty('IsPlayable', 'true')
        if '.m3u8' in media_url.lower():
            li.setMimeType('application/vnd.apple.mpegurl')
        elif '.mpd' in media_url.lower() or 'manifest' in media_url.lower():
            li.setMimeType('application/dash+xml')
        elif '.mp4' in media_url.lower():
            li.setMimeType('video/mp4')
        li.setInfo('video', {'title': 'NBA Replay', 'mediatype': 'video'})
        xbmc.log('Nba Darkreplay: URL de vídeo resuelta; entregando reproducción a Kodi', xbmc.LOGINFO)
        xbmcplugin.setResolvedUrl(HANDLE, True, li)
    except Exception as e:
        xbmc.log('Nba Darkreplay Basketball-Video error: %s' % e, xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Nba Darkreplay', 'No se pudo abrir el servidor seleccionado.', xbmcgui.NOTIFICATION_ERROR, 4000)
        try: xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        except Exception: pass

def _is_lulustream_url(candidate):
    """Reconoce enlaces del host LuluStream y sus dominios alternativos habituales."""
    try:
        host = (urllib.parse.urlparse(candidate).hostname or '').lower().rstrip('.')
        # Variantes usadas por LuluStream: lulustream.com, luluvdo.com,
        # luluvdoo.com, luluvid.com y dominios CDN de la misma familia.
        return any(token in host for token in ('lulustream', 'luluvdo', 'luluvid', 'lulucdn'))
    except Exception:
        return False


def get_iframes(source, page_url):
    found=[]
    # Normalizar URLs escapadas que algunas plantillas insertan en JavaScript.
    decoded = html.unescape(source).replace('\\/', '/').replace('\\u0026', '&')
    # Primero se leen los iframes en el orden publicado por BasketballReplays.
    iframe_pattern = r'<iframe\b[^>]*\b(?:src|data-src|data-url|data-embed)=["\']([^"\']+)'
    for src in re.findall(iframe_pattern, decoded, re.I):
        u=urllib.parse.urljoin(page_url, html.unescape(src.strip()))
        if u.startswith(('http://','https://')) and u not in found:
            found.append(u)
    # Algunos servidores se publican como enlaces en vez de iframes.
    for href, label_html in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', decoded, re.I|re.S):
        u=urllib.parse.urljoin(page_url, html.unescape(href.strip()))
        if re.search(r'bysesukior|vidara|streamix|dailymotion|streamtape|voe\.|mixdrop|vidguard|streamwish|filemoon|vidmoly|doodstream|lulustream|luluvdo|luluvdoo|luluvid|lulucdn',u,re.I) and u not in found:
            found.append(u)
    # Hay plantillas que guardan la URL del embed en una variable JS en lugar de un iframe.
    # Solo añadimos los enlaces cuyo hostname corresponde realmente a LuluStream.
    raw_lulu_urls = re.findall(r"""(?:(?:https?:)?//)[^"'<>\s]*lulu[^"'<>\s]*""", decoded, re.I)
    for raw in raw_lulu_urls:
        u = raw.strip().replace('\\/', '/')
        if u.startswith('//'):
            u = 'https:' + u
        u = urllib.parse.urljoin(page_url, u)
        if u.startswith(('http://','https://')) and _is_lulustream_url(u) and u not in found:
            found.append(u)
    # BYSE se conserva como primera opción; el resto se detecta en el orden de la página.
    found.sort(key=lambda u: 0 if 'bysesukior' in (urllib.parse.urlparse(u).hostname or '').lower() else 1)
    return found


def _is_media_url(url):
    path = urllib.parse.urlparse(url).path.lower()
    return bool(re.search(r'\.(m3u8|mp4|mpd|webm|mkv)(?:$|/)', path))


def _extract_media_candidates(source, page_url):
    """Busca fuentes de vídeo directas y reproductores anidados en la página del servidor."""
    candidates=[]
    # Fuentes HTML habituales y enlaces de vídeo incrustados en JavaScript.
    patterns = [
        r'<source\b[^>]*\bsrc=["\']([^"\']+)',
        r'<video\b[^>]*\bsrc=["\']([^"\']+)',
        r'["\'](?:file|src|source|hls|playlist|video_url|videoUrl)["\']\s*:\s*["\']([^"\']+)',
        r'["\'](https?:\\?/\\?/[^"\']+?\.(?:m3u8|mp4|mpd)(?:\?[^"\']*)?)["\']',
    ]
    for pattern in patterns:
        for raw in re.findall(pattern, source, re.I):
            raw = html.unescape(raw).replace('\\/', '/').replace('\\u0026','&')
            u = urllib.parse.urljoin(page_url, raw)
            if u.startswith(('http://','https://')) and u not in candidates:
                candidates.append(u)
    return candidates


def _resolve_server(url, depth=0, referer=None):
    """Resuelve el embed a una URL de vídeo, sin pasar una página HTML a Kodi."""
    if _is_media_url(url):
        return url
    if depth > 2:
        return None
    referer = referer or url
    # Usar ResolveURL si existe un resolver para el alojamiento.
    try:
        import resolveurl
        resolver_url = url
        # ResolveURL permite adjuntar el referer con el separador $$; algunos
        # enlaces LuluStream lo necesitan para autorizar la reproducción.
        if _is_lulustream_url(url) and referer and referer != url:
            resolver_url = '%s$$%s' % (url, referer)
        hosted = resolveurl.HostedMediaFile(url=resolver_url)
        # ResolveURL no expone HostedMediaFile.valid() en la versión instalada.
        # Su objeto se comprueba mediante truthiness antes de llamar a resolve().
        if hosted:
            resolved = hosted.resolve()
            if isinstance(resolved, str) and resolved.startswith(('http://','https://')) and _is_media_url(resolved.split('|',1)[0]):
                xbmc.log('Nba Darkreplay: URL de vídeo resuelta para %s' % urllib.parse.urlparse(url).netloc, xbmc.LOGINFO)
                return resolved
            if resolved:
                # Algunos resolvers devuelven una URL sin extensión reconocible; se acepta solo si parece un flujo.
                base = resolved.split('|',1)[0].lower()
                if any(x in base for x in ('.m3u8','.mp4','.mpd','googlevideo.com/videoplayback')):
                    return resolved
    except Exception as e:
        xbmc.log('Nba Darkreplay ResolveURL (%s): %s' % (urllib.parse.urlparse(url).netloc, e), xbmc.LOGDEBUG)
    # Si ResolveURL no puede resolverlo, inspeccionar el HTML del embed buscando un flujo directo.
    try:
        req=urllib.request.Request(url, headers={'User-Agent':UA, 'Referer':referer, 'Accept':'text/html,application/xhtml+xml,*/*'})
        with urllib.request.urlopen(req, timeout=12) as response:
            page=response.read().decode('utf-8','replace')
            final_url=response.geturl()
        for candidate in _extract_media_candidates(page, final_url):
            if _is_media_url(candidate):
                # Añadir cabeceras que algunos hosts requieren para aceptar el flujo en Kodi.
                headers = 'User-Agent=%s&Referer=%s' % (urllib.parse.quote(UA, safe=''), urllib.parse.quote(final_url, safe=''))
                return candidate + '|' + headers
        nested=[]
        for raw in re.findall(r'<iframe\b[^>]*\bsrc=["\']([^"\']+)', page, re.I):
            nested_url=urllib.parse.urljoin(final_url, html.unescape(raw.strip()))
            if nested_url.startswith(('http://','https://')) and nested_url not in nested:
                nested.append(nested_url)
        for nested_url in nested[:3]:
            resolved=_resolve_server(nested_url, depth+1, final_url)
            if resolved:
                return resolved
    except Exception as e:
        xbmc.log('Nba Darkreplay: no se pudo inspeccionar el embed %s: %s' % (urllib.parse.urlparse(url).netloc, e), xbmc.LOGDEBUG)
    return None



BVIDEO = 'https://basketball-video.com/'

def _match_tokens(text):
    text = clean(text).lower()
    text = re.sub(r'\b(?:nba|full game replay|full game replays|replay|watch|game)\b', ' ', text, flags=re.I)
    return [x for x in re.sub(r'[^a-z0-9]+', ' ', text).split() if len(x) > 2 and x not in ('november','october','september','december','january','february','march','april','june','july','august')]

def _bvideo_search_urls(game_title, game_url):
    """Busca el partido equivalente en Basketball-Video sin usar los embeds rotos de OK.ru."""
    slug = urllib.parse.urlparse(game_url).path.rsplit('/', 1)[-1]
    slug = re.sub(r'-nba-full-game-replay.*$', '', slug, flags=re.I).replace('-', ' ')
    title = clean(game_title)
    candidates = []
    # Probar la búsqueda del sitio y páginas de temporada/equipo conocidas.
    queries = [title, slug]
    for q in queries:
        u = BVIDEO.rstrip('/') + '/search/?q=' + urllib.parse.quote(q)
        if u not in candidates: candidates.append(u)
    # Sus páginas de temporada y equipos son navegables aunque el buscador cambie.
    candidates += [BVIDEO.rstrip('/') + '/2025-26', BVIDEO.rstrip('/') + '/2024-25', BVIDEO.rstrip('/') + '/2023-24']
    return candidates

def _find_bvideo_game(game_title, game_url):
    """Localiza la ficha equivalente en Basketball-Video con coincidencia de equipos/fecha.

    Primero prueba las URLs directas (rápido y sin recorrer temporadas enteras),
    luego búsqueda y finalmente unas pocas páginas de la temporada como respaldo.
    """
    from datetime import date
    parsed = urllib.parse.urlparse(game_url)
    slug = parsed.path.rsplit('/', 1)[-1].lower()
    title_text = clean(game_title or '')
    source_text = title_text + ' ' + slug.replace('-', ' ')

    # Extraer fecha en formatos habituales de BasketballReplays y Basketball-Video.
    months = {'january':1,'february':2,'march':3,'april':4,'may':5,'june':6,
              'july':7,'august':8,'september':9,'october':10,'november':11,'december':12}
    target_date = None
    patterns = [
        r'\b(\d{1,2})[- ]+(January|February|March|April|May|June|July|August|September|October|November|December)[- ,]+(20\d{2})\b',
        r'\b(January|February|March|April|May|June|July|August|September|October|November|December)[- ]+(\d{1,2}),?[- ]+(20\d{2})\b',
        r'\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b',
    ]
    for pat_i, pat in enumerate(patterns):
        m = re.search(pat, source_text, re.I)
        if not m: continue
        try:
            if pat_i == 0: target_date = (int(m.group(3)), months[m.group(2).lower()], int(m.group(1)))
            elif pat_i == 1: target_date = (int(m.group(3)), months[m.group(1).lower()], int(m.group(2)))
            else: target_date = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception: target_date = None
        if target_date: break

    # Slug base: los equipos antes de la coletilla de repetición.
    team_slug = re.split(r'-nba-full-game-replay.*$', slug, flags=re.I)[0]
    team_slug = re.sub(r'-(?:full-game-replay|nba-replay).*$', '', team_slug, flags=re.I)
    candidates = []
    if team_slug and target_date:
        year, month, day = target_date
        month_name = list(months.keys())[month-1]
        candidates.extend([
            BVIDEO.rstrip('/') + '/' + team_slug + '-nba-full-game-replay-%s-%d-%d' % (month_name, day, year),
            BVIDEO.rstrip('/') + '/' + team_slug + '-nba-full-game-replay-%d-%s-%d' % (day, month_name, year),
        ])
    elif team_slug:
        candidates.append(BVIDEO.rstrip('/') + '/' + team_slug)

    # Search endpoints, then current-season archive as a bounded fallback.
    for q in (title_text, team_slug.replace('-', ' '), source_text):
        if q.strip(): candidates.append(BVIDEO.rstrip('/') + '/search/?q=' + urllib.parse.quote(q.strip()))
    season = None
    if target_date:
        year, month, day = target_date
        season = '%d-%02d' % (year, (year + 1) % 100) if month >= 10 else '%d-%02d' % (year - 1, year % 100)
        candidates.append(BVIDEO.rstrip('/') + '/' + season)
    # Homepage often contains the latest matches and is useful when the site ignores search.
    candidates.append(BVIDEO)

    wanted = set(_match_tokens(team_slug.replace('-', ' ')))
    generic = {'nba','full','game','replay','watch','los','angeles','la','vs','the','and','of','at','city'}
    wanted = {w for w in wanted if w not in generic and not re.fullmatch(r'20\d{2}|\d{1,2}', w)}
    visited = set()
    for initial in candidates:
        page_url = initial
        # Direct URLs are checked once; search/home pages get one page; season gets at most 8.
        max_pages = 8 if season and initial.rstrip('/').endswith('/' + season) else 1
        for _ in range(max_pages):
            if not page_url or page_url in visited: break
            visited.add(page_url)
            try:
                page = get_page(page_url)
            except Exception as e:
                xbmc.log('Nba Darkreplay: no se pudo consultar Basketball-Video %s: %s' % (page_url, e), xbmc.LOGDEBUG)
                break
            anchors = re.findall(r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>', page, re.I|re.S)
            scored = []
            next_url = None
            for before, raw_href, after, label_html in anchors:
                label = clean(label_html)
                href = urllib.parse.urljoin(page_url, html.unescape(raw_href)).split('#')[0]
                host = (urllib.parse.urlparse(href).hostname or '').lower()
                if host not in ('basketball-video.com', 'www.basketball-video.com'): continue
                if href.rstrip('/') == BVIDEO.rstrip('/'): continue
                attrs = (before + ' ' + after).lower()
                if re.search(r'rel=["\']?next|pagination-next', attrs, re.I) or label.strip() in ('»','›','Next','Next »'):
                    if href != page_url: next_url = href
                combined = (label + ' ' + urllib.parse.urlparse(href).path).lower().replace('-', ' ')
                if not re.search(r'(replay|full.game|nba)', combined, re.I): continue
                words = set(_match_tokens(combined)) - generic
                overlap = len(wanted & words)
                if overlap < 2: continue
                # Reject same teams on a different date when both dates are identifiable.
                date_score = 0
                candidate_date = None
                for pat_i, pat in enumerate(patterns):
                    dm = re.search(pat, combined, re.I)
                    if not dm: continue
                    try:
                        if pat_i == 0: candidate_date = (int(dm.group(3)), months[dm.group(2).lower()], int(dm.group(1)))
                        elif pat_i == 1: candidate_date = (int(dm.group(3)), months[dm.group(1).lower()], int(dm.group(2)))
                        else: candidate_date = (int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
                    except Exception: candidate_date = None
                    if candidate_date: break
                if target_date and candidate_date:
                    if target_date != candidate_date: continue
                    date_score = 100
                scored.append((overlap + date_score, href, label))
            if scored:
                scored.sort(key=lambda x: (x[0], x[2].lower()), reverse=True)
                # If we know the date, only return a same-date result.
                if not target_date or scored[0][0] >= 100:
                    return scored[0][1]
            if not next_url or next_url == page_url: break
            page_url = next_url
    return None


def _bvideo_dm_is_single_video(page, servers):
    """Solo ofrecer DM si la ficha presenta un único vídeo completo, no Parte 1/2."""
    dm_targets = servers.get('dm', []) if isinstance(servers, dict) else []
    if len(dm_targets) != 1:
        return False
    label = dm_targets[0][1] if dm_targets else ''
    if re.search(r'part\s*[12]|parte\s*[12]', label or '', re.I):
        return False
    markers = list(re.finditer(r'Server\s*#?\s*([123])', page, re.I))
    for i, marker in enumerate(markers):
        if marker.group(1) != '2': continue
        end = markers[i+1].start() if i+1 < len(markers) else len(page)
        dm_block = clean(page[marker.start():end]).lower()
        # Part 1/Part 2 labels or separate numbered Watch links indicate a split replay.
        if re.search(r'\b(?:part|parte)\s*[12]\b', dm_block): return False
        if len(re.findall(r'\bwatch\b', dm_block)) > 1: return False
        break
    return True

def _bvideo_okru_embed(game_title, game_url):
    """Obtiene el enlace OK.ru de la ficha equivalente de Basketball-Video."""
    match_url = _find_bvideo_game(game_title, game_url)
    if not match_url:
        xbmc.log('Nba Darkreplay: no se encontró la ficha equivalente en Basketball-Video para OK.ru', xbmc.LOGINFO)
        return None
    try:
        page = get_page(match_url)
    except Exception as e:
        xbmc.log('Nba Darkreplay: no se pudo abrir la ficha de Basketball-Video: %s' % e, xbmc.LOGDEBUG)
        return None

    decoded = html.unescape(page).replace('\\\\/', '/').replace('\\/', '/')
    # Preferir URL normal /video/ID (como las fichas que publica Basketball-Video).
    found = []
    patterns = [
        r'<iframe\b[^>]*\bsrc=["\']([^"\']+)',
        r'<(?:a|source|embed|video)\b[^>]*\b(?:href|src|data-src|data-url|data-embed|data-link)=["\']([^"\']+)',
        r'((?:https?:)?//(?:www\.)?ok\.ru/(?:video|videoembed)/\d+)',
        r'(?:ok\.ru|www\.ok\.ru)/(?:video|videoembed)/(\d+)',
        r'["\'](?:url|file|link|embed|src)["\']\s*:\s*["\']((?:https?:)?//(?:www\.)?ok\.ru/(?:video|videoembed)/\d+)',
    ]
    for pattern in patterns:
        for raw in re.findall(pattern, decoded, re.I):
            raw = html.unescape(raw.strip())
            # Algunas fichas guardan solo ok.ru/video/ID dentro de JavaScript.
            if re.fullmatch(r'(?:www\.)?ok\.ru/(?:video|videoembed)/\d+', raw, re.I):
                raw = 'https://' + raw
            if raw.isdigit():
                raw = 'https://ok.ru/video/' + raw
            u = urllib.parse.urljoin(match_url, raw)
            host = (urllib.parse.urlparse(u).hostname or '').lower()
            if 'ok.ru' not in host:
                continue
            m = re.search(r'ok\.ru/(videoembed|video)/(\d+)', u, re.I)
            if not m:
                continue
            # Canonical form used by Basketball-Video, while keeping the ID for this match.
            canonical = 'https://ok.ru/video/' + m.group(2)
            if canonical not in found:
                found.append(canonical)
    if found:
        return found[0]
    xbmc.log('Nba Darkreplay: no se encontró OK.ru en la ficha de Basketball-Video: %s' % match_url, xbmc.LOGINFO)
    return None


def play_game(url, from_search=False):
    """Ofrece BYSE primero, FM segundo y LuluStream si está publicado para el partido."""
    try:
        source = get_page(url)
        title_match = re.search(r'<title[^>]*>(.*?)</title>', source, re.I | re.S)
        title = clean(title_match.group(1)) if title_match else clean(urllib.parse.urlparse(url).path.rsplit('/', 1)[-1].replace('-', ' '))
        all_servers = get_iframes(source, url)

        choices = []
        byse = next((u for u in all_servers
                     if 'bysesukior' in (urllib.parse.urlparse(u).hostname or '').lower()), None)
        if byse:
            choices.append(('byse', '1. Bysesukior', byse, url))

        # LuluStream puede estar publicado en BasketballReplays o en la ficha espejo
        # de Basketball-Video, que es la misma que se consulta para FileMoon.
        lulu = next((u for u in all_servers if _is_lulustream_url(u)), None)
        lulu_referer = url

        # Consultar Basketball-Video para obtener FM y LuluStream del mismo partido.
        # Se descartan enlaces rotulados como highlights/recap y se añade solo un FM,
        # evitando opciones duplicadas o el tercer FM que suele no ser el partido completo.
        try:
            match_url = _find_bvideo_game(title, url)
            if match_url:
                bvideo_page = get_page(match_url)
                server_targets = _bvideo_server_targets(bvideo_page, match_url)
                # Si Lulu no aparece en la ficha de BasketballReplays, buscarlo dentro
                # de su propio bloque Server #N en Basketball-Video.
                if not lulu:
                    for lulu_target, lulu_label in server_targets.get('lulu', []):
                        for lulu_player in _bvideo_player_urls(lulu_target, 'lulu', match_url):
                            if _is_lulustream_url(lulu_player):
                                lulu = lulu_player
                                lulu_referer = match_url
                                break
                        if lulu:
                            break
                # Fallback para plantillas que publiquen Lulu como iframe/enlace y no
                # incluyan el nombre del servidor en la cabecera.
                if not lulu:
                    lulu = next((u for u in get_iframes(bvideo_page, match_url) if _is_lulustream_url(u)), None)
                    if lulu:
                        lulu_referer = match_url
                selected_fm = None
                for target, part_label in server_targets.get('fm', []):
                    label_text = (part_label or '').strip().lower()
                    if re.search(r'highlights?|recap|top\s*plays|extended\s*highlights?', label_text):
                        continue
                    for player_url in _bvideo_player_urls(target, 'fm', match_url):
                        host = (urllib.parse.urlparse(player_url).hostname or '').lower()
                        if 'filemoon' not in host and host not in ('nhlgamestoday.com', 'www.nhlgamestoday.com', 'nbaontv.com', 'www.nbaontv.com'):
                            continue
                        if re.search(r'highlights?|recap|top[-_ ]plays|extended[-_ ]highlights?', player_url, re.I):
                            continue
                        selected_fm = (player_url, part_label)
                        break
                    if selected_fm:
                        break
                if selected_fm:
                    player_url, part_label = selected_fm
                    suffix = (' - ' + part_label.title()) if part_label and part_label.lower() not in ('watch fm', 'filemoon') else ''
                    choices.append(('fm', '2. Filemoon', player_url, match_url))
        except Exception as fm_error:
            xbmc.log('Nba Darkreplay: no se pudo localizar FM para %s: %s' % (title, fm_error), xbmc.LOGDEBUG)

        if lulu:
            choices.append(('lulu', '3. Lulustream', lulu, lulu_referer))
            xbmc.log('Nba Darkreplay: LuluStream detectado en el partido: %s' % lulu, xbmc.LOGINFO)
        else:
            xbmc.log('Nba Darkreplay: no se encontró LuluStream en las fichas consultadas para: %s' % title, xbmc.LOGDEBUG)

        if not choices:
            xbmcgui.Dialog().ok('Nba Darkreplay', 'No se encontraron servidores BYSE, FM ni LuluStream para este partido.')
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return

        labels = [entry[1] for entry in choices]
        idx = xbmcgui.Dialog().select('Selecciona servidor', labels, preselect=0)
        if idx < 0:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return

        kind, label, target, referer = choices[idx]
        xbmc.log('Nba Darkreplay: intentando %s: %s' % (label, target), xbmc.LOGINFO)
        resolved = _resolve_server(target, referer=referer)
        if not resolved:
            xbmcgui.Dialog().ok('Nba Darkreplay', 'No se ha podido resolver el vídeo del servidor seleccionado. Prueba otra fuente disponible; LuluStream requiere un resolver compatible de ResolveURL.')
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return

        media_url = resolved.split('|', 1)[0]
        if not (_is_media_url(media_url) or 'googlevideo.com/videoplayback' in media_url.lower() or 'manifest' in media_url.lower()):
            xbmc.log('Nba Darkreplay: URL no reproducible devuelta por %s: %s' % (label, media_url), xbmc.LOGWARNING)
            xbmcgui.Dialog().ok('Nba Darkreplay', 'El servidor no ha devuelto un flujo de vídeo válido.')
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            return

        li = xbmcgui.ListItem(label=title, path=resolved)
        li.setContentLookup(False)
        li.setProperty('IsPlayable', 'true')
        if '.m3u8' in media_url.lower():
            li.setMimeType('application/vnd.apple.mpegurl')
            li.setProperty('inputstream.adaptive.manifest_type', 'hls')
        elif '.mpd' in media_url.lower() or 'manifest' in media_url.lower():
            li.setMimeType('application/dash+xml')
            li.setProperty('inputstream.adaptive.manifest_type', 'mpd')
        elif '.mp4' in media_url.lower():
            li.setMimeType('video/mp4')
        li.setInfo('video', {'title': title, 'mediatype': 'video'})
        if from_search:
            _mark_return_to_root()
        xbmcplugin.setResolvedUrl(HANDLE, True, li)
    except Exception as e:
        xbmc.log('Nba Darkreplay play_game error: %s' % e, xbmc.LOGERROR)
        xbmcgui.Dialog().ok('Nba Darkreplay', 'Error al preparar la reproducción: %s' % e)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())



def nba_router(route_params=None):
    """Despacha la sección NBA desde el router principal de Dark Sports."""
    route_params = route_params or {}
    # La lógica del módulo original esperaba valores como listas de parse_qs.
    params = {key: [value] for key, value in route_params.items()}
    action = params.get('action', ['root'])[0]
    url = params.get('url', [NBA_BASE])[0]
    if action == 'none':
        # La fila informativa no ejecuta ninguna acción ni abre avisos.
        xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
    elif action == 'root':
        _clear_return_marker()
        root_menu()
    elif action == 'listing': listing(url)
    elif action == 'refresh': listing(NBA_BASE)
    elif action == 'search':
        return_state = _return_marker_state()
        if return_state == 'return':
            _redirect_root_and_finish()
        elif return_state == 'recent':
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
        else:
            search_menu(back_url=params.get('back', [make_url('root')])[0])
    elif action == 'searchpage':
        return_state = _return_marker_state()
        if return_state == 'return':
            _redirect_root_and_finish()
        elif return_state == 'recent':
            xbmcplugin.endOfDirectory(HANDLE, succeeded=True, cacheToDisc=False)
        else:
            search_menu(params.get('query', [None])[0], url, params.get('back', [make_url('root')])[0])
    elif action == 'game':
        play_game(url, from_search=params.get('from_search', ['0'])[0] == '1')
    else:
        root_menu()


def show_nba():
    """Punto de entrada de NBA; usa el mismo HANDLE y el mismo addon.py."""
    try:
        nba_router(PARAMS)
    except Exception as exc:
        log('Error en NBA Dark Replay: {}'.format(exc), xbmc.LOGERROR)
        xbmcgui.Dialog().ok(ADDON_NAME, 'Error al abrir NBA Repeticiones.\n{}'.format(exc))
        try:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Router principal
# ---------------------------------------------------------------------------

def router():
    mode = PARAMS.get('mode')

    if mode is None:
        main_menu()
    elif mode == 'canales':
        show_canales()
    elif mode == 'categoria':
        show_categoria(PARAMS.get('cat', ''))
    elif mode == 'agenda':
        show_agenda()
    elif mode == 'nba':
        show_nba()
    elif mode == 'event_links':
        show_event_links(PARAMS.get('links', '[]'), PARAMS.get('title', ''))
    elif mode == 'play':
        acestream_id = PARAMS.get('acestream_id', '')
        title        = unquote_plus(PARAMS.get('title', ''))
        if acestream_id:
            play_acestream(acestream_id, title)
        else:
            xbmcgui.Dialog().notification(ADDON_NAME, 'ID de Acestream no válido', ICON, 4000)
    else:
        main_menu()


if __name__ == '__main__':
    router()
