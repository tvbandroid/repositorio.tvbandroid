# -*- coding: utf-8 -*-
"""Interfaz cinematográfica de Darky para Kodi 21.3."""
import os
import random
import time
import unicodedata
import base64
import json
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import tmdb, library, sources, series as series_store, movie_progress, window_xml

ADDON = xbmcaddon.Addon()
ADDON_PATH = ADDON.getAddonInfo('path')
IMAGE_DIR = os.path.join(ADDON_PATH, 'resources', 'images')
FANART = os.path.join(IMAGE_DIR, 'fanart.jpg')
LOGO = os.path.join(IMAGE_DIR, 'logo.png')
SHELF_IDS = (310, 320)
SHELF_LABEL_IDS = (60, 61)
GENRE_PANEL_ID = 400
NAV_IDS = (110, 111, 112, 113, 114, 118, 115, 116, 117)

# Metadatos de episodios consultados a TMDb para el aviso Up Next.
_UPNEXT_EPISODE_CACHE = {}
_UPNEXT_MISSING_LOGGED = False


def _ask_next_episode(show_title, season, episode):
    """Pregunta con el diálogo nativo y fiable de Kodi.

    Kodi coloca este diálogo en el centro de la pantalla. Se usa a propósito
    porque los diálogos XML personalizados de esta instalación no se estaban
    mostrando correctamente y la prioridad es que el usuario pueda elegir.
    """
    show_title = show_title or 'La serie'
    message = '%s\nTemporada %02d · Episodio %02d' % (
        show_title, int(season), int(episode)
    )
    try:
        return bool(xbmcgui.Dialog().yesno(
            '¿Ver el siguiente capítulo?',
            message,
            nolabel='No',
            yeslabel='Sí, continuar'
        ))
    except Exception as exc:
        xbmc.log('[Darky] Error mostrando la pregunta de siguiente capítulo: %s' % exc, xbmc.LOGERROR)
        return False


def _get(obj, *keys, **kwargs):
    for key in keys:
        value = obj.get(key)
        if value:
            return value
    return kwargs.get('default', '')


def _load_followup_items():
    # Mezcla las series seguidas y las películas abandonadas antes de créditos.
    items = series_store.load() + movie_progress.load()
    items.sort(key=lambda item: float(item.get('updated_at') or item.get('added_at') or 0), reverse=True)
    return items


def _title(obj):
    return _get(obj, 'title', 'name', default='Sin título')


def _kind(obj, fallback='movie'):
    kind = obj.get('media_type') or obj.get('type') or fallback
    if kind in ('collection', 'person'):
        return 'collection'
    return 'tv' if kind in ('tv', 'series', 'tvshow') else 'movie'


def _year(obj):
    date = _get(obj, 'release_date', 'first_air_date')
    return str(date)[:4] if date else ''


def _meta(obj, kind=None):
    kind = kind or _kind(obj)
    if kind == 'collection':
        return 'Colección personal'
    pieces = ['Serie' if kind == 'tv' else 'Película']
    if _year(obj):
        pieces.append(_year(obj))
    try:
        rating = float(obj.get('vote_average') or 0)
        if rating > 0:
            pieces.append('★ %.1f' % rating)
    except (TypeError, ValueError):
        pass
    return '  •  '.join(pieces)


def _gold(value):
    return '[COLOR FFFFD700]%s[/COLOR]' % (value or '')


def _meta_highlighted(obj, kind=None):
    kind = kind or _kind(obj)
    if kind == 'collection':
        return _gold('COLECCIÓN PERSONAL')
    pieces = ['Serie' if kind == 'tv' else 'Película']
    year = _year(obj)
    if year:
        pieces.append(_gold(year))
    try:
        rating = float(obj.get('vote_average') or 0)
        if rating > 0:
            pieces.append(_gold('★ %.1f' % rating))
    except (TypeError, ValueError):
        pass
    # La duración se añade solo a películas. Los listados TMDb no suelen
    # incluir runtime; se consulta la ficha con caché y timeout breve.
    if kind == 'movie':
        try:
            runtime = int(obj.get('runtime') or 0)
        except (TypeError, ValueError):
            runtime = 0
        if runtime <= 0:
            runtime = tmdb.movie_runtime(obj.get('id'), obj)
        if runtime > 0:
            pieces.append(_gold('%d min' % runtime))
    return '  •  '.join(pieces)


def _list_item(obj, fallback_kind='movie'):
    kind = _kind(obj, fallback_kind)
    name = _title(obj)
    year = _year(obj)
    li = xbmcgui.ListItem(label=name)
    poster_path = obj.get('poster_path') or obj.get('profile_path') or ''
    backdrop_path = obj.get('backdrop_path') or ''
    poster = tmdb.image(poster_path, 'w500')
    backdrop = tmdb.image(backdrop_path, 'w1280')
    li.setArt({'poster': poster, 'thumb': poster, 'icon': poster, 'fanart': backdrop})
    li.setProperty('darky.id', str(obj.get('id', '')))
    li.setProperty('darky.type', kind)
    li.setProperty('darky.title', name)
    li.setProperty('darky.poster', poster)
    li.setProperty('darky.poster_path', poster_path)
    li.setProperty('darky.backdrop_path', backdrop_path)
    li.setProperty('darky.backdrop', backdrop)
    li.setProperty('darky.overview', obj.get('overview') or obj.get('biography') or '')
    li.setProperty('darky.year', year)
    li.setProperty('darky.rating', str(obj.get('vote_average') or ''))
    li.setProperty('darky.release_date', obj.get('release_date') or obj.get('first_air_date') or '')
    li.setProperty('darky.vote_average', str(obj.get('vote_average') or 0))
    for key in ('collection_type', 'person_id', 'person_name', 'person_profile_path',
                'person_role', 'person_media_type'):
        li.setProperty('darky.collection.' + key, str(obj.get(key) or ''))
    return li


