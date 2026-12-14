# -*- coding: utf-8 -*-
"""Cliente TMDb para Darky. Compatible con Python 3.8 / Kodi 21."""
import copy
import json
import threading
import time
from collections import OrderedDict
import urllib.error
import urllib.parse
import urllib.request

import xbmcaddon

ADDON = xbmcaddon.Addon()
API = 'https://api.themoviedb.org/3'
IMAGE_BASE = 'https://image.tmdb.org/t/p/'
USER_AGENT = 'Kodi-Darky/0.5.31 (Kodi 21.3)'
# Clave API v3 integrada para que Darky funcione sin configuración manual.
TMDB_API_KEY = 'b70756b7083d9ee60f849d82d94a0d80'
_OVERVIEW_CACHE = {}
_SEASON_CACHE = {}
_EPISODE_TITLE_CACHE = {}
_MOVIE_RUNTIME_CACHE = {}
_RESPONSE_CACHE = OrderedDict()
_RESPONSE_CACHE_LOCK = threading.RLock()
_RESPONSE_CACHE_LIMIT = 128


class TmdbError(Exception):
    pass


def _credentials():
    """Credencial v3 incluida en Darky; no requiere introducir una clave propia."""
    return {'api_key': TMDB_API_KEY}, {}


def _response_ttl(path):
    """Caducidad breve para catálogos y más larga para metadatos estables."""
    value = (path or '').lower()
    if '/search/' in value:
        return 75
    if '/genre/' in value:
        return 3600
    if '/season/' in value or '/episode/' in value or '/translations' in value:
        return 1800
    parts = [part for part in value.split('/') if part]
    if len(parts) == 2 and parts[0] in ('movie', 'tv') and parts[1].isdigit():
        return 900
    return 300


def clear_cache():
    """Limpia respuestas TMDb cuando cambian idioma/región o se solicita actualizar."""
    with _RESPONSE_CACHE_LOCK:
        _RESPONSE_CACHE.clear()
    _OVERVIEW_CACHE.clear()
    _SEASON_CACHE.clear()
    _EPISODE_TITLE_CACHE.clear()
    _MOVIE_RUNTIME_CACHE.clear()


def request(path, params=None, timeout=12):
    query, headers = _credentials()
    query.update({
        'language': (ADDON.getSetting('language') or 'es-ES').strip(),
        'region': (ADDON.getSetting('region') or 'ES').strip(),
        'include_adult': 'false',
    })
    if params:
        for key, value in params.items():
            if value is not None and value != '':
                query[key] = value
    url = API + path
    if query:
        url += '?' + urllib.parse.urlencode(query)
    now = time.monotonic()
    with _RESPONSE_CACHE_LOCK:
        cached = _RESPONSE_CACHE.get(url)
        if cached and now < cached[0]:
            _RESPONSE_CACHE.move_to_end(url)
            return copy.deepcopy(cached[1])
        if cached:
            _RESPONSE_CACHE.pop(url, None)
    req = urllib.request.Request(url, headers={
        'User-Agent': USER_AGENT,
        'Accept': 'application/json',
    })
    if headers.get('Authorization'):
        req.add_header('Authorization', headers['Authorization'])
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode('utf-8', 'replace')
            data = json.loads(raw)
        with _RESPONSE_CACHE_LOCK:
            _RESPONSE_CACHE[url] = (time.monotonic() + _response_ttl(path), copy.deepcopy(data))
            _RESPONSE_CACHE.move_to_end(url)
            while len(_RESPONSE_CACHE) > _RESPONSE_CACHE_LIMIT:
                _RESPONSE_CACHE.popitem(last=False)
        return data
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode('utf-8', 'replace')
            data = json.loads(body)
            message = data.get('status_message') or data.get('message') or body
        except Exception:
            message = str(exc)
        if exc.code == 401:
            raise TmdbError('TMDb ha rechazado la credencial. Comprueba la API Key o el Read Access Token en Ajustes.')
        if exc.code == 429:
            raise TmdbError('TMDb ha limitado temporalmente las peticiones. Prueba de nuevo en unos minutos.')
        raise TmdbError('Error TMDb HTTP %s: %s' % (exc.code, message))
    except urllib.error.URLError as exc:
        raise TmdbError('No se pudo conectar con TMDb: %s' % getattr(exc, 'reason', exc))
    except ValueError:
        raise TmdbError('TMDb ha devuelto una respuesta que no se puede interpretar.')