def _merge_pages(loader, max_pages=3):
    """Carga varias páginas TMDb y elimina duplicados conservando el orden."""
    first = loader(1)
    results = list(first.get('results') or [])
    total_pages = int(first.get('total_pages') or 1)
    count = max(1, min(int(max_pages), total_pages))
    extra_pages = list(range(2, count + 1))
    if extra_pages:
        page_data = {}
        with ThreadPoolExecutor(max_workers=min(2, len(extra_pages))) as pool:
            futures = {pool.submit(loader, page): page for page in extra_pages}
            for future in as_completed(futures):
                page = futures[future]
                try:
                    page_data[page] = future.result()
                except Exception as exc:
                    xbmc.log('[Darky] No se pudo cargar la página %s de un catálogo: %s' % (page, exc), xbmc.LOGWARNING)
        for page in extra_pages:
            data = page_data.get(page) or {}
            results.extend(data.get('results') or [])
    unique = []
    seen = set()
    for item in results:
        key = (item.get('media_type') or item.get('type') or '', str(item.get('id') or ''))
        if not key[1] or key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _parallel_jobs(jobs, max_workers=4):
    """Ejecuta cargas independientes en paralelo y conserva resultados parciales."""
    if not jobs:
        return {}
    results = {}
    workers = max(1, min(int(max_workers), len(jobs)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(loader): key for key, loader in jobs.items()}
        for future in as_completed(futures):
            key = futures[future]
            try:
                results[key] = future.result()
            except Exception as exc:
                results[key] = None
                xbmc.log('[Darky] Carga paralela %s fallida: %s' % (key, exc), xbmc.LOGWARNING)
    return results


def _combine_catalogs(*catalogs):
    """Combina resultados de varias listas en una única fila, quitando duplicados."""
    combined = []
    seen = set()
    for items, fallback_kind in catalogs:
        for original in (items or []):
            item = dict(original)
            kind = item.get('media_type') or item.get('type') or fallback_kind
            if kind not in ('movie', 'tv'):
                kind = fallback_kind
            item['media_type'] = kind
            ident = str(item.get('id') or '')
            key = (kind, ident)
            if not ident or key in seen:
                continue
            seen.add(key)
            combined.append(item)
    return combined


def _has_active_dialog():
    """Detecta si Kodi tiene abierto algún diálogo de progreso o ventana de Elementum."""
    try:
        win_id = xbmcgui.getCurrentWindowDialogId()
        if win_id and win_id != 9999:
            return True
    except Exception:
        pass
    for cond in ('Window.IsActive(busydialog)', 'Window.IsActive(busydialognocancel)', 'Window.IsActive(progressdialog)'):
        try:
            if xbmc.getCondVisibility(cond):
                return True
        except Exception:
            pass
    return False


def _result_date(item):
    """Fecha de estreno/emisión del contenido, en formato TMDb YYYY-MM-DD."""
    if not isinstance(item, dict):
        return ''
    value = item.get('release_date') or item.get('first_air_date')
    return str(value or '').strip()[:10]


def _sort_results_newest(results):
    """Ordena obras por fecha descendente y deja al final las que no tienen fecha."""
    return sorted(
        list(results or []),
        key=lambda item: (bool(_result_date(item)), _result_date(item)),
        reverse=True
    )


def _person_latest_known_date(person):
    """Fecha más reciente de las obras destacadas de una persona en TMDb."""
    dates = [_result_date(work) for work in (person or {}).get('known_for') or []]
    dates = [value for value in dates if value]
    return max(dates) if dates else ''


class DarkyHome(xbmcgui.WindowXML):
    def __init__(self, xml_file, script_path, default_skin='Default', default_res='1080i'):
        script_path, default_skin, default_res = window_xml.resolve_window_xml(
            xml_file, script_path, default_skin, default_res
        )
        # Guardar la resolución XML realmente seleccionada. La posición de
        # las estanterías usa coordenadas distintas en 720p y 1080i.
        self.skin_res = default_res
        # Ventana normal (no modal): Kodi puede abrir VideoFullScreen por delante
        # sin destruir ni cerrar la interfaz de DARKY que queda debajo.
        xbmcgui.WindowXML.__init__(self, xml_file, script_path, default_skin, default_res)
        self.items = []
        self.mode = 'home'
        self.heading = ''
        self.last_home = []
        self.home_movies = []
        self.home_series = []
        self.home_all = []
        self.shelf_data = {control_id: [] for control_id in SHELF_IDS}
        self.shelf_kinds = {control_id: 'movie' for control_id in SHELF_IDS}
        self.active_shelf = None
        self.genres = []
        self.genres_loaded = False
        # all = Novedades (películas + series); movie/tv = catálogo filtrado.
        self.genre_scope = 'all'
        self.pending_play = None
        self._darky_closed = False
        self.initial_state = None
        # Una pulsación derecha/larga puede llegar como 101 y después 117;
        # bloquea el segundo evento para que el mismo gesto no abra el menú dos veces.
        self._last_context_action_at = 0.0
        self._render_focus_id = None
        # Catálogos y géneros ya consultados: el segundo paso por ellos es inmediato.
        self._catalog_cache = {}
        self._genre_cache = {}
        self._active_genre_filter = None
        # Estado propio del buscador: categorías, personas, roles y filmografías.
        self.search_state = None
        self.search_stack = []

    def onInit(self):
        # La imagen 1 queda fija como fondo de seguridad de Darky. La imagen 5
        # solo muestra el fanart seleccionado; si tarda en cargar, nunca deja
        # ver la ventana de Kodi que queda por debajo.
        self.getControl(1).setImage(FANART)
        try:
            self.getControl(5).setVisible(False)
        except Exception:
            pass
        self.getControl(4).setImage(LOGO)
        if self.initial_state:
            state = self.initial_state
            self.initial_state = None
            self._load_genres()
            self.restore_state(state)
            return
        self._switch_to_home(load=True)
        self._load_genres()

    def capture_state(self, detail=None):
        """Captura vista, foco y cartel seleccionado antes de iniciar la reproducción."""
        shelf_id = self.active_shelf
        try:
            focus_id = self.getFocusId()
            if focus_id in SHELF_IDS:
                shelf_id = focus_id
                self.active_shelf = focus_id
        except Exception:
            pass

        shelf_pos = 0
        if shelf_id in SHELF_IDS:
            try:
                shelf_pos = int(self.getControl(shelf_id).getSelectedPosition())
            except Exception:
                shelf_pos = 0

        state = {
            'mode': self.mode,
            'heading': self.heading,
            'items': list(self.items),
            'last_home': list(self.last_home),
            'home_movies': list(self.home_movies),
            'home_series': list(self.home_series),
            'home_all': list(getattr(self, 'home_all', [])),
            'active_shelf': shelf_id,
            'shelf_pos': shelf_pos,
            'search_state': self.search_state,
            'search_stack': list(self.search_stack),
        }
        if detail:
            state['detail'] = dict(detail)
        return state

    def restore_state(self, state):
        if not state:
            self._switch_to_home(load=True)
            return

        if state.get('home_all'):
            self.last_home = state.get('last_home', [])
            self.home_movies = state.get('home_movies', [])
            self.home_series = state.get('home_series', [])
            self.home_all = state.get('home_all', [])

        self.search_state = state.get('search_state')
        self.search_stack = list(state.get('search_stack') or [])
        if self.search_state:
            self._render_search_state(self.search_state)
        elif state.get('mode') == 'browse' and state.get('heading') == 'Seguimiento':
            # No restaurar la lista antigua capturada antes de reproducir:
            # reconstruirla desde movie_progress.json y my_series.json.
            self._show_browse('Seguimiento', _load_followup_items(), 'movie')
        elif state.get('mode') == 'browse' and state.get('items'):
            self._show_browse(state.get('heading', ''), state['items'])
        elif self.home_all:
            self._switch_to_home(load=False)
        else:
            self._switch_to_home(load=True)

        shelf_id = state.get('active_shelf')
        if shelf_id in SHELF_IDS and self.shelf_data.get(shelf_id):
            try:
                panel = self.getControl(shelf_id)
                self.setFocus(panel)
                self.active_shelf = shelf_id
                pos = int(state.get('shelf_pos', 0))
                if 0 <= pos < len(self.shelf_data[shelf_id]):
                    panel.selectItem(pos)
                    self._update_hero_from_shelf(shelf_id, pos)
            except Exception as exc:
                xbmc.log('[Darky] Error restaurando foco de estantería: %s' % exc, xbmc.LOGDEBUG)

        detail_info = state.get('detail')
        if detail_info:
            detail = DarkyDetail('darky-detail.xml', ADDON_PATH, 'Default', '1080i')
            detail.set_context(
                detail_info['kind'],
                detail_info['ident'],
                detail_info.get('seed'),
                parent_window=self,
                restore_season=detail_info.get('season') if detail_info.get('panel_mode') == 'episodes' else None,
                restore_episode=detail_info.get('episode') if detail_info.get('panel_mode') == 'episodes' else None,
                cached_data=detail_info.get('cached_data'),
            )
            detail.doModal()
            del detail

    

    def onAction(self, action):
        action_id = action.getId()
        focused = self.active_shelf
        current_focus = None
        try:
            current_focus = self.getFocusId()
            if current_focus in SHELF_IDS:
                focused = current_focus
                self.active_shelf = current_focus
        except Exception:
            pass

        
        if (action_id == 107 and focused not in SHELF_IDS
                and self.heading in ('Mi lista', 'Seguimiento')
                and self.shelf_data.get(SHELF_IDS[0])):
            focused = SHELF_IDS[0]
            self.active_shelf = focused

        if current_focus == GENRE_PANEL_ID and self.search_state and action_id in (117, 101, 108):
            now = time.monotonic()
            if now - self._last_context_action_at < 1.25:
                return True
            self._show_mylist_context(GENRE_PANEL_ID)
            self._last_context_action_at = time.monotonic()
            return True

        if focused in SHELF_IDS:
            if action_id in (1, 2):    # ACTION_MOVE_LEFT / ACTION_MOVE_RIGHT
                self._update_hero_from_shelf(focused)            
            elif action_id in (8, 107): # ACTION_HIGHLIGHT_ITEM / ACTION_MOUSE_MOVE
                self._update_hero_from_shelf(focused)
            elif action_id == 4 and focused == SHELF_IDS[0] and self.heading in ('Películas', 'Series'):
                try:
                    self.setFocus(self.getControl(GENRE_PANEL_ID))
                    return True
                except Exception:
                    pass
            elif action_id in (117, 101, 108):  # menú contextual / botón derecho / pulsación larga
                now = time.monotonic()
                # Kodi puede enviar el botón derecho y, a continuación, el evento
                # de menú contextual para el mismo gesto. Al volver del diálogo,
                # algunos mandos/ratones también repiten el evento mientras se
                # mantiene pulsado. Solo aceptamos una apertura por gesto.
                if now - self._last_context_action_at < 1.25:
                    return True
                # IMPORTANTE: iniciar el tiempo de bloqueo DESPUES de volver del
                # menu modal. Si se guarda antes, el usuario puede tardar mas de
                # 1.25 s en elegir «Añadir a Mi lista» y Kodi entrega al cerrar el
                # menu el evento repetido del mismo boton mantenido: se abriria
                # inmediatamente «Quitar de Mi lista» sin una nueva pulsacion.
                self._show_mylist_context(focused)
                self._last_context_action_at = time.monotonic()
                return True

        # Los gestos laterales de pantalla táctil/touchpad desplazan el foco por categorías.
        if action_id in (511, 512):
            try:
                current = self.getFocusId()
                if current in NAV_IDS:
                    idx = NAV_IDS.index(current)
                    step = -1 if action_id == 511 else 1
                    self.setFocus(self.getControl(NAV_IDS[(idx + step) % len(NAV_IDS)]))
                    return True
            except Exception:
                pass

        if action_id in (9, 10, 92):
            if self.search_state is not None:
                if self.search_stack:
                    previous = self.search_stack.pop()
                    self._render_search_state(previous)
                else:
                    self._switch_to_home(load=False)
                return True
            if self.mode != 'home':
                self._switch_to_home(load=False)
            else:
                self._darky_closed = True
                self.close()
            return True
        return False

    def onFocus(self, control_id):
        # El foco solo resalta. No debe abrir Buscar, Ajustes, catálogos ni géneros.
        if control_id in NAV_IDS:
            self.active_shelf = None
            return

        if control_id in SHELF_IDS:
            self.active_shelf = control_id
            self._update_hero_from_shelf(control_id)
        elif control_id == GENRE_PANEL_ID:
            self.active_shelf = None
        else:
            self.active_shelf = None

    def onClick(self, control_id):
        # Solo el clic del ratón o la acción OK/Enter entra en la sección.
        if control_id == 110:
            self._search()
        elif control_id == 111:
            self._switch_to_home(load=True)
        elif control_id == 112:
            self._open_catalog('recommended')
        elif control_id == 113:
            self._open_catalog('series')
        elif control_id == 114:
            self._open_catalog('movies')
        elif control_id == 118:
            self._open_catalog('classics')
        elif control_id == 115:
            self._open_catalog('mylist')
        elif control_id == 116:
            self._open_catalog('myseries')
        elif control_id == 117:
            ADDON.openSettings()
            self._switch_to_home(load=True)
        elif control_id in SHELF_IDS:
            self._open_shelf_selected(control_id)
        elif control_id == GENRE_PANEL_ID:
            if self.search_state is not None:
                self._handle_search_panel_click()
            else:
                self._open_selected_genre()

    def _show_mylist_context(self, control_id):
        """Abre el menú contextual adecuado para la lista activa."""
        try:
            selected = self.getControl(control_id).getSelectedItem()
            if not selected:
                return
            kind = selected.getProperty('darky.type') or 'movie'
            ident = selected.getProperty('darky.id')
            if not ident:
                return

            # En Seguimiento la pulsación larga quita la película o serie del seguimiento,
            # no tocar Mi lista.
            if self.heading == 'Seguimiento':
                choice = xbmcgui.Dialog().contextmenu([
                    'Quitar serie de Seguimiento' if kind == 'tv' else 'Quitar película de Seguimiento'
                ])
                if choice != 0:
                    return
                removed = (series_store.remove(ident) if kind == 'tv'
                           else movie_progress.clear_progress(ident))
                if removed:
                    title = selected.getProperty('darky.title') or 'contenido'
                    xbmcgui.Dialog().notification(
                        'Darky', 'Eliminado de Seguimiento: %s' % title,
                        xbmcgui.NOTIFICATION_INFO, 2500
                    )
                    self._show_browse('Seguimiento', _load_followup_items(), 'movie')
                return

            in_list = library.contains(kind, ident)
            action = 'Quitar de Mi lista' if in_list else 'Añadir a Mi lista'
            choice = xbmcgui.Dialog().contextmenu([action])
            if choice != 0:
                return
            if in_list:
                library.remove(kind, ident)
                xbmcgui.Dialog().notification('Darky', 'Eliminado de Mi lista: %s' % selected.getProperty('darky.title'), xbmcgui.NOTIFICATION_INFO, 2500)
                if self.heading == 'Mi lista':
                    remaining = [x for x in (self.shelf_data.get(control_id) or [])
                                 if not (str(x.get('id')) == str(ident) and _kind(x) == kind)]
                    self._show_browse('Mi lista', remaining)
                elif self.search_state is not None:
                    # Al quitar una persona/carpeta desde Buscar, conservar los
                    # resultados y el nivel actual; solo cambia su estado en Mi lista.
                    self._render_search_state(self.search_state)
                else:
                    self._refresh_shelf_after_context(control_id, kind, ident)
            else:
                entry = {'media_type': kind, 'id': ident,
                         'title': selected.getProperty('darky.title'),
                         'poster_path': selected.getProperty('darky.poster_path'),
                         'backdrop_path': selected.getProperty('darky.backdrop_path'),
                         'overview': selected.getProperty('darky.overview'),
                         'release_date': selected.getProperty('darky.release_date'),
                         'vote_average': selected.getProperty('darky.vote_average')}
                if kind == 'collection':
                    for key in ('collection_type', 'person_id', 'person_name', 'person_profile_path',
                                'person_role', 'person_media_type'):
                        entry[key] = selected.getProperty('darky.collection.' + key)
                library.toggle(entry)
                xbmcgui.Dialog().notification('Darky', 'Añadido a Mi lista.', xbmcgui.NOTIFICATION_INFO, 2500)
        except Exception as exc:
            xbmc.log('[Darky] Error en el menú contextual de Mi lista: %s' % exc, xbmc.LOGERROR)

    def _refresh_shelf_after_context(self, control_id, kind, ident):
        items = [x for x in (self.shelf_data.get(control_id) or [])
                 if not (str(x.get('id')) == str(ident) and _kind(x, self.shelf_kinds.get(control_id, 'movie')) == kind)]
        self.shelf_data[control_id] = items
        panel = self.getControl(control_id)
        panel.reset()
        panel.addItems([_list_item(x, self.shelf_kinds.get(control_id, 'movie')) for x in items])
        self._set_visible([control_id], bool(items))
        self._set_visible([SHELF_LABEL_IDS[SHELF_IDS.index(control_id)]], False)
        if items:
            self._update_hero_from_shelf(control_id, 0)
        else:
            self._set_hero(None)

    def _set_visible(self, ids, visible):
        for control_id in ids:
            try:
                self.getControl(control_id).setVisible(visible)
            except Exception:
                pass

    def _set_synopsis(self, text):
        text = (text or '').strip()
        value = text or ''
        try:
            self.getControl(22).setLabel(value)
            self.getControl(24).setLabel(value)
        except Exception as exc:
            xbmc.log('[Darky] No se pudo pintar la sinopsis: %s' % exc, xbmc.LOGERROR)

    def _set_hero(self, obj):
        backdrop_control = self.getControl(5)
        if not obj:
            # El fondo base #1 es el fanart local de Darky; la capa #5 se oculta.
            backdrop_control.setVisible(False)
            self.getControl(20).setLabel('Tu cine empieza aquí')
            self.getControl(21).setLabel('PELÍCULAS  •  SERIES  •  DOCUMENTALES')
            self._set_synopsis('')
            return
        # No consultar TMDb al mover el foco: las respuestas del catálogo ya
        # contienen el arte disponible y la ficha completa se solicita al abrirla.
        backdrop_path = obj.get('backdrop_path') or ''
        backdrop = tmdb.image(backdrop_path, 'w1280') if backdrop_path else ''
        if backdrop:
            try:
                # No ocultar la capa activa mientras cambia de carátula: se
                # mantiene el fanart anterior hasta que Kodi sustituya la textura.
                # setImage usa la caché normal de Kodi para evitar recargas y parpadeos.
                backdrop_control.setImage(backdrop)
                backdrop_control.setVisible(True)
                xbmc.log('[Darky] Fanart TMDb cargado para %s: %s' % (_title(obj), backdrop), xbmc.LOGDEBUG)
            except Exception as exc:
                xbmc.log('[Darky] No se pudo pintar el fanart de %s: %s' % (_title(obj), exc), xbmc.LOGWARNING)
        else:
            xbmc.log('[Darky] El elemento %s no tiene backdrop_path de TMDb.' % _title(obj), xbmc.LOGDEBUG)
        self.getControl(20).setLabel(_gold(_title(obj)))
        self.getControl(21).setLabel(_meta_highlighted(obj))
        # Usar la sinopsis que ya viene en el catálogo/datos locales. Las
        # traducciones ampliadas se consultan al abrir la ficha, no al navegar.
        plot = tmdb.overview(obj)
        # En Seguimiento, mostrar el estado de una película solo cuando su
        # carátula esté seleccionada/enfocada. El resto del catálogo conserva
        # su sinopsis normal.
        if self.heading == 'Seguimiento':
            if _kind(obj) == 'movie':
                progress = movie_progress.progress_info(obj.get('id'))
                saved_position = progress.get('position', 0)
                saved_duration = progress.get('duration', 0)
                if saved_position > 0:
                    current_label = series_store.time_label(saved_position)
                    duration_label = series_store.time_label(saved_duration) if saved_duration > 0 else '--:--'
                    status = ('[COLOR FFFFD700]PELÍCULA SIN TERMINAR[/COLOR]\n'
                              '[COLOR FFFFD700]Te quedaste en %s de %s.[/COLOR]') % (current_label, duration_label)
                    plot = status + ('\n\n' + plot if plot else '')
            elif _kind(obj) == 'tv':
                watched = series_store.latest_watched_episode(obj.get('id'))
                if watched:
                    status = '[COLOR FFFFD700]Has visto Temporada %s Capítulo %s[/COLOR]' % (
                        watched['season'], watched['episode']
                    )
                    plot = status + ('\n\n' + plot if plot else '')
        self._set_synopsis(plot)

    def _update_hero_from_shelf(self, control_id, position=None):
        try:
            selected = self.getControl(control_id).getSelectedPosition() if position is None else int(position)
            items = self.shelf_data.get(control_id) or []
            if 0 <= selected < len(items):
                self._set_hero(items[selected])
        except Exception as exc:
            xbmc.log('[Darky] Error al actualizar destacado: %s' % exc, xbmc.LOGDEBUG)

    def _preview_shelf_step(self, control_id, step):
        try:
            items = self.shelf_data.get(control_id) or []
            if not items:
                return
            current = self.getControl(control_id).getSelectedPosition()
            target = max(0, min(len(items) - 1, current + int(step)))
            if target != current:
                self._update_hero_from_shelf(control_id, target)
        except Exception as exc:
            xbmc.log('[Darky] Error al previsualizar movimiento de cartel: %s' % exc, xbmc.LOGDEBUG)

    def _render_shelves(self, heading, shelf_defs, mode='browse', hero=None, focus_id=None, preserve_genres=False):
        if heading != self.heading:
            self._active_genre_filter = None
        self.mode = mode
        self.heading = heading
        self._set_visible([20, 21], True)
        # Novedades y Recomendadas muestran la sinopsis en la zona superior,
        # igual que el destacado de Novedades. El resto usa el panel inferior.
        hero_synopsis = mode == 'home' or heading == 'Recomendadas'
        self._set_visible([22], hero_synopsis)
        self._set_visible([24], not hero_synopsis)
        show_genres = heading in ('Películas', 'Series', 'Clásicas')
        show_search_panel = self.search_state is not None
        show_bottom_panel = show_genres or show_search_panel
        self._set_visible(list(SHELF_IDS), True)
        self._set_visible([GENRE_PANEL_ID], show_bottom_panel)
        # Coordenadas por resolución: las posiciones 326/638 y 422/734 son
        # propias de 1080i. En 720p deben respetarse las filas 217/425 del XML;
        # de lo contrario la segunda fila queda fuera de pantalla y la primera
        # invade la sinopsis inferior.
        if getattr(self, 'skin_res', '1080i') == '720p':
            # En 720p, reservar espacio para siete líneas de sinopsis
            # con la fuente original, solo en Novedades y Recomendadas.
            if mode == 'home' or heading == 'Recomendadas':
                # Primera fila más abajo; segunda desplazada 7 px para
                # mantener una pequeña separación y seguir dentro de 720p.
                shelf_tops = (350, 535)
            else:
                shelf_tops = (217, 425)
            shelf_left = 59
            label_left = 60
        else:
            # En 1080i, Novedades y Recomendadas reservan espacio para
            # seis líneas de sinopsis y muestran las dos filas completas.
            if mode == 'home' or heading == 'Recomendadas':
                # Solo la primera fila baja 35 px para dejar sitio a la
                # sexta línea de sinopsis. La segunda permanece en Y=785.
                shelf_tops = (520, 785)
            else:
                # Mantener intactas las posiciones del resto de secciones.
                shelf_tops = (326, 638) if show_bottom_panel else (422, 734)
            shelf_left = 88
            label_left = 90
        for control_id, top in zip(SHELF_IDS, shelf_tops):
            try:
                self.getControl(control_id).setPosition(shelf_left, top)
            except Exception as exc:
                xbmc.log('[Darky] No se pudo recolocar la fila %s: %s' % (control_id, exc), xbmc.LOGDEBUG)
        for control_id, top in zip(SHELF_LABEL_IDS, shelf_tops):
            try:
                self.getControl(control_id).setPosition(label_left, top)
            except Exception:
                pass
        # Si no hay géneros, bajar desde la segunda fila vuelve a Novedades;
        # en Películas/Series se conserva la navegación hacia el panel de géneros.
        try:
            if show_bottom_panel:
                self.getControl(SHELF_IDS[1]).controlDown(self.getControl(GENRE_PANEL_ID))
                if show_search_panel and not self.shelf_data.get(SHELF_IDS[1]):
                    self.getControl(SHELF_IDS[0]).controlDown(self.getControl(GENRE_PANEL_ID))
            else:
                self.getControl(SHELF_IDS[1]).controlDown(self.getControl(111))
        except Exception:
            pass
        # Ocultar por completo los encabezados de las filas en todas las secciones.
        self._set_visible(list(SHELF_LABEL_IDS), False)
        first_item = hero
        all_items = []
        for index, control_id in enumerate(SHELF_IDS):
            if index < len(shelf_defs):
                row_title, row_items, fallback_kind = shelf_defs[index]
                row_items = row_items or []
                self.shelf_data[control_id] = row_items
                self.shelf_kinds[control_id] = fallback_kind
                panel = self.getControl(control_id)
                panel.reset()
                panel.addItems([_list_item(item, fallback_kind) for item in row_items])
                self._set_visible([control_id], bool(row_items))
                self._set_visible([SHELF_LABEL_IDS[index]], False)
                all_items.extend(row_items)
                if first_item is None and row_items:
                    first_item = row_items[0]
            else:
                self.shelf_data[control_id] = []
                self.getControl(control_id).reset()
                self._set_visible([control_id], False)
                self._set_visible([SHELF_LABEL_IDS[index]], False)
        self.items = all_items
        if show_search_panel and self.shelf_data.get(SHELF_IDS[0]) and not self.shelf_data.get(SHELF_IDS[1]):
            try:
                self.getControl(SHELF_IDS[0]).controlDown(self.getControl(GENRE_PANEL_ID))
            except Exception:
                pass
        if first_item:
            self._set_hero(first_item)
        else:
            self._set_hero(None)
        # Renderizar géneros antes de fijar el foco para evitar saltos visuales.
        if show_genres:
            if self.genres_loaded and not preserve_genres:
                self._render_genres()
        elif not show_search_panel:
            try:
                self.getControl(GENRE_PANEL_ID).reset()
            except Exception:
                pass

        if focus_id in NAV_IDS:
            self.setFocus(self.getControl(focus_id))
            self.active_shelf = None
        elif focus_id == GENRE_PANEL_ID and show_bottom_panel:
            self.setFocus(self.getControl(GENRE_PANEL_ID))
            self.active_shelf = None
        elif self.shelf_data.get(SHELF_IDS[0]):
            self.setFocus(self.getControl(SHELF_IDS[0]))
            self.active_shelf = SHELF_IDS[0]
        elif self.shelf_data.get(SHELF_IDS[1]):
            self.setFocus(self.getControl(SHELF_IDS[1]))
            self.active_shelf = SHELF_IDS[1]
        else:
            self.setFocus(self.getControl(111))

    def _normalized_genre(self, name):
        return ''.join(ch for ch in unicodedata.normalize('NFKD', (name or '').casefold())
                       if not unicodedata.combining(ch)).strip()

    def _load_genres(self):
        if self.genres_loaded:
            return
        merged = {}
        try:
            prefetched = getattr(self, '_genre_prefetch', None) or {}
            genre_data = {}
            missing = {}
            for kind in ('movie', 'tv'):
                value = prefetched.get(kind)
                if isinstance(value, dict) and isinstance(value.get('genres'), list):
                    genre_data[kind] = value
                else:
                    missing[kind] = (lambda media_kind=kind: tmdb.genres(media_kind))
            if missing:
                genre_data.update(_parallel_jobs(missing, max_workers=2))
            self._genre_prefetch = None
            for kind in ('movie', 'tv'):
                for genre in (genre_data.get(kind) or {}).get('genres', []):
                    name = (genre.get('name') or '').strip()
                    ident = genre.get('id')
                    if not name or ident is None:
                        continue
                    # Mantener Acción (28). Ocultar Guerra, Action & Adventure,
                    # Sci-Fi & Fantasy, Soap y Talk. War & Politics (10768) se
                    # presenta traducido como Política.
                    try:
                        genre_id = int(ident)
                        if genre_id in (10752, 10759, 10765, 10766, 10767):
                            continue
                        if genre_id == 10768:
                            name = 'Política'
                    except (TypeError, ValueError):
                        pass
                    key = self._normalized_genre(name)
                    entry = merged.setdefault(key, {'name': name, 'movie_id': '', 'tv_id': ''})
                    if kind == 'movie':
                        entry['movie_id'] = str(ident)
                    else:
                        entry['tv_id'] = str(ident)
            self.genres = sorted(merged.values(), key=lambda item: self._normalized_genre(item['name']))
            self.genres_loaded = True
            self._render_genres()
        except Exception as exc:
            xbmc.log('[Darky] No se pudieron cargar los géneros TMDb: %s' % exc, xbmc.LOGERROR)
            try:
                xbmcgui.Dialog().notification('Darky', 'No se pudieron cargar los géneros', xbmcgui.NOTIFICATION_INFO, 4000)
            except Exception:
                pass

    def _render_genres(self):
        try:
            panel = self.getControl(GENRE_PANEL_ID)
            if self.heading not in ('Películas', 'Series', 'Clásicas'):
                panel.reset()
                self._set_visible([GENRE_PANEL_ID], False)
                return
            panel.reset()
            genre_items = []
            for genre in self.genres:
                # El panel inferior respeta el catálogo desde el que se ha entrado.
                if self.genre_scope in ('movie', 'classic') and not genre.get('movie_id'):
                    continue
                if self.genre_scope == 'tv' and not genre.get('tv_id'):
                    continue
                li = xbmcgui.ListItem(label=genre['name'])
                li.setProperty('darky.genre.movie_id', genre.get('movie_id', ''))
                li.setProperty('darky.genre.tv_id', genre.get('tv_id', ''))
                li.setProperty('darky.genre.name', genre['name'])
                genre_items.append(li)
            if genre_items:
                panel.addItems(genre_items)
            self._set_visible([GENRE_PANEL_ID], bool(genre_items))
        except Exception as exc:
            xbmc.log('[Darky] Error dibujando los géneros: %s' % exc, xbmc.LOGERROR)

    def _open_selected_genre(self):
        try:
            selected = self.getControl(GENRE_PANEL_ID).getSelectedItem()
            if not selected:
                return
            name = selected.getProperty('darky.genre.name') or selected.getLabel()
            movie_id = selected.getProperty('darky.genre.movie_id')
            tv_id = selected.getProperty('darky.genre.tv_id')
            cache_key = (self.genre_scope, str(movie_id or ''), str(tv_id or ''))
            if self._active_genre_filter == cache_key:
                return

            cached = self._genre_cache.get(cache_key)
            if cached and time.monotonic() - cached[0] < 900:
                results = list(cached[1])
            else:
                catalogs = []
                genre_jobs = {}
                if movie_id and self.genre_scope in ('all', 'movie', 'classic'):
                    if self.genre_scope == 'classic':
                        classic_params = {
                            'with_genres': movie_id,
                            'primary_release_date.gte': '1910-01-01',
                            'primary_release_date.lte': '1979-12-31',
                            'vote_average.gte': '6.7',
                            'vote_count.gte': '250',
                            'sort_by': 'vote_average.desc',
                        }
                    else:
                        classic_params = {'with_genres': movie_id}
                    genre_jobs['movies'] = lambda: _merge_pages(
                        lambda page: tmdb.discover('movie', classic_params, page), 3
                    )
                if tv_id and self.genre_scope in ('all', 'tv'):
                    genre_jobs['series'] = lambda: _merge_pages(
                        lambda page: tmdb.discover('tv', {'with_genres': tv_id}, page), 1
                    )
                loaded = _parallel_jobs(genre_jobs, max_workers=2)
                if loaded.get('movies'):
                    catalogs.append((loaded['movies'], 'movie'))
                if loaded.get('series'):
                    catalogs.append((loaded['series'], 'tv'))
                results = _combine_catalogs(*catalogs)
                if self.genre_scope == 'classic':
                    results = [dict(item, _darky_classics=True) for item in results]
                if results:
                    self._genre_cache[cache_key] = (time.monotonic(), list(results))

            if not results:
                xbmc.log('[Darky] TMDb no devolvió resultados para el género %s.' % name, xbmc.LOGINFO)
                return

            section = self.heading if self.heading in ('Películas', 'Series', 'Clásicas') else (
                'Clásicas' if self.genre_scope == 'classic' else
                ('Películas' if self.genre_scope == 'movie' else 'Series')
            )
            fallback = 'movie' if self.genre_scope in ('movie', 'classic') else 'tv'
            self._active_genre_filter = cache_key
            # No reconstruir la barra de géneros en cada movimiento: mantener
            # la selección y el desplazamiento horizontal evita saltos visibles.
            self._render_shelves(
                section, [(name, results, fallback)], mode='browse',
                focus_id=GENRE_PANEL_ID, preserve_genres=True
            )
            panel = self.getControl(GENRE_PANEL_ID)
            if self.getFocusId() != GENRE_PANEL_ID:
                self.setFocus(panel)
        except Exception as exc:
            xbmc.log('[Darky] Error abriendo género automáticamente: %s' % exc, xbmc.LOGERROR)

    def _switch_to_home(self, load=True, focus_id=None):
        self.search_state = None
        self.search_stack = []
        if not load and getattr(self, 'home_all', None):
            shelf_defs = [
                ('Novedades en películas', self.home_movies, 'movie'),
                ('Novedades en series', self.home_series, 'tv'),
            ]
            self.genre_scope = 'all'
            self._render_shelves('Novedades', shelf_defs, mode='home',
                                 hero=self.last_home[0] if self.last_home else self.home_all[0],
                                 focus_id=focus_id)
            if focus_id is None:
                self.setFocus(self.getControl(111))
            return
        try:
            # Novedades muestra estrenos/novedades, no tendencias generales.
            loaded = _parallel_jobs({
                'now_movies': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'now_playing', page), 2),
                'upcoming_movies': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'upcoming', page), 2),
                # La fila de series de Novedades usa tendencias actuales (diarias) de TMDb.
                'trending_series': lambda: _merge_pages(tmdb.trending_tv, 3),
                'genres_movie': lambda: tmdb.genres('movie'),
                'genres_tv': lambda: tmdb.genres('tv'),
            }, max_workers=5)
            now_movies = loaded.get('now_movies') or []
            upcoming_movies = loaded.get('upcoming_movies') or []
            trending_series = loaded.get('trending_series') or []
            if not (now_movies or upcoming_movies or trending_series):
                raise RuntimeError('TMDb no ha devuelto catálogos para Novedades.')
            self._genre_prefetch = {
                'movie': loaded.get('genres_movie') or {},
                'tv': loaded.get('genres_tv') or {},
            }
            self.last_home = _combine_catalogs((now_movies, 'movie'), (trending_series, 'tv'))
            self.home_movies = _combine_catalogs((now_movies, 'movie'), (upcoming_movies, 'movie'))
            self.home_series = _combine_catalogs((trending_series, 'tv'))
            self.home_all = _combine_catalogs((self.home_movies, 'movie'), (self.home_series, 'tv'))
            shelf_defs = [
                ('Novedades en películas', self.home_movies, 'movie'),
                ('Novedades en series', self.home_series, 'tv'),
            ]
            hero = self.home_movies[0] if self.home_movies else (self.home_series[0] if self.home_series else None)
            self.genre_scope = 'all'
            self._render_shelves('Novedades', shelf_defs, mode='home', hero=hero, focus_id=focus_id)
            if focus_id is None:
                self.setFocus(self.getControl(111))
        except Exception as exc:
            xbmc.log('[Darky] Error cargando Novedades: %s' % exc, xbmc.LOGERROR)
            xbmcgui.Dialog().ok('Darky', str(exc))
            self.genre_scope = 'all'
            self._render_shelves('Novedades', [], mode='home')

    def _show_browse(self, heading, results, fallback_kind='movie', genre_scope=None, shelf_defs=None, focus_id=None):
        results = results or []
        if genre_scope is None:
            if heading == 'Películas':
                genre_scope = 'movie'
            elif heading == 'Series':
                genre_scope = 'tv'
            elif heading == 'Clásicas':
                genre_scope = 'classic'
            else:
                genre_scope = 'all'
        self.genre_scope = genre_scope
        if shelf_defs is None:
            if heading == 'Recomendadas':
                movies = [x for x in results if _kind(x, fallback_kind) == 'movie']
                shows = [x for x in results if _kind(x, fallback_kind) == 'tv']
                shelf_defs = [
                    ('Películas recomendadas', movies, 'movie'),
                    ('Series recomendadas', shows, 'tv'),
                ]
            else:
                # Mi lista y Seguimiento conservan el diseño anterior:
                # una única fila horizontal con películas y series mezcladas.
                shelf_defs = [(heading, results, fallback_kind)]
        if focus_id is None:
            focus_id = self._render_focus_id
        self._render_shelves(heading, shelf_defs, mode='browse', focus_id=focus_id)

    def _store_nav_catalog_cache(self, category):
        if category not in ('movies', 'series', 'recommended', 'classics'):
            return
        shelf_defs = []
        for index, control_id in enumerate(SHELF_IDS):
            row_items = list(self.shelf_data.get(control_id) or [])
            if not row_items:
                continue
            fallback_kind = self.shelf_kinds.get(control_id, 'movie')
            if category == 'recommended':
                row_title = 'Películas recomendadas' if fallback_kind == 'movie' else 'Series recomendadas'
            else:
                row_title = self.heading
            shelf_defs.append((row_title, row_items, fallback_kind))
        self._catalog_cache[category] = (time.monotonic(), self.heading, self.genre_scope, shelf_defs)

    def _open_catalog(self, category, focus_id=None):
        self.search_state = None
        self.search_stack = []
        if category in ('movies', 'series', 'recommended', 'classics'):
            cached = self._catalog_cache.get(category)
            if cached and time.monotonic() - cached[0] < 600:
                _, heading, genre_scope, shelf_defs = cached
                self.genre_scope = genre_scope
                self._active_genre_filter = None
                self._render_shelves(heading, shelf_defs, mode='browse', focus_id=focus_id)
                return
        self._render_focus_id = focus_id
        try:
            if category == 'movies':
                loaded = _parallel_jobs({
                    'popular': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'popular', page), 2),
                    'now': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'now_playing', page), 2),
                    'top': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'top_rated', page), 2),
                }, max_workers=3)
                popular, now, top = (loaded.get('popular') or [], loaded.get('now') or [], loaded.get('top') or [])
                self._show_browse('Películas', _combine_catalogs((popular, 'movie'), (now, 'movie'), (top, 'movie')), 'movie', genre_scope='movie')
            elif category == 'series':
                loaded = _parallel_jobs({
                    'popular': lambda: _merge_pages(lambda page: tmdb.catalog('tv', 'popular', page), 2),
                    'airing': lambda: _merge_pages(lambda page: tmdb.catalog('tv', 'airing_today', page), 2),
                    'top': lambda: _merge_pages(lambda page: tmdb.catalog('tv', 'top_rated', page), 2),
                }, max_workers=3)
                popular, airing, top = (loaded.get('popular') or [], loaded.get('airing') or [], loaded.get('top') or [])
                self._show_browse('Series', _combine_catalogs((popular, 'tv'), (airing, 'tv'), (top, 'tv')), 'tv', genre_scope='tv')
            elif category in ('episodes', 'recommended'):
                loaded = _parallel_jobs({
                    'movies_top': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'top_rated', page), 2),
                    'movies_popular': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'popular', page), 2),
                    'shows_top': lambda: _merge_pages(lambda page: tmdb.catalog('tv', 'top_rated', page), 2),
                    'shows_popular': lambda: _merge_pages(lambda page: tmdb.catalog('tv', 'popular', page), 2),
                }, max_workers=4)
                movies = loaded.get('movies_top') or []
                popular_movies = loaded.get('movies_popular') or []
                shows = loaded.get('shows_top') or []
                popular_shows = loaded.get('shows_popular') or []
                recommended_movies = _combine_catalogs((movies, 'movie'), (popular_movies, 'movie'))
                recommended_shows = _combine_catalogs((shows, 'tv'), (popular_shows, 'tv'))
                self._show_browse('Recomendadas', _combine_catalogs((recommended_movies, 'movie'), (recommended_shows, 'tv')), 'movie', genre_scope='all', shelf_defs=[('Películas recomendadas', recommended_movies, 'movie'), ('Series recomendadas', recommended_shows, 'tv')])
            elif category == 'mylist':
                self._show_browse('Mi lista', library.load(), 'movie')
            elif category == 'myseries':
                self._show_browse('Seguimiento', _load_followup_items(), 'movie')
            elif category == 'top':
                loaded = _parallel_jobs({
                    'movies': lambda: _merge_pages(lambda page: tmdb.catalog('movie', 'top_rated', page), 2),
                    'series': lambda: _merge_pages(lambda page: tmdb.catalog('tv', 'top_rated', page), 2),
                    'trends': lambda: _merge_pages(tmdb.trending, 2),
                }, max_workers=3)
                movies, series, trends = (loaded.get('movies') or [], loaded.get('series') or [], loaded.get('trends') or [])
                self._show_browse('Aclamadas', _combine_catalogs((movies, 'movie'), (series, 'tv'), (trends, 'movie')))
            elif category == 'classics':
                params = {
                    'primary_release_date.gte': '1910-01-01',
                    'primary_release_date.lte': '1979-12-31',
                    'vote_average.gte': '6.7',
                    'vote_count.gte': '250',
                    'sort_by': 'vote_average.desc',
                }
                results = _merge_pages(lambda page: tmdb.discover('movie', params, page), 3)
                results = [dict(item, _darky_classics=True) for item in results]
                self._show_browse('Clásicas', results, 'movie', genre_scope='classic')
            elif category == 'drama':
                results = _merge_pages(lambda page: tmdb.discover('movie', {'with_genres': '18'}, page), 3)
                self._show_browse('Dramas', results, 'movie')
            elif category == 'spanish':
                results = _merge_pages(lambda page: tmdb.discover('movie', {'with_origin_country': 'ES'}, page), 3)
                self._show_browse('Cine español', results, 'movie')
            elif category == 'action':
                results = _merge_pages(lambda page: tmdb.discover('movie', {'with_genres': '28'}, page), 3)
                self._show_browse('Acción', results, 'movie')
            self._store_nav_catalog_cache(category)
        except Exception as exc:
            xbmc.log('[Darky] Error cargando sección %s: %s' % (category, exc), xbmc.LOGERROR)
            xbmcgui.Dialog().ok('Darky', str(exc))
        finally:
            self._render_focus_id = None

    def _search(self, focus_id=None):
        """Abre el selector Películas / Series / Personas en la barra inferior."""
        self.search_stack = []
        self.search_state = {'stage': 'choose'}
        self._render_search_state(self.search_state)

    def _search_categories(self):
        return [
            {'search_category': 'movie', 'title': 'Películas'},
            {'search_category': 'tv', 'title': 'Series'},
            {'search_category': 'person', 'title': 'Personas'},
        ]

    def _render_search_panel(self, entries, focus=False):
        panel = self.getControl(GENRE_PANEL_ID)
        panel.reset()
        for entry in entries or []:
            li = xbmcgui.ListItem(label=entry.get('title') or entry.get('name') or 'Colección')
            category = entry.get('search_category')
            if category:
                li.setProperty('darky.search.category', category)
            if entry.get('type') == 'collection' or entry.get('media_type') == 'collection':
                li.setProperty('darky.type', 'collection')
                li.setProperty('darky.id', str(entry.get('id') or ''))
                li.setProperty('darky.title', entry.get('title') or entry.get('name') or '')
                li.setProperty('darky.poster_path', entry.get('poster_path') or entry.get('profile_path') or '')
                li.setProperty('darky.backdrop_path', entry.get('backdrop_path') or '')
                li.setProperty('darky.overview', entry.get('overview') or '')
                for key in ('collection_type', 'person_id', 'person_name', 'person_profile_path',
                            'person_role', 'person_media_type'):
                    li.setProperty('darky.collection.' + key, str(entry.get(key) or ''))
            panel.addItem(li)
        visible = bool(entries)
        self._set_visible([GENRE_PANEL_ID], visible)
        if focus and visible:
            self.setFocus(panel)
            self.active_shelf = None

    def _make_person_folder(self, person, folder_type='person', role='', media_type=''):
        person_id = str(person.get('id') or person.get('person_id') or '')
        name = person.get('name') or person.get('person_name') or 'Persona'
        profile = person.get('profile_path') or person.get('person_profile_path') or ''
        if folder_type == 'person':
            label = name
            suffix = 'root'
        elif folder_type == 'person_role':
            label = 'Como actor/actriz' if role == 'cast' else 'Como director/a'
            suffix = role
        else:
            label = 'Películas' if media_type == 'movie' else 'Series'
            suffix = '%s-%s' % (role, media_type)
        ident = 'person-%s-%s' % (person_id, suffix)
        overview = person.get('biography') or person.get('overview') or ''
        return {
            'type': 'collection', 'media_type': 'collection', 'id': ident,
            'title': label, 'poster_path': profile, 'profile_path': profile,
            'backdrop_path': person.get('backdrop_path') or '', 'overview': overview,
            'collection_type': folder_type, 'person_id': person_id,
            'person_name': name, 'person_profile_path': profile,
            'person_role': role, 'person_media_type': media_type,
        }

    def _person_root_item(self, person):
        data = dict(person or {})
        if not data.get('overview'):
            known = []
            for work in data.get('known_for') or []:
                title = work.get('title') or work.get('name')
                if title and title not in known:
                    known.append(title)
            if known:
                data['overview'] = 'Conocido/a por: ' + ', '.join(known[:5])
        return self._make_person_folder(data, 'person')

    def _render_search_state(self, state):
        """Reconstruye cada nivel del buscador conservando sus filtros."""
        self.search_state = state
        stage = state.get('stage')
        if stage == 'mylist':
            self.search_state = None
            self.search_stack = []
            self._show_browse('Mi lista', library.load(), 'movie')
            return
        if stage == 'choose':
            self._render_shelves('Buscar', [], mode='browse', focus_id=GENRE_PANEL_ID)
            self.getControl(20).setLabel(_gold('BUSCAR'))
            self.getControl(21).setLabel('PELÍCULAS  •  SERIES  •  PERSONAS')
            self._render_search_panel(self._search_categories(), focus=True)
            return
        if stage == 'results':
            category = state.get('category')
            query = state.get('query') or ''
            results = state.get('results') or []
            label = {'movie': 'Películas', 'tv': 'Series', 'person': 'Personas'}.get(category, 'Resultados')
            heading = '%s: %s' % (label, query)
            fallback = 'collection' if category == 'person' else category
            self._render_shelves(heading, [(heading, results, fallback)], mode='browse',
                                 focus_id=GENRE_PANEL_ID if not results else SHELF_IDS[0])
            self._render_search_panel(self._search_categories(), focus=not bool(results))
            return
        if stage == 'person_roles':
            person = state.get('person') or {}
            folders = state.get('folders') or []
            self._render_shelves('PERSONA: ' + (person.get('name') or 'Persona'), [], mode='browse',
                                 hero=self._make_person_folder(person), focus_id=GENRE_PANEL_ID)
            self._render_search_panel(folders, focus=True)
            return
        if stage == 'person_media':
            person = state.get('person') or {}
            role_label = 'actor/actriz' if state.get('role') == 'cast' else 'director/a'
            folders = state.get('folders') or []
            self._render_shelves('%s · %s' % (person.get('name') or 'Persona', role_label), [],
                                 mode='browse', hero=self._make_person_folder(person),
                                 focus_id=GENRE_PANEL_ID)
            self._render_search_panel(folders, focus=True)
            return
        if stage == 'filmography':
            person = state.get('person') or {}
            results = state.get('results') or []
            media = state.get('media_type') or 'movie'
            role_label = 'actor/actriz' if state.get('role') == 'cast' else 'director/a'
            media_label = 'Películas' if media == 'movie' else 'Series'
            heading = '%s · %s como %s' % (person.get('name') or 'Persona', media_label, role_label)
            folder = state.get('folder') or self._make_person_folder(person, 'person_media', state.get('role'), media)
            self._render_shelves(heading, [(heading, results, media)], mode='browse',
                                 focus_id=SHELF_IDS[0] if results else GENRE_PANEL_ID)
            self._render_search_panel([folder], focus=not bool(results))
            return

    def _push_search_state(self):
        if self.search_state is not None:
            self.search_stack.append(self.search_state)

    def _search_by_category(self, category):
        query = xbmcgui.Dialog().input(
            'Buscar películas' if category == 'movie' else
            ('Buscar series' if category == 'tv' else 'Buscar actores, actrices y directores'),
            type=xbmcgui.INPUT_ALPHANUM)
        if not query:
            return
        try:
            if category == 'movie':
                results = _merge_pages(lambda page: tmdb.search_movies(query, page), 3)
                results = _sort_results_newest(results)
                for item in results:
                    item['media_type'] = 'movie'
            elif category == 'tv':
                results = _merge_pages(lambda page: tmdb.search_series(query, page), 3)
                results = _sort_results_newest(results)
                for item in results:
                    item['media_type'] = 'tv'
            else:
                people = _merge_pages(lambda page: tmdb.search_people(query, page), 3)
                # Las personas no tienen fecha de estreno propia: ordenar por la
                # obra más reciente que TMDb incluye en known_for y después por
                # popularidad. Así se mantiene arriba a quienes tienen actividad
                # reciente sin perder los resultados sin fecha.
                def _person_sort_key(person):
                    try:
                        popularity = float(person.get('popularity') or 0)
                    except (TypeError, ValueError):
                        popularity = 0.0
                    recent = _person_latest_known_date(person)
                    return (bool(recent), recent, popularity)
                people.sort(key=_person_sort_key, reverse=True)
                results = [self._person_root_item(person) for person in people if person.get('id')]
            self._push_search_state()
            self._render_search_state({
                'stage': 'results', 'category': category, 'query': query,
                'results': results,
            })
            if not results:
                xbmcgui.Dialog().notification('Darky', 'No se encontraron resultados.', xbmcgui.NOTIFICATION_INFO, 3000)
        except Exception as exc:
            xbmc.log('[Darky] Error en búsqueda %s: %s' % (category, exc), xbmc.LOGERROR)
            xbmcgui.Dialog().ok('Darky', str(exc))

    def _person_credit_sets(self, credits):
        cast = list((credits or {}).get('cast') or [])
        crew = list((credits or {}).get('crew') or [])
        directors = []
        for item in crew:
            job = ' '.join((item.get('job') or '').strip().casefold().split())
            # Incluir dirección/co-dirección y dirección de episodios; excluir
            # asistentes y fotografía, que TMDb también etiqueta con "director".
            if ('director' in job and
                    not any(token in job for token in ('assistant', 'photography', 'casting director', 'art director'))):
                directors.append(item)
        return cast, directors

    def _person_media_folders(self, person, role, credits):
        cast, directors = self._person_credit_sets(credits)
        works = cast if role == 'cast' else directors
        movie_count = len({str(item.get('id')) for item in works
                           if item.get('media_type') == 'movie' and item.get('id')})
        tv_count = len({str(item.get('id')) for item in works
                        if item.get('media_type') == 'tv' and item.get('id')})
        entries = []
        for media, count in (('movie', movie_count), ('tv', tv_count)):
            if count:
                folder = self._make_person_folder(person, 'person_media', role, media)
                folder['title'] = ('Películas' if media == 'movie' else 'Series') + ' (%d)' % count
                entries.append(folder)
        return entries

    def _person_filmography(self, credits, role, media_type):
        cast, directors = self._person_credit_sets(credits)
        source = cast if role == 'cast' else directors
        results = []
        seen = set()
        for original in source:
            if original.get('media_type') != media_type:
                continue
            ident = str(original.get('id') or '')
            if not ident or ident in seen:
                continue
            seen.add(ident)
            item = dict(original)
            item['media_type'] = media_type
            if media_type == 'movie':
                item['title'] = item.get('title') or item.get('original_title') or 'Sin título'
            else:
                item['title'] = item.get('name') or item.get('original_name') or 'Sin título'
            results.append(item)
        return _sort_results_newest(results)

    def _handle_search_panel_click(self):
        try:
            selected = self.getControl(GENRE_PANEL_ID).getSelectedItem()
            if not selected:
                return
            category = selected.getProperty('darky.search.category')
            if category:
                self._search_by_category(category)
                return
            if selected.getProperty('darky.type') == 'collection':
                self._open_collection({
                    'type': 'collection', 'media_type': 'collection',
                    'id': selected.getProperty('darky.id'),
                    'title': selected.getProperty('darky.title'),
                    'poster_path': selected.getProperty('darky.poster_path'),
                    'overview': selected.getProperty('darky.overview'),
                    'collection_type': selected.getProperty('darky.collection.collection_type'),
                    'person_id': selected.getProperty('darky.collection.person_id'),
                    'person_name': selected.getProperty('darky.collection.person_name'),
                    'person_profile_path': selected.getProperty('darky.collection.person_profile_path'),
                    'person_role': selected.getProperty('darky.collection.person_role'),
                    'person_media_type': selected.getProperty('darky.collection.person_media_type'),
                })
        except Exception as exc:
            xbmc.log('[Darky] Error al abrir una opción del buscador: %s' % exc, xbmc.LOGERROR)

    def _open_collection(self, item):
        try:
            if self.search_state is None:
                if self.heading == 'Mi lista':
                    self.search_stack.append({'stage': 'mylist'})
            else:
                self._push_search_state()
            person_id = str(item.get('person_id') or '')
            if not person_id:
                return
            person_data = tmdb.person_details(person_id)
            person = {
                'id': person_id,
                'name': person_data.get('name') or item.get('person_name') or item.get('title') or 'Persona',
                'profile_path': person_data.get('profile_path') or item.get('person_profile_path') or item.get('poster_path') or '',
                'biography': person_data.get('biography') or item.get('overview') or '',
            }
            credits = person_data.get('combined_credits') or {}
            collection_type = item.get('collection_type') or 'person'
            if collection_type == 'person':
                cast, directors = self._person_credit_sets(credits)
                folders = []
                if cast:
                    folder = self._make_person_folder(person, 'person_role', 'cast')
                    folder['title'] += ' (%d)' % len(cast)
                    folders.append(folder)
                if directors:
                    folder = self._make_person_folder(person, 'person_role', 'director')
                    folder['title'] += ' (%d)' % len(directors)
                    folders.append(folder)
                if not folders:
                    xbmcgui.Dialog().notification('Darky', 'TMDb no tiene créditos disponibles para esta persona.', xbmcgui.NOTIFICATION_INFO, 3500)
                self._render_search_state({'stage': 'person_roles', 'person': person, 'credits': credits, 'folders': folders})
            elif collection_type == 'person_role':
                role = item.get('person_role') or 'cast'
                folders = self._person_media_folders(person, role, credits)
                self._render_search_state({'stage': 'person_media', 'person': person, 'credits': credits,
                                           'role': role, 'folders': folders})
            elif collection_type == 'person_media':
                role = item.get('person_role') or 'cast'
                media = item.get('person_media_type') or 'movie'
                results = self._person_filmography(credits, role, media)
                folder = self._make_person_folder(person, 'person_media', role, media)
                folder['title'] = ('Películas' if media == 'movie' else 'Series') + ' de ' + person['name']
                self._render_search_state({'stage': 'filmography', 'person': person, 'credits': credits,
                                           'role': role, 'media_type': media, 'results': results, 'folder': folder})
                if not results:
                    xbmcgui.Dialog().notification('Darky', 'No hay contenidos en esta categoría.', xbmcgui.NOTIFICATION_INFO, 3000)
        except Exception as exc:
            xbmc.log('[Darky] Error cargando filmografía: %s' % exc, xbmc.LOGERROR)
            xbmcgui.Dialog().ok('Darky', str(exc))

    def _play_something(self):
        pool = getattr(self, 'home_all', self.last_home)[:]
        if not pool:
            try:
                pool = _merge_pages(tmdb.trending, 2)
            except Exception as exc:
                xbmcgui.Dialog().ok('Darky', str(exc))
                return
        pool = [x for x in pool if x.get('media_type') in ('movie', 'tv')]
        if pool:
            self._open_detail(random.choice(pool))

    def _surprise(self):
        self._play_something()

    def _open_shelf_selected(self, control_id):
        try:
            position = self.getControl(control_id).getSelectedPosition()
            items = self.shelf_data.get(control_id) or []
            if 0 <= position < len(items):
                item = items[position]
                if _kind(item) == 'collection':
                    self._open_collection(item)
                else:
                    self._open_detail(item)
        except Exception as exc:
            xbmcgui.Dialog().ok('Darky', str(exc))

    def _open_selected(self):
        self._open_shelf_selected(SHELF_IDS[0])

    def _open_detail(self, obj):
        kind = _kind(obj)
        ident = obj.get('id')
        if not ident:
            return
        detail = DarkyDetail('darky-detail.xml', ADDON_PATH, 'Default', '1080i')
        detail.set_context(kind, ident, obj, parent_window=self)
        detail.doModal()
        del detail


class DarkyDetail(xbmcgui.WindowXMLDialog):
    def __init__(self, xml_file, script_path, default_skin='Default', default_res='1080i'):
        script_path, default_skin, default_res = window_xml.resolve_window_xml(
            xml_file, script_path, default_skin, default_res
        )
        xbmcgui.WindowXMLDialog.__init__(self, xml_file, script_path, default_skin, default_res)
        self.kind = 'movie'
        self.ident = ''
        self.seed = {}
        self.data = {}
        self.panel_mode = 'seasons'
        self.panel_items = []
        self.parent_window = None
        self.restore_season = None
        self.restore_episode = None
        self.cached_data = None

    def set_context(self, kind, ident, seed=None, parent_window=None, restore_season=None, restore_episode=None, cached_data=None):
        self.kind = kind
        self.ident = str(ident)
        self.seed = seed or {}
        self.parent_window = parent_window
        self.restore_season = restore_season
        self.restore_episode = restore_episode
        self.cached_data = cached_data if isinstance(cached_data, dict) else None

    def onInit(self):
        # El fondo base queda fijo. El fanart de TMDb va en una capa aparte,
        # para que una carga lenta no descubra la pantalla principal de Kodi.
        self.getControl(1).setImage(FANART)
        self.getControl(4).setImage(LOGO)
        self.getControl(6).setVisible(False)
        if self.cached_data:
            # Al volver de reproducir ya tenemos la ficha completa que se usó
            # para abrir el episodio. Reutilizarla evita otra petición TMDb
            # (que en Android podía bloquear el regreso durante varios segundos).
            self.data = dict(self.cached_data)
            xbmc.log('[Darky] Restaurando ficha desde datos TMDb en memoria; se omite consulta de red.', xbmc.LOGDEBUG)
        else:
            try:
                self.data = tmdb.details(self.kind, self.ident)
            except Exception as exc:
                self.data = self.seed
                xbmc.log('[Darky] No se pudieron cargar los detalles TMDb: %s' % exc, xbmc.LOGWARNING)
                xbmcgui.Dialog().ok('Darky', str(exc))
        if self.seed.get('_darky_classics'):
            self.data['_darky_classics'] = True
        title = _title(self.data)
        self.getControl(20).setLabel(_gold(title))
        self.getControl(21).setLabel(_meta_highlighted(self.data, self.kind))
        if self.cached_data:
            # En la restauración no solicitar /translations: solo usar la
            # sinopsis ya incluida en la ficha que estaba abierta.
            plot = tmdb.overview(self.data) or tmdb.overview(self.seed)
        else:
            plot = tmdb.get_overview(self.kind, self.ident, self.data) or tmdb.get_overview(self.kind, self.ident, self.seed)
        self.getControl(22).setLabel(plot or 'TMDb no tiene una sinopsis disponible para este título.')
        self.getControl(5).setImage(tmdb.image(self.data.get('poster_path'), 'w500'))
        # Cambiar al fanart de la película/serie solo cuando la ficha ya está
        # cargada y existe una ruta de imagen válida; si no, queda el de Darky.
        backdrop_path = self.data.get('backdrop_path') or self.seed.get('backdrop_path')
        backdrop = tmdb.image(backdrop_path, 'w1280') if backdrop_path else ''
        if backdrop:
            try:
                backdrop_control = self.getControl(6)
                backdrop_control.setImage(backdrop)
                backdrop_control.setVisible(True)
                xbmc.log('[Darky] Fanart de ficha cargado: %s' % backdrop, xbmc.LOGDEBUG)
            except Exception as exc:
                xbmc.log('[Darky] No se pudo mostrar el fanart de la ficha: %s' % exc, xbmc.LOGWARNING)
        else:
            xbmc.log('[Darky] La ficha %s no tiene backdrop_path de TMDb.' % title, xbmc.LOGDEBUG)
        genres = ', '.join(x.get('name', '') for x in self.data.get('genres', []) if x.get('name'))
        self.getControl(23).setLabel(genres)
        self.getControl(201).setLabel('Quitar de Mi lista' if library.contains(self.kind, self.ident) else '+  Añadir a Mi lista')
        if self.kind == 'tv':
            if self.restore_season:
                self._show_episodes(self.restore_season)
                try:
                    ctl = self.getControl(300)
                    self.setFocus(ctl)
                    if self.restore_episode:
                        for idx, li in enumerate(self.panel_items):
                            if li.getProperty('darky.episode') == str(self.restore_episode):
                                ctl.selectItem(idx)
                                break
                except Exception:
                    pass
                self.restore_season = None
                self.restore_episode = None
            else:
                self._show_seasons()
        else:
            self.getControl(30).setLabel('Película')
            self.getControl(31).setLabel('Selecciona una fuente para reproducir.')
            self.getControl(300).setVisible(False)
            try:
                self.setFocus(self.getControl(202))
            except Exception:
                pass

    def onAction(self, action):
        action_id = action.getId()
        if action_id in (117, 101, 108):
            try:
                if self.getFocusId() == 201:
                    self.onClick(201)
                    return True
            except Exception:
                pass
        if action_id in (9, 10, 92):
            if self.panel_mode == 'episodes':
                self._show_seasons()
                self.setFocus(self.getControl(300))
            else:
                self.close()
            return True
        return False

    def onClick(self, control_id):
        if control_id == 201:
            added = library.toggle({
                'media_type': self.kind, 'id': self.ident,
                'title': _title(self.data), 'name': self.data.get('name'),
                'poster_path': self.data.get('poster_path'),
                'backdrop_path': self.data.get('backdrop_path'),
                'overview': self.data.get('overview'),
                'release_date': self.data.get('release_date') or self.data.get('first_air_date'),
                'vote_average': self.data.get('vote_average'),
            })
            self.getControl(201).setLabel('Quitar de Mi lista' if added else '+  Añadir a Mi lista')
        elif control_id == 202:
            self._play_title()
        elif control_id == 203:
            self.close()
        elif control_id == 300:
            self._panel_click()

    def _imdb_id(self):
        external = self.data.get('external_ids') or {}
        return (external.get('imdb_id') or '').strip()

    def _queue_playback_and_close(self, item, kind, season=None, episode=None, start_over=False):
        """Guarda la fuente y cierra solo la ficha; DARKY queda detrás del vídeo."""
        if self.parent_window:
            show_data = dict(self.data)
            detail_state = {
                'kind': kind,
                'ident': self.ident,
                'seed': dict(self.seed),
                # Guardar la ficha ya resuelta para restaurarla sin repetir
                # las peticiones de detalles/traducciones al salir del vídeo.
                'cached_data': dict(self.data),
                'season': season,
                'episode': episode,
                'panel_mode': 'episodes' if kind == 'tv' and season is not None else self.panel_mode,
            }
            # Capturar el foco y el índice ANTES de cerrar la ventana padre.
            self.parent_window.pending_return_state = self.parent_window.capture_state(detail_state)
            self.parent_window.pending_play = (
                item, kind, self.ident, season, episode, self.seed, self.panel_mode, show_data, bool(start_over)
            )
        self.close()

    def _play_title(self):
        if self.kind != 'movie':
            self._show_seasons()
            return
        imdb_id = self._imdb_id()
        if not imdb_id:
            xbmcgui.Dialog().ok('Darky', 'TMDb no ha proporcionado el identificador IMDb necesario para consultar las fuentes.')
            return
        start_over = False
        saved_position = movie_progress.position(self.ident)
        if saved_position > 5:
            choice = xbmcgui.Dialog().select(
                'La película tiene una reproducción pendiente',
                ['Reanudar desde %s' % series_store.time_label(saved_position),
                 'Empezar desde el principio']
            )
            if choice < 0:
                return
            start_over = choice == 1
        chosen = sources.choose('movie', imdb_id, info=self.data)
        if chosen:
            self._queue_playback_and_close(chosen, 'movie', start_over=start_over)

    def _play_episode(self, selected):
        imdb_id = self._imdb_id()
        if not imdb_id:
            xbmcgui.Dialog().ok('Darky', 'TMDb no ha proporcionado el identificador IMDb necesario para consultar las fuentes.')
            return
        season = selected.getProperty('darky.season')
        episode = selected.getProperty('darky.episode')
        start_over = False
        saved_position = series_store.position(self.ident, season, episode)
        if saved_position > 5:
            choice = xbmcgui.Dialog().select(
                'Este capítulo está sin terminar',
                ['Reanudar desde %s' % series_store.time_label(saved_position),
                 'Empezar desde el principio']
            )
            if choice < 0:
                return
            start_over = choice == 1
        source_info = dict(self.data)
        source_info['_darky_episode_title'] = selected.getProperty('darky.episode_title') or ''
        source_info['_darky_episode_original_title'] = selected.getProperty('darky.episode_original_title') or ''
        chosen = sources.choose('tv', imdb_id, season, episode, info=source_info)
        if chosen:
            self._queue_playback_and_close(chosen, 'tv', season, episode, start_over=start_over)

    def _show_seasons(self):
        self.panel_mode = 'seasons'
        seasons = [x for x in self.data.get('seasons', []) if int(x.get('season_number', 0) or 0) > 0]
        self.getControl(30).setLabel('TEMPORADAS')
        self.getControl(31).setLabel('Selecciona una temporada para consultar sus episodios.')
        self.panel_items = []
        list_items = []
        for season in seasons:
            season_number = int(season.get('season_number', 0) or 0)
            watched, total = series_store.season_summary(self.ident, season_number)
            suffix = '  •  %s/%s vistos' % (watched, total) if total else ''
            li = xbmcgui.ListItem(label='Temporada %s  •  %s episodios%s' % (
                season_number, season.get('episode_count', '?'), suffix))
            li.setArt({'thumb': tmdb.image(season.get('poster_path'), 'w342')})
            li.setProperty('darky.panel_type', 'season')
            li.setProperty('darky.season', str(season.get('season_number', 0)))
            list_items.append(li)
        self.panel_items = list_items
        ctl = self.getControl(300)
        ctl.reset()
        if list_items:
            ctl.addItems(list_items)
        else:
            self.getControl(31).setLabel('TMDb no ofrece temporadas para esta serie.')

    def _show_episodes(self, season_number):
        try:
            data = tmdb.season(self.ident, season_number)
            episodes = data.get('episodes', [])
            list_items = []
            for ep in episodes:
                episode_number = int(ep.get('episode_number', 0) or 0)
                title = ep.get('name') or 'Episodio'
                state = series_store.episode_state(self.ident, season_number, episode_number)
                if state.get('watched'):
                    # El color gold debe destacar claramente los episodios terminados.
                    label = '[COLOR gold]✓ VISTO  •  E%02d  •  %s[/COLOR]' % (episode_number, title)
                elif float(state.get('position') or 0) > 0:
                    current = series_store.time_label(state.get('position'))
                    duration = series_store.time_label(state.get('duration'))
                    label = '▶ EN CURSO %s / %s  •  E%02d  •  %s' % (current, duration, episode_number, title)
                else:
                    label = 'E%02d  •  %s' % (episode_number, title)
                li = xbmcgui.ListItem(label=label)
                still = tmdb.image(ep.get('still_path'), 'w500')
                li.setArt({'thumb': still, 'icon': still})
                li.setProperty('darky.panel_type', 'episode')
                li.setProperty('darky.episode', str(ep.get('episode_number', 0)))
                li.setProperty('darky.season', str(season_number))
                li.setProperty('darky.overview', ep.get('overview') or '')
                li.setProperty('darky.episode_title', ep.get('name') or '')
                li.setProperty('darky.episode_original_title', ep.get('original_name') or '')
                list_items.append(li)
            self.panel_mode = 'episodes'
            self.getControl(30).setLabel('EPISODIOS  •  TEMPORADA %s' % season_number)
            self.getControl(31).setLabel('Selecciona un episodio para buscar fuentes.')
            self.panel_items = list_items
            ctl = self.getControl(300)
            ctl.reset()
            ctl.addItems(list_items)
        except Exception as exc:
            xbmcgui.Dialog().ok('Darky', str(exc))

    def _panel_click(self):
        try:
            selected = self.getControl(300).getSelectedItem()
            if not selected:
                return
            panel_type = selected.getProperty('darky.panel_type')
            if panel_type == 'season':
                self._show_episodes(selected.getProperty('darky.season'))
            elif panel_type == 'episode':
                self._play_episode(selected)
        except Exception as exc:
            xbmcgui.Dialog().ok('Darky', str(exc))