def image(path, size='w500'):
    if not path:
        return ''
    return IMAGE_BASE + size + path


def trending(page=1):
    return request('/trending/all/week', {'page': int(page)})


def trending_tv(page=1):
    """Series en tendencia actual diaria de TMDb."""
    return request('/trending/tv/day', {'page': int(page)})


def catalog(kind, sort='popular', page=1):
    if kind not in ('movie', 'tv'):
        raise TmdbError('Tipo de catálogo no válido.')
    allowed = ('popular', 'top_rated', 'now_playing', 'upcoming', 'on_the_air', 'airing_today')
    if sort not in allowed:
        sort = 'popular'
    if kind == 'tv' and sort in ('now_playing', 'upcoming'):
        sort = 'popular'
    if kind == 'movie' and sort in ('on_the_air', 'airing_today'):
        sort = 'popular'
    return request('/%s/%s' % (kind, sort), {'page': int(page)})


def discover(kind, params=None, page=1):
    if kind not in ('movie', 'tv'):
        raise TmdbError('Tipo de catálogo no válido.')
    values = {'page': int(page), 'sort_by': 'popularity.desc'}
    if params:
        values.update(params)
    return request('/discover/' + kind, values)


def search(query, page=1):
    return request('/search/multi', {'query': query, 'page': int(page)})

def search_movies(query, page=1):
    """Busca exclusivamente películas."""
    return request('/search/movie', {'query': query, 'page': int(page)})

def search_series(query, page=1):
    """Busca exclusivamente series de televisión."""
    return request('/search/tv', {'query': query, 'page': int(page)})

def search_people(query, page=1):
    """Busca actores, actrices, directores y demás profesionales."""
    return request('/search/person', {'query': query, 'page': int(page)})

def person_details(ident):
    """Devuelve datos de la persona y todos sus créditos de cine/TV."""
    return request('/person/%s' % ident, {'append_to_response': 'combined_credits'})


def _translation_overview(translations, preferred):
    if isinstance(translations, dict):
        translations = translations.get('translations') or []
    if not isinstance(translations, list):
        return ''
    for language in preferred:
        language = (language or '').lower()
        if not language:
            continue
        lang_code = language.split('-', 1)[0]
        country_code = language.split('-', 1)[1] if '-' in language else ''
        # Preferir primero el idioma y país exactos, después el idioma sin región.
        candidates = []
        for item in translations:
            if (item.get('iso_639_1') or '').lower() != lang_code:
                continue
            country = (item.get('iso_3166_1') or '').lower()
            if country_code and country == country_code:
                candidates.insert(0, item)
            elif not country_code or not country:
                candidates.append(item)
        for item in candidates:
            data = item.get('data') or {}
            text = (data.get('overview') or '').strip()
            if text:
                return text
    return ''


def overview(data):
    """Devuelve la sinopsis principal o una traducción incluida en los detalles."""
    if not isinstance(data, dict):
        return ''
    value = (data.get('overview') or '').strip()
    if value:
        return value
    configured = (ADDON.getSetting('language') or 'es-ES').strip()
    preferred = [configured, 'es-ES', 'es', data.get('original_language'), 'en-US', 'en']
    return _translation_overview((data.get('translations') or {}).get('translations'), preferred)


def get_overview(kind, ident, data=None):
    """Obtiene la sinopsis; si no está en el detalle, consulta /translations explícitamente."""
    kind = 'tv' if kind in ('tv', 'series', 'tvshow') else 'movie'
    key = (kind, str(ident), (ADDON.getSetting('language') or 'es-ES').lower())
    if key in _OVERVIEW_CACHE:
        return _OVERVIEW_CACHE[key]
    result = overview(data)
    if result:
        _OVERVIEW_CACHE[key] = result
        return result
    original_language = (data or {}).get('original_language', '') if isinstance(data, dict) else ''
    preferred = [ADDON.getSetting('language') or 'es-ES', 'es-ES', 'es', original_language, 'en-US', 'en']
    try:
        translated = request('/%s/%s/translations' % (kind, ident))
        result = _translation_overview(translated.get('translations'), preferred)
    except Exception:
        result = ''
    if result:
        _OVERVIEW_CACHE[key] = result
    return result


def details(kind, ident):
    if kind not in ('movie', 'tv'):
        raise TmdbError('Tipo de ficha no válido.')
    append = 'credits,external_ids,translations,release_dates' if kind == 'movie' else 'credits,external_ids,translations,content_ratings'
    return request('/%s/%s' % (kind, ident), {'append_to_response': append})