def _next_episode_data(show_data, season_number, episode_number):
    """Devuelve el siguiente episodio de la misma temporada si TMDb lo confirma."""
    try:
        show_id = (show_data or {}).get('id')
        sn = int(season_number)
        en = int(episode_number)
        # La consulta de temporada es la fuente más precisa y no depende de que
        # tmdb.details() haya incluido el array seasons en la ficha.
        if show_id:
            try:
                data = tmdb.season(show_id, sn)
                episodes = sorted(
                    data.get('episodes') or [],
                    key=lambda ep: int(ep.get('episode_number') or 0)
                )
                current_meta = next(
                    (ep for ep in episodes if int(ep.get('episode_number') or 0) == en), {}
                )
                next_meta = next(
                    (ep for ep in episodes if int(ep.get('episode_number') or 0) > en), None
                )
                # Guardar también los metadatos del episodio actual aunque sea el
                # último de la temporada: su runtime sirve para distinguir un
                # capítulo real de clips de error/descarga de pocos segundos.
                _UPNEXT_EPISODE_CACHE[(str(show_id), sn, en)] = {
                    'current': current_meta,
                    'next': next_meta or {},
                }
                if next_meta:
                    return sn, int(next_meta.get('episode_number') or en + 1)
                if episodes:
                    xbmc.log('[Darky] TMDb confirma que T%02d E%02d es el último episodio de la temporada.' % (sn, en), xbmc.LOGINFO)
                    return None
            except Exception as exc:
                xbmc.log('[Darky] No se pudo consultar la temporada en TMDb: %s' % exc, xbmc.LOGWARNING)

        # Respaldo sin red si los detalles de la serie incluyen episode_count.
        for item in (show_data or {}).get('seasons') or []:
            if int(item.get('season_number') or 0) == sn:
                count = int(item.get('episode_count') or 0)
                if count > en:
                    return sn, en + 1
                if count > 0:
                    xbmc.log('[Darky] No hay otro episodio en la temporada %02d.' % sn, xbmc.LOGINFO)
                return None
        xbmc.log('[Darky] TMDb no facilitó datos para localizar el siguiente episodio T%02d E%02d.' % (sn, en), xbmc.LOGWARNING)
        return None
    except Exception as exc:
        xbmc.log('[Darky] Error calculando el siguiente episodio: %s' % exc, xbmc.LOGWARNING)
        return None


def _expected_episode_runtime_seconds(tmdb_id, season_number, episode_number, show_data=None):
    """Obtiene la duración oficial del episodio, en segundos, desde TMDb."""
    key = (str(tmdb_id), int(season_number), int(episode_number))
    episode_meta = (_UPNEXT_EPISODE_CACHE.get(key) or {}).get('current') or {}
    runtime = episode_meta.get('runtime')
    if not runtime:
        try:
            season_data = tmdb.season(tmdb_id, season_number)
            episode_meta = next(
                (ep for ep in (season_data.get('episodes') or [])
                 if int(ep.get('episode_number') or 0) == int(episode_number)), {}
            )
            cached = _UPNEXT_EPISODE_CACHE.get(key) or {}
            cached['current'] = episode_meta
            cached.setdefault('next', {})
            _UPNEXT_EPISODE_CACHE[key] = cached
            runtime = episode_meta.get('runtime')
        except Exception as exc:
            xbmc.log('[Darky] No se pudo obtener el runtime del episodio desde TMDb: %s' % exc, xbmc.LOGDEBUG)
    try:
        runtime = float(runtime or 0)
        if runtime > 0:
            return runtime * 60.0  # TMDb expresa el runtime de episodios en minutos.
    except (TypeError, ValueError):
        pass

    # Respaldo: runtime habitual de la serie cuando TMDb no informa el episodio.
    values = (show_data or {}).get('episode_run_time') or []
    if isinstance(values, (int, float, str)):
        values = [values]
    for value in values:
        try:
            runtime = float(value or 0)
            if runtime > 0:
                return runtime * 60.0
        except (TypeError, ValueError):
            continue
    return 0.0