def movie_runtime(ident, data=None):
    """Devuelve la duración de una película en minutos, usando caché TMDb.

    Los listados y resultados de búsqueda normalmente no incluyen `runtime`.
    Se consulta la ficha completa solo cuando hace falta, con timeout corto.
    La misma URL se reutiliza al abrir la ficha normal de la película.
    """
    def _minutes(value):
        try:
            value = int(round(float(value or 0)))
            return value if value > 0 else 0
        except (TypeError, ValueError):
            return 0

    if isinstance(data, dict):
        value = _minutes(data.get('runtime'))
        if value:
            return value

    ident = str(ident or '').strip()
    if not ident.isdigit():
        return 0
    key = (ident, (ADDON.getSetting('language') or 'es-ES').strip().lower(),
           (ADDON.getSetting('region') or 'ES').strip().upper())
    now = time.monotonic()
    cached = _MOVIE_RUNTIME_CACHE.get(key)
    if cached and now < cached[0]:
        return int(cached[1] or 0)
    try:
        # Coincide con details('movie', ident), por lo que comparte la caché
        # general de respuestas TMDb cuando el usuario abre la ficha después.
        result = request('/movie/%s' % ident,
                         {'append_to_response': 'credits,external_ids,translations,release_dates'},
                         timeout=5)
        minutes = _minutes(result.get('runtime') if isinstance(result, dict) else 0)
        _MOVIE_RUNTIME_CACHE[key] = (now + (21600 if minutes else 180), minutes)
        return minutes
    except Exception as exc:
        _MOVIE_RUNTIME_CACHE[key] = (now + 180, 0)
        try:
            import xbmc
            xbmc.log('[Darky] No se pudo obtener la duración de la película %s: %s' % (ident, exc), xbmc.LOGDEBUG)
        except Exception:
            pass
        return 0


def season(ident, season_number):
    """Obtiene una temporada y conserva en memoria el resultado por idioma."""
    language = (ADDON.getSetting('language') or 'es-ES').strip().lower()
    key = (str(ident), int(season_number), language)
    cached = _SEASON_CACHE.get(key)
    if cached is not None:
        return cached
    data = request('/tv/%s/season/%s' % (ident, season_number))
    _SEASON_CACHE[key] = data
    return data


def episode_titles(ident, season_number, episode_number):
    """Devuelve nombres del episodio en el idioma configurado, español e inglés.

    La ficha de temporada que ya carga DARKY al mostrar la lista de episodios
    se reutiliza; la consulta inglesa es puntual y tiene timeout corto.
    """
    key = (str(ident), int(season_number), int(episode_number),
           (ADDON.getSetting('language') or 'es-ES').strip().lower())
    cached = _EPISODE_TITLE_CACHE.get(key)
    if cached is not None:
        return list(cached)

    names = []
    def add(value):
        value = (value or '').strip() if isinstance(value, str) else ''
        if value and value not in names:
            names.append(value)

    configured = (ADDON.getSetting('language') or 'es-ES').strip()
    # Reutiliza el objeto de temporada si ya se consultó al abrir los episodios.
    try:
        data = season(ident, season_number)
        for item in data.get('episodes') or []:
            if int(item.get('episode_number') or 0) == int(episode_number):
                add(item.get('name'))
                add(item.get('original_name'))
                break
    except Exception:
        pass

    # Pide el título inglés por separado: algunas temporadas solo publican la
    # traducción española y no incluyen original_name en la respuesta.
    try:
        english = request(
            '/tv/%s/season/%s/episode/%s' % (ident, int(season_number), int(episode_number)),
            {'language': 'en-US'}, timeout=4)
        add(english.get('name'))
        add(english.get('original_name'))
    except Exception:
        pass

    # Si el idioma configurado no es español, intenta obtener la etiqueta
    # española como alias adicional, sin hacer una llamada redundante.
    if configured.lower() not in ('es', 'es-es'):
        try:
            spanish = request(
                '/tv/%s/season/%s/episode/%s' % (ident, int(season_number), int(episode_number)),
                {'language': 'es-ES'}, timeout=4)
            add(spanish.get('name'))
            add(spanish.get('original_name'))
        except Exception:
            pass

    _EPISODE_TITLE_CACHE[key] = tuple(names)
    return names


def genres(kind):
    return request('/genre/%s/list' % ('movie' if kind == 'movie' else 'tv'))