def _player_time_seconds(value):
    """Convierte un InfoLabel Kodi (HH:MM:SS o MM:SS) a segundos."""
    try:
        if value is None:
            return 0.0
        text = str(value).strip()
        if not text:
            return 0.0
        parts = [float(part) for part in text.split(':')]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        return float(text)
    except (TypeError, ValueError):
        return 0.0


def _upnext_episode_item(ep_data, show_data, tmdb_id, season, episode, fallback_title):
    """Forma el objeto obligatorio que espera el servicio Up Next."""
    ep_data = ep_data or {}
    show_data = show_data or {}
    show_title = show_data.get('name') or show_data.get('title') or 'Serie'
    poster = tmdb.image(show_data.get('poster_path'), 'w500')
    fanart = tmdb.image(show_data.get('backdrop_path'), 'w1280')
    still = tmdb.image(ep_data.get('still_path'), 'w500') or poster
    runtime = ep_data.get('runtime')
    try:
        runtime = int(runtime) * 60 if runtime else None
    except (TypeError, ValueError):
        runtime = None
    try:
        rating = float(ep_data.get('vote_average') or 0)
    except (TypeError, ValueError):
        rating = 0
    state = series_store.episode_state(tmdb_id, season, episode)
    return {
        'episodeid': str(ep_data.get('id') or '%s-S%02dE%02d' % (tmdb_id, int(season), int(episode))),
        'tvshowid': str(tmdb_id),
        'title': ep_data.get('name') or fallback_title or 'Episodio %02d' % int(episode),
        'art': {
            'thumb': still or '',
            'tvshow.clearart': '',
            'tvshow.clearlogo': '',
            'tvshow.fanart': fanart or '',
            'tvshow.landscape': fanart or '',
            'tvshow.poster': poster or '',
        },
        'season': int(season),
        'episode': int(episode),
        'showtitle': show_title,
        'plot': ep_data.get('overview') or '',
        'playcount': 1 if state.get('watched') else 0,
        'rating': rating,
        'firstaired': ep_data.get('air_date') or '',
        **({'runtime': runtime} if runtime else {}),
    }


def _send_upnext_signal(player, duration):
    """Notifica Up Next con el mismo offset en que DARKY marca el episodio visto."""
    context = getattr(player, 'upnext_context', None)
    if (not context or getattr(player, 'upnext_sent', False) or
            getattr(player, 'upnext_attempted', False) or
            getattr(player, 'upnext_sending', False)):
        return False
    player.upnext_sending = True
    try:
        try:
            upnext_addon = xbmcaddon.Addon('service.upnext')
            autoplay_mode = str(upnext_addon.getSetting('autoPlayMode') or '').strip()
            xbmc.log('[Darky] Up Next autoPlayMode=%s (0=Play next automático).' % autoplay_mode, xbmc.LOGINFO)
        except Exception as setting_exc:
            xbmc.log('[Darky] No se pudo leer autoPlayMode de Up Next: %s' % setting_exc, xbmc.LOGDEBUG)
        if not xbmc.getCondVisibility('System.HasAddon(service.upnext)'):
            global _UPNEXT_MISSING_LOGGED
            if not _UPNEXT_MISSING_LOGGED:
                xbmc.log('[Darky] Up Next no está instalado; no se puede enviar upnext_data.', xbmc.LOGWARNING)
                _UPNEXT_MISSING_LOGGED = True
            return False
        duration = float(duration or 0)
        if duration <= 0:
            return False
        expected_runtime = float(getattr(player, 'expected_runtime_seconds', 0) or 0)
        if not _is_real_media_duration(duration, expected_runtime, 'tv'):
            if not getattr(player, 'upnext_invalid_duration_logged', False):
                xbmc.log('[Darky] Up Next omitido: el vídeo es demasiado corto para ser un episodio real (duración=%s, runtime TMDb=%s).' %
                         (int(duration), int(expected_runtime)), xbmc.LOGINFO)
                player.upnext_invalid_duration_logged = True
            return False
        player.upnext_invalid_duration_logged = False

        tmdb_id = context['tmdb_id']
        season = int(context['season'])
        episode = int(context['episode'])
        next_season = int(context['next_season'])
        next_episode = int(context['next_episode'])
        show_data = context.get('show_data') or {}
        episode_meta = _UPNEXT_EPISODE_CACHE.get((str(tmdb_id), season, episode), {})
        current_data = episode_meta.get('current') or {}
        next_data = episode_meta.get('next') or {}
        show_title = show_data.get('name') or show_data.get('title') or 'Serie'

        play_params = urllib.parse.urlencode({
            'mode': 'upnext_play',
            'tmdb_id': str(tmdb_id),
            'imdb_id': context.get('imdb_id') or '',
            'season': str(next_season),
            'episode': str(next_episode),
        })
        play_url = 'plugin://plugin.video.darky/?' + play_params
        # Tiempo de aviso de Up Next según duración del capítulo.
        duration_seconds = max(0.0, float(duration or 0))

        if duration_seconds < 600:
            notice_seconds = 25       # Menos de 10 minutos

        elif duration_seconds <= 1200:
            notice_seconds = 50       # De 10 a 20 minutos

        elif duration_seconds <= 2400:
            notice_seconds = 150       # De 20 a 40 minutos

        elif duration_seconds <= 3600:
            notice_seconds = 200      # De 40 a 60 minutos

        else:
            notice_seconds = 300      # Más de 60 minutos

        # Posición absoluta donde debe aparecer el aviso.
        notification_offset = max(
            1,
            int(round(duration_seconds - notice_seconds))
        )

        xbmc.log(
            '[Darky] Up Next: aviso %s segundos antes.' % notice_seconds,
            xbmc.LOGINFO
        )

        data = {
            'current_episode': _upnext_episode_item(
                current_data, show_data, tmdb_id, season, episode,
                'Episodio %02d' % episode
            ),
            'next_episode': _upnext_episode_item(
                next_data, show_data, tmdb_id, next_season, next_episode,
                'Episodio %02d' % next_episode
            ),
            'play_url': play_url,
            'notification_offset': notification_offset,
        }
        encoded = base64.b64encode(
            json.dumps(data, ensure_ascii=False).encode('utf-8')
        ).decode('ascii')
        request = {
            'jsonrpc': '2.0',
            'method': 'JSONRPC.NotifyAll',
            'params': {
                'sender': 'plugin.video.darky.SIGNAL',
                'message': 'upnext_data',
                'data': [encoded],
            },
            'id': 0,
        }
        player.upnext_attempted = True
        response_text = xbmc.executeJSONRPC(json.dumps(request))
        response = json.loads(response_text or '{}')
        if not response.get('error'):
            player.upnext_sent = True
            # El texto visible lo traduce Up Next según el idioma de Kodi.
            # Leemos la cadena para dejar constancia de la localización efectiva.
            try:
                upnext_addon = xbmcaddon.Addon('service.upnext')
                localized_label = upnext_addon.getLocalizedString(30037)
                xbmc.log('[Darky] Idioma visible de Up Next (cadena 30037): %s' % localized_label, xbmc.LOGINFO)
            except Exception as lang_exc:
                xbmc.log('[Darky] No se pudo comprobar la traducción de Up Next: %s' % lang_exc, xbmc.LOGDEBUG)
            xbmc.log('[Darky] upnext_data enviado: T%02d E%02d -> T%02d E%02d; aviso al 95%% del vídeo (quedará el 5%%).' %
                     (season, episode, next_season, next_episode), xbmc.LOGINFO)
            return True
        xbmc.log('[Darky] Up Next no confirmó el evento (no se reintentará para evitar avisos duplicados): %s' % response, xbmc.LOGWARNING)
    except Exception as exc:
        xbmc.log('[Darky] Error enviando upnext_data: %s' % exc, xbmc.LOGERROR)
    finally:
        player.upnext_sending = False
    return False


class _DarkyPlaybackPlayer(xbmc.Player):
    """Player de Kodi que informa si el capitulo termino o se detuvo manualmente."""
    def __init__(self):
        xbmc.Player.__init__(self)
        self.playback_ended = False
        self.playback_stopped = False
        self.playback_error = False
        self.playback_started = False
        self.upnext_context = None
        self.upnext_sent = False
        self.upnext_attempted = False
        self.upnext_sending = False
        self.upnext_invalid_duration_logged = False
        self.expected_runtime_seconds = 0.0

    def reset_events(self):
        self.playback_ended = False
        self.playback_stopped = False
        self.playback_error = False
        self.playback_started = False
        self.upnext_context = None
        self.upnext_sent = False
        self.upnext_attempted = False
        self.upnext_sending = False
        self.upnext_invalid_duration_logged = False
        self.expected_runtime_seconds = 0.0

    def onPlayBackStarted(self):
        self.playback_started = True

    def onAVStarted(self):
        self.playback_started = True
        try:
            if self.upnext_context and not self.upnext_attempted:
                _send_upnext_signal(self, self.getTotalTime())
        except Exception as exc:
            xbmc.log('[Darky] onAVStarted Up Next: %s' % exc, xbmc.LOGWARNING)

    def onPlayBackEnded(self):
        self.playback_ended = True

    def onPlayBackStopped(self):
        self.playback_stopped = True

    def onPlayBackError(self):
        self.playback_error = True
        xbmc.log('[Darky] Kodi notificó un error de reproducción.', xbmc.LOGWARNING)


def _wait_for_upnext_ack(player):
    """Espera a que termine el clip interno que confirma el callback de Up Next.

    Kodi puede mantener la transición de vídeo activa después de que el callback
    haya escrito la petición. Si se abre Dialog().select durante esa transición,
    algunos skins/versiones de Kodi cierran el selector al finalizar el clip.
    Esperamos a detectar y terminar upnext_ack.mp4 antes de presentar las fuentes.
    """
    ack_name = 'upnext_ack.mp4'

    def _is_ack_playing():
        try:
            if not _is_kodi_video_playing(player):
                return False
            current = str(player.getPlayingFile() or '').split('|', 1)[0]
            current = current.replace('\\', '/')
            return current.rsplit('/', 1)[-1].lower() == ack_name
        except Exception:
            return False

    seen = False
    # El callback deja primero la petición y después llama a setResolvedUrl;
    # esperamos brevemente a que Kodi comience el recurso interno.
    for _ in range(35):
        if _is_ack_playing():
            seen = True
            break
        xbmc.sleep(100)

    if seen:
        xbmc.log('[Darky] Up Next: acuse interno iniciado; esperando a que termine antes de mostrar fuentes.', xbmc.LOGINFO)
        for _ in range(60):
            if not _is_ack_playing():
                break
            xbmc.sleep(100)
    else:
        # Si Kodi ya lo terminó antes de que el monitor pudiera detectarlo,
        # deja pasar el margen de la transición para evitar cerrar el diálogo.
        xbmc.sleep(1100)
        xbmc.log('[Darky] Up Next: el acuse interno ya había terminado o no se pudo detectar; continúa el selector.', xbmc.LOGDEBUG)


def _is_real_media_duration(duration, expected_runtime, kind):
    """Rechaza vídeos auxiliares de error/descarga que duran unos segundos."""
    try:
        actual = max(0.0, float(duration or 0))
        expected = max(0.0, float(expected_runtime or 0))
    except (TypeError, ValueError):
        return False
    if actual <= 0:
        return False
    if expected > 0:
        # Admitir diferencias de montaje entre el runtime TMDb y el archivo,
        # pero nunca un clip de 30 segundos frente a un capítulo/película real.
        minimum = max(90.0, expected * 0.50)
    else:
        # Respaldo cuando TMDb no informa duración: episodios >=5 min,
        # películas >=15 min. Los mensajes de Debrid suelen durar ~30 s.
        minimum = 300.0 if kind == 'tv' else 900.0
    return actual >= minimum


def _has_reached_credits(current, duration, expected_runtime, kind):
    """Solo acepta la franja de créditos de un archivo con duración plausible."""
    if not _is_real_media_duration(duration, expected_runtime, kind):
        return False
    try:
        current = max(0.0, float(current or 0))
        duration = max(0.0, float(duration or 0))
    except (TypeError, ValueError):
        return False
    return current > 0 and current >= max(0.0, duration - _movie_credits_window(duration))


def _movie_credits_window(duration):
    """Estimación conservadora de la franja final donde suelen aparecer créditos.

    Kodi no expone una marca universal de inicio de créditos para todos los
    proveedores; se usa el tramo final del archivo como aproximación.
    """
    try:
        duration = max(0.0, float(duration or 0))
    except (TypeError, ValueError):
        return 0.0
    if duration <= 0:
        return 0.0
    return min(300.0, max(90.0, duration * 0.08))

def _is_kodi_video_playing(player=None):
    """Comprueba si Kodi sigue reproduciendo vídeo, aunque Player no lo detecte."""
    try:
        if player is not None and player.isPlayingVideo():
            return True
    except Exception:
        pass

    try:
        return bool(xbmc.getCondVisibility('Player.HasVideo'))
    except Exception:
        return False

def _ensure_fullscreen_video(player=None):
    """Abre y confirma la ventana de vídeo a pantalla completa."""
    try:
        player = player or xbmc.Player()
        if not _is_kodi_video_playing(player):
            return False

        # No usamos Action(FullScreen): es una acción de alternancia y, si Kodi
        # tarda en cambiar de ventana, repetirla podría devolver el vídeo al modo
        # ventana. ActivateWindow solicita directamente la ventana correcta.
        if xbmcgui.getCurrentWindowId() == 12005:
            return True

        xbmc.executebuiltin('ActivateWindow(fullscreenvideo)')
        for _ in range(12):
            xbmc.sleep(100)
            if xbmcgui.getCurrentWindowId() == 12005:
                return True

        # Devolver False permite que el monitor vuelva a intentarlo mientras el
        # vídeo siga activo, en lugar de dar por buena una transición fallida.
        return xbmcgui.getCurrentWindowId() == 12005
    except Exception as exc:
        xbmc.log('[Darky] No se pudo confirmar pantalla completa: %s' % exc, xbmc.LOGDEBUG)
        return False


def open_home():
    monitor = xbmc.Monitor()
    player = _DarkyPlaybackPlayer()
    home_win = xbmcgui.Window(10000)
    saved_state = None
    queued_pending = None
    window = None
    darkflix_recovery_offered = False

    def _is_darkflix_source(source_item):
        return isinstance(source_item, dict) and (
            source_item.get('source') == 'vaqueri' or source_item.get('type') == 'vaqueri'
        )

    def _reopen_darkflix_inventory(pending_request, return_state, reason):
        """Reabre el selector con la misma lista si DARKFLIX no entrega vídeo real."""
        nonlocal queued_pending, darkflix_recovery_offered
        darkflix_recovery_offered = True
        if not pending_request:
            return False
        failed_item = pending_request[0]
        context = failed_item.get('_darky_source_context') or {}
        inventory = context.get('results') or []
        if not inventory:
            xbmc.log('[Darky][DARKFLIX] No hay inventario conservado para recuperar las fuentes (%s).' % reason, xbmc.LOGWARNING)
            return False
        try:
            failed_index = int(context.get('index', -1))
        except Exception:
            failed_index = -1
        darkflix_indices = [idx for idx, source_item in enumerate(inventory)
                            if _is_darkflix_source(source_item)]
        later_darkflix = [idx for idx in darkflix_indices if idx > failed_index]
        preferred_index = later_darkflix[0] if later_darkflix else failed_index
        xbmc.log('[Darky][DARKFLIX] Recuperando la lista original (%d fuentes, %d DARKFLIX) tras fallo %s.' %
                 (len(inventory), len(darkflix_indices), reason), xbmc.LOGINFO)
        try:
            selected_item = sources.choose_from_results(inventory, preselect=preferred_index)
        except Exception as exc:
            xbmc.log('[Darky][DARKFLIX] No se pudo reabrir el selector conservado: %s' % exc, xbmc.LOGWARNING)
            return False
        if not selected_item:
            xbmc.log('[Darky][DARKFLIX] El usuario cerró el selector recuperado.', xbmc.LOGINFO)
            return False
        queued_pending = (selected_item,) + tuple(pending_request[1:])
        window.pending_return_state = return_state
        xbmc.log('[Darky][DARKFLIX] Inventario restaurado; se continúa con la fuente elegida sin repetir la búsqueda.', xbmc.LOGINFO)
        return True

    while not monitor.abortRequested():
        home_win.clearProperty('darky.elementum_launching')
        if window is None:
            xbmc.log('[Darky] Creando ventana principal XML no modal', xbmc.LOGDEBUG)
            window = DarkyHome('darky-home.xml', ADDON_PATH, 'Default', '1080i')
            window.pending_play = None
            if saved_state:
                window.initial_state = saved_state
                saved_state = None
            window.show()

        if queued_pending:
            pending = queued_pending
            queued_pending = None
            window.pending_return_state = saved_state or getattr(window, 'pending_return_state', None)
        else:
            # La misma ventana normal permanece viva durante toda la sesión.
            # La ficha es modal y se cierra al elegir fuente; la ventana principal
            # queda debajo de VideoFullScreen y no se reconstruye al terminar.
            pending = None
            while not monitor.abortRequested() and not window._darky_closed:
                pending = getattr(window, 'pending_play', None)
                if pending:
                    break
                xbmc.sleep(100)
        tracking_episode = False
        tracking_movie = False
        start_over_playback = False
        resume_position = 0
        show_data = None
        next_pending = None
        following_episode = None
        next_episode_imdb = ''
        play_request_ok = False
        playback_started = False
        expected_runtime_seconds = 0.0
        media_kind = 'movie'
        media_duration_valid = False
        media_registered = False
        start_over_applied = False
        darkflix_recovery_offered = False

        if pending:
            item, kind, tmdb_id, season, episode, seed, panel_mode, show_data, start_over_playback = pending
            # Priorizar la captura hecha desde DarkyDetail antes de cerrar las
            # ventanas: preserva el panel exacto y el cartel enfocado.
            saved_state = getattr(window, 'pending_return_state', None)
            if not saved_state:
                detail_state = {
                    'kind': kind,
                    'ident': tmdb_id,
                    'seed': seed,
                    'season': season,
                    'episode': episode,
                    'panel_mode': panel_mode,
                }
                saved_state = window.capture_state(detail_state)
            # Consumir la petición: si Up Next lanza otro episodio, no debe
            # quedar pendiente la fuente anterior en la misma instancia.
            window.pending_play = None

        # Mantener viva la ventana principal: al ser WindowXML normal, Kodi
        # abrirá VideoFullScreen por delante sin sacar al usuario de DARKY.
        if pending:
            xbmc.sleep(150)
            # No detener un vídeo ajeno: la reproducción elegida acaba de iniciarse.
            if player.isPlaying():
                player.stop()
                xbmc.sleep(150)
            item, kind, tmdb_id, season, episode, _, _, show_data, start_over_playback = pending
            player.reset_events()
            tracking_episode = bool(kind == 'tv' and season is not None and episode is not None and show_data)
            tracking_movie = bool(kind == 'movie')
            xbmc.log('[Darky] Seguimiento de reproducción: kind=%s season=%s episode=%s show_data=%s tracking_episode=%s' %
                     (kind, season, episode, bool(show_data), tracking_episode), xbmc.LOGINFO)
            if tracking_episode:
                media_kind = 'tv'
                resume_position = 0 if start_over_playback else series_store.position(tmdb_id, season, episode)
                following_episode = _next_episode_data(show_data, season, episode)
                expected_runtime_seconds = _expected_episode_runtime_seconds(
                    tmdb_id, season, episode, show_data
                )
                if following_episode:
                    xbmc.log('[Darky] Siguiente episodio disponible: T%02d E%02d.' % following_episode, xbmc.LOGINFO)
                else:
                    xbmc.log('[Darky] No hay otro episodio en esta temporada.', xbmc.LOGINFO)
                external = (show_data or {}).get('external_ids') or {}
                next_episode_imdb = (external.get('imdb_id') or '').strip()
                home_win.clearProperty('darky.upnext.play_request')
                if following_episode:
                    player.upnext_context = {
                        'tmdb_id': str(tmdb_id),
                        'season': int(season),
                        'episode': int(episode),
                        'next_season': int(following_episode[0]),
                        'next_episode': int(following_episode[1]),
                        'imdb_id': next_episode_imdb,
                        'show_data': show_data,
                    }
                    player.upnext_sent = False
                if not next_episode_imdb:
                    try:
                        details = tmdb.details('tv', tmdb_id)
                        next_episode_imdb = ((details.get('external_ids') or {}).get('imdb_id') or '').strip()
                        if next_episode_imdb:
                            show_data = details
                    except Exception as exc:
                        xbmc.log('[Darky] No se pudo recuperar el IMDb de la serie: %s' % exc, xbmc.LOGWARNING)
                if player.upnext_context:
                    player.upnext_context['imdb_id'] = next_episode_imdb
                    player.upnext_context['show_data'] = show_data
            elif tracking_movie:
                media_kind = 'movie'
                resume_position = 0 if start_over_playback else movie_progress.position(tmdb_id)
                try:
                    expected_runtime_seconds = float((show_data or {}).get('runtime') or 0) * 60.0
                except (TypeError, ValueError):
                    expected_runtime_seconds = 0.0
            player.expected_runtime_seconds = expected_runtime_seconds
            player.expected_media_kind = media_kind
            xbmc.log('[Darky] Validación de reproducción: tipo=%s runtime_TMDb=%s segundos.' %
                     (media_kind, int(expected_runtime_seconds or 0)), xbmc.LOGDEBUG)
            play_request_ok = bool(sources.play(item, kind, tmdb_id, player=player))
            xbmc.log('[Darky] Solicitud de reproducción: proveedor=%s aceptada=%s.' %
                     (item.get('source') or item.get('type') or item.get('provider') or 'desconocido',
                      play_request_ok), xbmc.LOGINFO)

        # Esperar solo cuando el reproductor aceptó la solicitud. Los errores
        # inmediatos del resolver (por ejemplo HTTP 404 en DARKFLIX) no deben
        # dejar al usuario esperando el timeout completo.
        # Si Elementum cierra su diálogo de progreso antes de iniciar vídeo, salimos
        # de la espera de inmediato para volver sin retraso al punto exacto.
        if home_win.getProperty('darky.elementum_launching') == 'true' or (pending and play_request_ok):
            is_elem = home_win.getProperty('darky.elementum_launching') == 'true'
            home_win.clearProperty('darky.elementum_launching')
            max_wait = 30000
            waited = 0
            dialog_seen = False
            while (not _is_kodi_video_playing(player) and not player.playback_error
                   and waited < max_wait and not monitor.abortRequested()):
                if _has_active_dialog():
                    dialog_seen = True
                elif dialog_seen and waited >= 1500:
                    # El diálogo de carga/Elementum se cerró (cancelado o fallido)
                    xbmc.sleep(300)
                    if not _is_kodi_video_playing(player) and not _has_active_dialog():
                        xbmc.log('[Darky] Carga/Elementum cancelado por el usuario; restaurando vista.', xbmc.LOGDEBUG)
                        break
                xbmc.sleep(250)
                waited += 250

            elementum_timed_out = bool(
                is_elem and waited >= max_wait and
                not _is_kodi_video_playing(player) and not player.playback_error
            )
            if elementum_timed_out:
                xbmc.log('[Darky][Elementum] No comenzó la descarga/reproducción en 30 segundos; cerrando la espera y volviendo a las fuentes.', xbmc.LOGWARNING)
                for dialog_name in ('progressdialog', 'busydialog'):
                    try:
                        xbmc.executebuiltin('Dialog.Close(%s,true)' % dialog_name)
                    except Exception:
                        pass
                xbmc.sleep(300)
            if is_elem:
                try:
                    sources.restore_elementum_resolve_timeout()
                except Exception as exc:
                    xbmc.log('[Darky][Elementum] No se pudo restaurar el timeout al salir de la espera: %s' % exc, xbmc.LOGWARNING)

        playback_started = bool(player.playback_started or _is_kodi_video_playing(player))

        # Si DARKFLIX no inicia vídeo (error inmediato del resolver o carga fallida),
        # recuperar el selector completo desde el inventario de la fuente elegida.
        if (pending and not _is_kodi_video_playing(player) and
                (not playback_started or player.playback_error or player.playback_stopped) and
                _is_darkflix_source(item)):
            if _reopen_darkflix_inventory(pending, saved_state, 'antes de iniciar vídeo'):
                continue

        # Mantener el addon cerrado mientras exista reproducción, tanto si Kodi
        # ya identifica vídeo como si el stream está inicializando audio/vídeo.
        if _is_kodi_video_playing(player):
            tracking_media = tracking_episode or tracking_movie
            # No registrar la serie/película, borrar una reanudación ni guardar
            # progreso hasta confirmar que el archivo tiene duración de contenido.
            last_position = 0.0
            last_duration = 0.0
            last_saved = 0.0
            resume_applied = False
            movie_reached_credits = False
            episode_finished = False
            episode_marked_watched = False
            fullscreen_forced = False
            if _is_kodi_video_playing(player):
                fullscreen_forced = _ensure_fullscreen_video(player)
            while _is_kodi_video_playing(player) and not monitor.abortRequested():
                if tracking_media:
                    try:
                        current = float(player.getTime() or 0)
                        duration = float(player.getTotalTime() or 0)
                        if duration <= 0:
                            duration = _player_time_seconds(xbmc.getInfoLabel('Player.Duration')) or last_duration
                        if current <= 0:
                            current = _player_time_seconds(xbmc.getInfoLabel('Player.Time'))
                        if duration > 0:
                            last_duration = duration
                        if current > 0:
                            last_position = current
                        duration_is_real = _is_real_media_duration(
                            duration, expected_runtime_seconds, media_kind
                        )
                        if duration_is_real:
                            if not media_duration_valid:
                                xbmc.log('[Darky] Duración validada como contenido real: %s segundos.' % int(duration), xbmc.LOGINFO)
                            media_duration_valid = True
                            if not media_registered:
                                if tracking_episode:
                                    series_store.ensure_show(show_data)
                                elif tracking_movie:
                                    movie_record = dict(show_data or {})
                                    movie_record['id'] = str(tmdb_id)
                                    movie_record.setdefault('title', movie_record.get('name') or 'Película')
                                    movie_progress.ensure_movie(movie_record)
                                    xbmc.log('[Darky] Película registrada en Seguimiento con ID TMDb %s.' % tmdb_id, xbmc.LOGINFO)
                                media_registered = True
                            if not start_over_applied:
                                if start_over_playback:
                                    if tracking_episode:
                                        series_store.clear_progress(tmdb_id, season, episode)
                                    elif tracking_movie:
                                        movie_progress.clear_progress(tmdb_id)
                                start_over_applied = True
                        if tracking_episode and following_episode and not player.upnext_attempted and duration_is_real:
                            _send_upnext_signal(player, duration)

                        # Mismo criterio de marcado de DARKY 1.3.5:
                        # visto al entrar en la franja final estimada de créditos
                        # (8% del vídeo, mínimo 90 s, máximo 300 s).
                        credits_window = _movie_credits_window(duration)
                        if tracking_episode and duration_is_real and current > 0:
                            near_end = current >= max(0.0, duration - credits_window)
                            if near_end and not episode_marked_watched:
                                series_store.mark_watched(tmdb_id, season, episode, duration)
                                episode_marked_watched = bool(
                                    series_store.episode_state(tmdb_id, season, episode).get('watched')
                                )
                                if episode_marked_watched:
                                    xbmc.log('[Darky] Episodio marcado como visto al comenzar los creditos (criterio 1.3.5).', xbmc.LOGINFO)
                                else:
                                    xbmc.log('[Darky] Se intentó marcar el episodio, pero el estado visto no quedó guardado.', xbmc.LOGWARNING)
                        elif tracking_movie and duration_is_real and not movie_reached_credits and current > 0:
                            # Una pelicula solo permanece en Seguimiento si se abandona antes de creditos.
                            if current >= max(0.0, duration - credits_window):
                                movie_reached_credits = True
                                movie_progress.clear_progress(tmdb_id)
                                xbmc.log('[Darky] Pelicula retirada de Seguimiento al llegar a los creditos.', xbmc.LOGDEBUG)

                        # Reanuda el episodio en la posicion donde se abandono, tambien con Elementum.
                        if media_duration_valid and not resume_applied and resume_position > 3 and duration > 5:
                            target = min(float(resume_position), max(0.0, duration - 5.0))
                            if target > 3:
                                player.seekTime(target)
                                last_position = target
                            resume_applied = True

                        # Persistencia frecuente para no perder la posicion si se cierra Kodi.
                        now = time.time()
                        if media_duration_valid and current > 0 and now - last_saved >= 5.0:
                            if tracking_episode:
                                series_store.save_progress(tmdb_id, season, episode, current, duration)
                            elif not movie_reached_credits:
                                movie_progress.save_progress(tmdb_id, current, duration)
                            last_saved = now
                    except Exception as exc:
                        xbmc.log('[Darky] No se pudo guardar el progreso del episodio: %s' % exc, xbmc.LOGDEBUG)

                if _is_kodi_video_playing(player) and not fullscreen_forced:
                    fullscreen_forced = _ensure_fullscreen_video(player)
                xbmc.sleep(500)

            home_win.clearProperty('darky.elementum_launching')
            if tracking_media:
                # Revalidar la duración final para episodios y películas, incluso
                # si Kodi cerró el stream entre dos ciclos del monitor.
                media_duration_valid = bool(
                    media_duration_valid or _is_real_media_duration(
                        last_duration, expected_runtime_seconds, media_kind
                    )
                )
            if tracking_episode:
                try:
                    # Parar antes de la franja de créditos NO marca como visto.
                    credits_reached_at_close = bool(
                        media_duration_valid and _has_reached_credits(
                            last_position, last_duration, expected_runtime_seconds, media_kind
                        )
                    )
                    if credits_reached_at_close and not episode_marked_watched:
                        series_store.mark_watched(tmdb_id, season, episode, last_duration)
                        episode_marked_watched = bool(
                            series_store.episode_state(tmdb_id, season, episode).get('watched')
                        )
                        if episode_marked_watched:
                            xbmc.log('[Darky] Episodio validado como visto al cerrar en la franja de créditos de 1.3.5.', xbmc.LOGINFO)

                    # Reproducir hasta el final natural siempre cuenta como visto,
                    # igual que hacía 1.3.5. Si el usuario pulsa Stop antes de la
                    # franja de créditos, NO se marca ni se pregunta por otro.
                    if (player.playback_ended and media_duration_valid and
                            credits_reached_at_close and not episode_marked_watched):
                        series_store.mark_watched(tmdb_id, season, episode, last_duration)
                        episode_marked_watched = bool(
                            series_store.episode_state(tmdb_id, season, episode).get('watched')
                        )
                        xbmc.log('[Darky] Fin natural: marcado visto=%s.' % episode_marked_watched, xbmc.LOGINFO)

                    # La pregunta depende exclusivamente de que este episodio se
                    # haya marcado como visto durante esta reproducción, usando la
                    # misma franja de créditos de 1.3.5 o el fin natural del archivo.
                    # No exigimos playback_ended/playback_stopped: algunos proveedores
                    # cierran el stream sin entregar esos callbacks a xbmc.Player.
                    episode_finished = bool(episode_marked_watched)
                    if episode_finished:
                        xbmc.log('[Darky] Episodio marcado como visto en esta reproducción; se permite comprobar el siguiente.', xbmc.LOGINFO)
                    elif media_duration_valid and last_position > 0:
                        series_store.save_progress(tmdb_id, season, episode, last_position, last_duration)
                        xbmc.log('[Darky] Salida antes de ser visto: se conserva el progreso y no se pregunta por otro capítulo.', xbmc.LOGINFO)

                    if episode_finished and series_store.is_last_episode(tmdb_id, season, episode):
                        show_title = (show_data or {}).get('name') or (show_data or {}).get('title') or 'esta serie'
                        remove_show = xbmcgui.Dialog().yesno(
                            'Darky',
                            'No hay más capítulos para ver. ¿Quieres eliminar la serie?\n\n%s' % show_title,
                            nolabel='No', yeslabel='Sí'
                        )
                        if remove_show:
                            series_store.remove(tmdb_id)
                except Exception as exc:
                    episode_finished = False
                    xbmc.log('[Darky] Error cerrando el seguimiento de la serie: %s' % exc, xbmc.LOGERROR)
            elif tracking_movie:
                try:
                    if _has_reached_credits(
                            last_position, last_duration, expected_runtime_seconds, 'movie'):
                        movie_reached_credits = True
                    movie_finished = bool(
                        media_duration_valid and (
                            movie_reached_credits or
                            (player.playback_ended and _has_reached_credits(
                                last_position, last_duration, expected_runtime_seconds, media_kind
                            ))
                        )
                    )
                    if movie_finished:
                        # Película completada: eliminarla del fichero de Seguimiento.
                        removed = movie_progress.clear_progress(tmdb_id)
                        xbmc.log('[Darky] Película %s eliminada de Seguimiento (id=%s, registro=%s).' %
                                 (_title(show_data or {}), tmdb_id, removed), xbmc.LOGINFO)
                    elif media_duration_valid and last_position > 0:
                        movie_progress.save_progress(tmdb_id, last_position, last_duration)
                except Exception as exc:
                    xbmc.log('[Darky] Error guardando el progreso de la película: %s' % exc, xbmc.LOGERROR)
            watched_state_confirmed = False
            if tracking_episode and episode_marked_watched:
                try:
                    watched_state_confirmed = bool(
                        series_store.episode_state(tmdb_id, season, episode).get('watched')
                    )
                    xbmc.log('[Darky] Verificación persistente de visto: %s (TMDb %s T%02d E%02d).' %
                             (watched_state_confirmed, tmdb_id, int(season), int(episode)), xbmc.LOGINFO)
                except Exception as exc:
                    xbmc.log('[Darky] No se pudo verificar el estado watched antes del aviso: %s' % exc, xbmc.LOGERROR)
            episode_finished = bool(episode_marked_watched and watched_state_confirmed)

            # DARKFLIX puede llegar a abrir una pantalla/clip de error. Si Kodi
            # termina ese vídeo sin validar una duración real de película/episodio,
            # volver a mostrar las fuentes originales en vez de perderlas al regresar.
            darkflix_invalid_playback = bool(
                pending and _is_darkflix_source(item) and not media_duration_valid and
                (player.playback_error or
                 (not media_duration_valid and (player.playback_ended or
                  (last_duration > 0 and not _is_real_media_duration(
                      last_duration, expected_runtime_seconds, media_kind
                  )))))
            )
            if darkflix_invalid_playback and not darkflix_recovery_offered:
                if _reopen_darkflix_inventory(pending, saved_state, 'vídeo sin duración real'):
                    xbmc.sleep(300)
                    continue

            xbmc.log('[Darky] Resultado al cerrar episodio: tracking=%s finished=%s watched_flag=%s watched_storage=%s following=%s ended=%s stopped=%s' %
                     (tracking_episode, episode_finished if tracking_episode else False,
                      episode_marked_watched if tracking_episode else False,
                      watched_state_confirmed, following_episode,
                      player.playback_ended, player.playback_stopped), xbmc.LOGINFO)
            if tracking_episode and episode_finished and watched_state_confirmed and not following_episode:
                xbmc.log('[Darky] El episodio quedó visto, pero TMDb no informa otro capítulo en esta temporada; se vuelve a la pantalla anterior.', xbmc.LOGINFO)
            # Up Next ejecuta play_url tanto al pulsar "Watch now" como cuando
            # termina la cuenta atrás con autoPlayMode="Play next". Dar un breve
            # margen al callback para escribir su petición antes de restaurar DARKY.
            upnext_request = None
            # La orden del callback se guarda ANTES de que Up Next detenga el
            # episodio. Por eso, al salir manualmente, basta con leer la
            # propiedad: esperar 4 s aquí solo retrasaba cada Stop/Salir.
            upnext_raw = home_win.getProperty('darky.upnext.play_request')
            # Mantener una ventana de espera únicamente al terminar de forma
            # natural y si Up Next llegó a enviar su señal; nunca al Stop manual.
            if not upnext_raw and player.playback_ended and player.upnext_sent:
                for _upnext_wait in range(40):
                    upnext_raw = home_win.getProperty('darky.upnext.play_request')
                    if upnext_raw:
                        break
                    xbmc.sleep(100)
            if upnext_raw:
                home_win.clearProperty('darky.upnext.play_request')
                try:
                    upnext_request = json.loads(upnext_raw)
                except Exception as exc:
                    xbmc.log('[Darky] Petición Up Next no válida: %s' % exc, xbmc.LOGWARNING)
                    upnext_request = None

            if upnext_request:
                _wait_for_upnext_ack(player)

            request_matches = False
            if tracking_episode and upnext_request:
                try:
                    requested_tmdb = str(upnext_request.get('tmdb_id') or '')
                    requested_season = int(upnext_request.get('season') or 0)
                    requested_episode = int(upnext_request.get('episode') or 0)
                    expected_matches = (
                        not following_episode or
                        (requested_season, requested_episode) ==
                        (int(following_episode[0]), int(following_episode[1]))
                    )
                    valid_previous_episode_end = bool(
                        media_duration_valid and _has_reached_credits(
                            last_position, last_duration, expected_runtime_seconds, 'tv'
                        )
                    )
                    request_matches = bool(
                        requested_tmdb == str(tmdb_id) and
                        requested_season > 0 and requested_episode > 0 and
                        expected_matches and valid_previous_episode_end
                    )
                    xbmc.log('[Darky] Validación callback Up Next: tmdb=%s/%s S/E=%02d/%02d esperado=%s válido=%s.' %
                             (requested_tmdb, tmdb_id, requested_season, requested_episode,
                              following_episode, request_matches), xbmc.LOGINFO)
                except Exception as exc:
                    xbmc.log('[Darky] No se pudo validar la petición automática de Up Next: %s' % exc, xbmc.LOGWARNING)
                    request_matches = False

            if request_matches:
                # El callback solo lo envía Up Next cuando se ha aceptado la
                # acción predeterminada al acabar la cuenta atrás o al pulsar Sí.
                # Se asegura el marcado como visto antes de resolver las fuentes,
                # incluso si Player.Open/Stop cortó el último ciclo del monitor.
                if not episode_marked_watched:
                    series_store.mark_watched(tmdb_id, season, episode, last_duration)
                    episode_marked_watched = bool(
                        series_store.episode_state(tmdb_id, season, episode).get('watched')
                    )
                watched_state_confirmed = bool(
                    series_store.episode_state(tmdb_id, season, episode).get('watched')
                )
                if watched_state_confirmed:
                    requested_next_season = int(upnext_request.get('season') or 0)
                    requested_next_episode = int(upnext_request.get('episode') or 0)
                    xbmc.log('[Darky] Up Next aceptado automáticamente: abriendo fuentes T%02d E%02d.' %
                             (requested_next_season, requested_next_episode), xbmc.LOGINFO)
                    request_imdb = (upnext_request.get('imdb_id') or next_episode_imdb or '').strip()
                    if not request_imdb:
                        try:
                            details = tmdb.details('tv', tmdb_id)
                            request_imdb = ((details.get('external_ids') or {}).get('imdb_id') or '').strip()
                            if details:
                                show_data = details
                        except Exception as exc:
                            xbmc.log('[Darky] No se pudo resolver el IMDb al continuar desde Up Next: %s' % exc, xbmc.LOGWARNING)
                    if request_imdb:
                        chosen_next = sources.choose('tv', request_imdb, requested_next_season, requested_next_episode, info=show_data)
                        if chosen_next:
                            next_pending = (chosen_next, 'tv', tmdb_id, requested_next_season,
                                            requested_next_episode, None, 'episodes', show_data, True)
                        else:
                            xbmc.log('[Darky] El selector de fuentes del siguiente capítulo se canceló.', xbmc.LOGINFO)
                    else:
                        xbmcgui.Dialog().ok('Darky', 'No se pudo obtener el identificador IMDb de la serie para buscar el siguiente capítulo.')
                else:
                    xbmc.log('[Darky] Up Next aceptó la continuación, pero no se pudo guardar el episodio como visto.', xbmc.LOGERROR)
            elif tracking_episode and episode_finished and watched_state_confirmed and following_episode:
                if not player.upnext_sent:
                    # Respaldo solo cuando Up Next no recibió el evento.
                    next_season, next_episode = following_episode
                    show_title = (show_data or {}).get('name') or (show_data or {}).get('title') or 'la serie'
                    if _ask_next_episode(show_title, next_season, next_episode) and next_episode_imdb:
                        chosen_next = sources.choose('tv', next_episode_imdb, next_season, next_episode, info=show_data)
                        if chosen_next:
                            next_pending = (chosen_next, 'tv', tmdb_id, next_season,
                                            next_episode, None, 'episodes', show_data, True)
                else:
                    xbmc.log('[Darky] Up Next no envió callback; no se muestra diálogo duplicado de DARKY.', xbmc.LOGWARNING)
            if next_pending:
                queued_pending = next_pending
                window.pending_return_state = saved_state
            else:
                # Volver a abrir la ficha sobre la misma ventana principal, ya
                # con el vídeo cerrado. No se destruye ni se crea otra ventana.
                try:
                    window.pending_play = None
                    if saved_state:
                        window.restore_state(saved_state)
                    saved_state = None
                except Exception as exc:
                    xbmc.log('[Darky] No se pudo restaurar la ficha tras reproducir: %s' % exc, xbmc.LOGWARNING)
            xbmc.sleep(300)
            continue

        # Si se intentó reproducir algo pero falló o se canceló (incluyendo Elementum),
        # conservar la ventana y devolver al usuario a la ficha exacta.
        if pending:
            home_win.clearProperty('darky.elementum_launching')
            short_darkflix_failure = bool(
                _is_darkflix_source(item) and not media_duration_valid and
                (player.playback_error or
                 (not media_duration_valid and (player.playback_ended or
                  (player.playback_stopped and last_duration > 0 and
                   not _is_real_media_duration(last_duration, expected_runtime_seconds, media_kind)))))
            )
            if short_darkflix_failure and not darkflix_recovery_offered:
                if _reopen_darkflix_inventory(pending, saved_state, 'stream corto/error de Kodi'):
                    continue
            try:
                window.pending_play = None
                if saved_state:
                    window.restore_state(saved_state)
                saved_state = None
            except Exception as exc:
                xbmc.log('[Darky] No se pudo restaurar DARKY tras cancelar la fuente: %s' % exc, xbmc.LOGWARNING)
            continue

        # Si el usuario cerró DarkyHome manualmente (sin reproducir nada), salir del addon.
        break

    # El contenedor del plugin ya se cerró antes de abrir DarkyHome. No
    # ejecutar Action(Back) aquí: cerraría también la pantalla desde la que el
    # usuario abrió Darky y podría dejarlo en una navegación intermedia.
    home_win.clearProperty('darky.elementum_launching')
