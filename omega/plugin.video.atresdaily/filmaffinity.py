# AtresDaily, Copyright (C) 2024-2026 RubénSDFA1laberot (github.com/fullstackcurso)
# Licencia: Consulta el archivo LICENSE para mas detalles.
import re
import html
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs
import requests
from core_settings import _ESPADAILY_TMDB_API_KEY
from plugin_utils import _u, _handle

_session = requests.Session()

_TMDB_API = "https://api.themoviedb.org/3"
_TMDB_IMG = "https://image.tmdb.org/t/p/w342"

_GENRES = [
    ("Top General",     "movie", "",      "genre_top.png"),
    ("Accion",          "movie", "28",    "genre_accion.png"),
    ("Animacion",       "movie", "16",    "genre_animacion.png"),
    ("Aventura",        "movie", "12",    "genre_aventura.png"),
    ("Comedia",         "movie", "35",    "genre_comedia.png"),
    ("Ciencia Ficcion", "movie", "878",   "genre_ciencia_ficcion.png"),
    ("Documental",      "movie", "99",    "genre_documental.png"),
    ("Drama",           "movie", "18",    "genre_drama.png"),
    ("Fantasia",        "movie", "14",    "genre_fantasia.png"),
    ("Terror",          "movie", "27",    "genre_terror.png"),
    ("Thriller",        "movie", "53",    "genre_thriller.png"),
    ("Musical",         "movie", "10402", "genre_musical.png"),
    ("Western",         "movie", "37",    "genre_western.png"),
    ("Belica",          "movie", "10752", "genre_belica.png"),
    ("Series TV",       "tv",    "",      "genre_series_tv.png"),
]

def _fetch(media_type, genre_id):
    params = {
        "api_key": _ESPADAILY_TMDB_API_KEY,
        "language": "es-ES",
        "region": "ES",
        "sort_by": "vote_average.desc",
        "vote_count.gte": 1000,
        "page": 1,
    }
    if genre_id:
        params["with_genres"] = genre_id
    try:
        r = _session.get(f"{_TMDB_API}/discover/{media_type}", params=params, timeout=10)
        xbmc.log(f"[AtresDaily-TMDB] {r.url} -> {r.status_code}", xbmc.LOGINFO)
        if r.status_code != 200:
            return []
        movies = []
        for item in r.json().get("results", []):
            title  = item.get("title") or item.get("name", "")
            date   = item.get("release_date") or item.get("first_air_date", "")
            year   = int(date[:4]) if date and len(date) >= 4 else 0
            path   = item.get("poster_path", "")
            poster = f"{_TMDB_IMG}{path}" if path else ""
            movies.append({"title": title, "year": year, "poster": poster,
                        "tmdb_id": item.get("id"), "media_type": media_type})
        return movies
    except Exception as e:
        xbmc.log(f"[AtresDaily-TMDB] Error: {e}", xbmc.LOGERROR)
        return []

def menu():
    icon_dir = os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media')
    for label, media_type, genre_id, icon_name in _GENRES:
        li = xbmcgui.ListItem(label=label)
        li.setArt({'icon': os.path.join(icon_dir, icon_name)})
        url = _u(action="filmaffinity_list", genre=f"{media_type}:{genre_id}")
        xbmcplugin.addDirectoryItem(handle=_handle(), url=url, listitem=li, isFolder=True)
    xbmcplugin.endOfDirectory(_handle())

def show_list(genre):
    import metadata_enricher as me

    media_type, genre_id = genre.split(":", 1) if ":" in genre else ("movie", genre)
    movies = _fetch(media_type, genre_id)
    if not movies:
        xbmcgui.Dialog().notification("AtresDaily", "No se pudieron cargar los titulos", xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(_handle())
        return

    af = xbmcaddon.Addon().getAddonInfo('fanart')
    canon_type = 'show' if media_type == 'tv' else 'movie'
    enrich_items = [{'tmdb_id': m.get('tmdb_id'), 'title': m['title'], 'year': m['year'],
                     'media_type': canon_type} for m in movies]
    metas = me.batch_enrich(enrich_items, use_cache_only=False, max_workers=4)

    for m, meta in zip(movies, metas):
        label = "{0} ({1})".format(m['title'], m['year']) if m['year'] else m['title']
        li = xbmcgui.ListItem(label=label)
        if meta:
            me.apply_to_listitem(li, meta, addon_fanart=af)
            poster = meta.get('poster') or m['poster']
        else:
            li.setArt({'icon': 'DefaultVideo.png', 'thumb': m['poster'], 'poster': m['poster']})
            li.setInfo('video', {'title': m['title'], 'year': m['year'], 'mediatype': 'movie'})
            poster = m['poster']
        li.setProperty('IsPlayable', 'false')
        url = _u(action='search_alt_prompt', q=m['title'], ot=poster, mode='movie')
        xbmcplugin.addDirectoryItem(handle=_handle(), url=url, listitem=li, isFolder=False)
    xbmcplugin.endOfDirectory(_handle())


_FA_BASE = "https://www.filmaffinity.com/es"
_FA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "es-ES,es;q=0.9",
    "Referer": "https://www.filmaffinity.com/es/",
}
_CARTELERA_TTL = 6 * 3600  # 6 horas


_FA_MIN_FILMS = 3  # con menos películas se considera fallo del scraping

def _cache_path():
    profile = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo('profile'))
    return os.path.join(profile, 'atresdaily_fa_cache.json')


def _load_cache():
    empty = {"cartelera": {}, "posters": {}}
    try:
        path = _cache_path()
        if not os.path.exists(path):
            return empty
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if not isinstance(data.get("posters"), dict):
            return empty
        if not isinstance(data.get("cartelera"), dict):
            return empty
        return data
    except Exception as e:
        xbmc.log(f"[AtresDaily-FA] cache load error: {e}", xbmc.LOGWARNING)
        return empty


def _save_cache(data):
    try:
        path = _cache_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)  # escritura atómica
    except Exception as e:
        xbmc.log(f"[AtresDaily-FA] cache save error: {e}", xbmc.LOGWARNING)


def _cartelera_fresh(cache):
    c = cache.get("cartelera", {})
    return bool(c.get("films")) and (time.time() - c.get("fetched_at", 0)) < _CARTELERA_TTL


def _scrape_filmaffinity():
    """Devuelve lista de {id, title} o None si hay fallo de red."""
    try:
        r = _session.get(f"{_FA_BASE}/cat_new_th_es.html", headers=_FA_HEADERS, timeout=12)
        xbmc.log(f"[AtresDaily-FA] cat_new_th_es -> {r.status_code}", xbmc.LOGINFO)
        if r.status_code != 200:
            return None
        films = []
        seen = set()
        for block in re.split(r'(?=<div[^>]+data-movie-id=")', r.text):
            id_m = re.search(r'data-movie-id="(\d+)"', block)
            if not id_m:
                continue
            fid = id_m.group(1)
            if fid in seen:
                continue
            title_m = re.search(r'class="[^"]*movie-title[^"]*"[^>]*title="([^"]+)"', block)
            if not title_m:
                title_m = re.search(r'class="poster-wrap"[^>]*title="([^"]+)"', block)
            if not title_m:
                continue
            seen.add(fid)
            films.append({'id': fid, 'title': html.unescape(title_m.group(1).strip())})
        if len(films) < _FA_MIN_FILMS:
            xbmc.log(f"[AtresDaily-FA] resultado sospechoso ({len(films)} films), ignorando", xbmc.LOGWARNING)
            return None
        xbmc.log(f"[AtresDaily-FA] scrapeadas {len(films)} películas", xbmc.LOGINFO)
        return films
    except Exception as e:
        xbmc.log(f"[AtresDaily-FA] scrape error: {e}", xbmc.LOGERROR)
        return None


def _tmdb_poster(title):
    try:
        r = _session.get(
            f"{_TMDB_API}/search/movie",
            params={"api_key": _ESPADAILY_TMDB_API_KEY, "query": title, "language": "es-ES"},
            timeout=8,
        )
        if r.status_code != 200:
            return ""
        results = r.json().get("results", [])
        if not results:
            return ""
        path = results[0].get("poster_path", "")
        return f"{_TMDB_IMG}{path}" if path else ""
    except Exception:
        return ""


def _resolve_posters(films, poster_cache):
    """Rellena poster_cache para títulos no cacheados usando llamadas TMDB en paralelo."""
    _key = lambda t: t.lower().strip()
    misses = [f for f in films if _key(f['title']) not in poster_cache]
    if misses:
        xbmc.log(f"[AtresDaily-FA] TMDB: {len(misses)} posters nuevos a resolver", xbmc.LOGINFO)
        with ThreadPoolExecutor(max_workers=8) as ex:
            future_map = {ex.submit(_tmdb_poster, f['title']): f['title'] for f in misses}
            for future in as_completed(future_map):
                title = future_map[future]
                poster_cache[_key(title)] = future.result()
    return [dict(f, poster=poster_cache.get(_key(f['title']), '')) for f in films]


def _fetch_en_cines():
    cache = _load_cache()

    # Cartelera de la caché si tiene menos de 6 h
    if _cartelera_fresh(cache):
        films = cache["cartelera"]["films"]
        xbmc.log(f"[AtresDaily-FA] cartelera desde caché ({len(films)} títulos)", xbmc.LOGINFO)
    else:
        scraped = _scrape_filmaffinity()
        if scraped is not None:
            films = scraped
            cache["cartelera"] = {"fetched_at": time.time(), "films": films}
        elif cache.get("cartelera", {}).get("films"):
            # FA caído, usar última caché conocida aunque esté caducada
            films = cache["cartelera"]["films"]
            xbmc.log("[AtresDaily-FA] FA inaccesible, usando caché caducada", xbmc.LOGWARNING)
        else:
            return []

    # Pósteres de la caché permanente y, los que falten, de TMDB en paralelo
    poster_cache = cache.setdefault("posters", {})
    films_with_posters = _resolve_posters(films, poster_cache)
    _save_cache(cache)
    return films_with_posters


def show_cartelera():
    import metadata_enricher as me

    films = _fetch_en_cines()
    if not films:
        xbmcgui.Dialog().notification("AtresDaily", "No se pudo cargar FilmAffinity", xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(_handle())
        return

    af = xbmcaddon.Addon().getAddonInfo('fanart')
    first_title = films[0]['title'] if films else None
    has_meta = bool(me.enrich(title=first_title, media_type='movie', use_cache_only=True)) if first_title else False

    if not has_meta:
        li = xbmcgui.ListItem(label="[COLOR yellow][B]Descargar metadatos completos (actores, director...)[/B][/COLOR]")
        icon_path = os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media', 'descargas.png')
        li.setArt({'icon': icon_path})
        li.setInfo('video', {'plot': "Descarga sinopsis en español, actores y director de las películas en cartelera."})
        xbmcplugin.addDirectoryItem(handle=_handle(), url=_u(action="filmaffinity_cache_cartelera_meta"), listitem=li, isFolder=False)
    else:
        li = xbmcgui.ListItem(label="[COLOR red]Borrar metadatos de cartelera[/COLOR]")
        li.setArt({'icon': os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media', 'backup_delete.png')})
        li.setInfo('video', {'plot': "Elimina los metadatos guardados de la cartelera actual."})
        xbmcplugin.addDirectoryItem(handle=_handle(), url=_u(action="filmaffinity_clear_cartelera_meta"), listitem=li, isFolder=False)

    for f in films:
        li = xbmcgui.ListItem(label=f['title'])
        meta = me.enrich(title=f['title'], media_type='movie', use_cache_only=True)
        if meta:
            me.apply_to_listitem(li, meta, addon_fanart=af)
            poster = meta.get('poster') or f['poster']
        else:
            li.setArt({'icon': 'DefaultVideo.png', 'thumb': f['poster'], 'poster': f['poster']})
            li.setInfo('video', {'title': f['title'], 'mediatype': 'movie'})
            poster = f['poster']
        li.setProperty('IsPlayable', 'false')
        url = _u(action='search_alt_prompt', q=f['title'], ot=poster, mode='movie')
        xbmcplugin.addDirectoryItem(handle=_handle(), url=url, listitem=li, isFolder=False)
    xbmcplugin.endOfDirectory(_handle())


# Top Valoradas

def _top_fresh(cache):
    c = cache.get("top", {})
    return bool(c.get("films")) and (time.time() - c.get("fetched_at", 0)) < _CARTELERA_TTL


def _fetch_tmdb_top_rated():
    try:
        r = _session.get(
            f"{_TMDB_API}/movie/top_rated",
            params={"api_key": _ESPADAILY_TMDB_API_KEY, "language": "es-ES", "page": 1},
            timeout=12,
        )
        xbmc.log(f"[AtresDaily-FA] top_rated -> {r.status_code}", xbmc.LOGINFO)
        if r.status_code != 200:
            return None
        films = []
        for m in r.json().get("results", []):
            title = m.get("title", "").strip()
            if not title:
                continue
            poster_path = m.get("poster_path", "")
            poster = f"{_TMDB_IMG}{poster_path}" if poster_path else ""
            year = str(m.get("release_date", ""))[:4]
            rating = f"{m.get('vote_average', 0):.1f}"
            films.append({"id": str(m.get("id", "")), "title": title,
                          "year": year, "rating": rating, "poster": poster})
        if len(films) < _FA_MIN_FILMS:
            xbmc.log(f"[AtresDaily-FA] top_rated sospechoso ({len(films)} films), ignorando", xbmc.LOGWARNING)
            return None
        xbmc.log(f"[AtresDaily-FA] top_rated: {len(films)} películas", xbmc.LOGINFO)
        return films
    except Exception as e:
        xbmc.log(f"[AtresDaily-FA] top_rated error: {e}", xbmc.LOGERROR)
        return None


def _fetch_top():
    cache = _load_cache()
    if _top_fresh(cache):
        films = cache["top"]["films"]
        xbmc.log(f"[AtresDaily-FA] top desde caché ({len(films)} títulos)", xbmc.LOGINFO)
        return films
    fetched = _fetch_tmdb_top_rated()
    if fetched is not None:
        films = fetched
        cache["top"] = {"fetched_at": time.time(), "films": films}
    elif cache.get("top", {}).get("films"):
        films = cache["top"]["films"]
        xbmc.log("[AtresDaily-FA] TMDB inaccesible, usando caché top caducada", xbmc.LOGWARNING)
    else:
        return []
    _save_cache(cache)
    return films


def show_top():
    import metadata_enricher as me

    films = _fetch_top()
    if not films:
        xbmcgui.Dialog().notification("AtresDaily", "No se pudo cargar FilmAffinity Top", xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(_handle())
        return

    af = xbmcaddon.Addon().getAddonInfo('fanart')
    first = films[0] if films else None
    has_meta = bool(me.enrich(tmdb_id=first.get('id'), title=first['title'], media_type='movie', use_cache_only=True)) if first else False

    if not has_meta:
        li = xbmcgui.ListItem(label="[COLOR yellow][B]Descargar metadatos completos (actores, director...)[/B][/COLOR]")
        icon_path = os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media', 'descargas.png')
        li.setArt({'icon': icon_path})
        li.setInfo('video', {'plot': "Descarga sinopsis, actores y director del top de películas."})
        xbmcplugin.addDirectoryItem(handle=_handle(), url=_u(action="filmaffinity_cache_top_meta"), listitem=li, isFolder=False)
    else:
        li = xbmcgui.ListItem(label="[COLOR red]Borrar metadatos del top[/COLOR]")
        li.setArt({'icon': os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media', 'backup_delete.png')})
        li.setInfo('video', {'plot': "Elimina los metadatos guardados del top de películas."})
        xbmcplugin.addDirectoryItem(handle=_handle(), url=_u(action="filmaffinity_clear_top_meta"), listitem=li, isFolder=False)

    for f in films:
        year_int = int(f['year']) if f.get('year', '').isdigit() else 0
        label = "{0} ({1})".format(f['title'], year_int) if year_int else f['title']
        li = xbmcgui.ListItem(label=label)
        meta = me.enrich(tmdb_id=f.get('id'), title=f['title'], year=year_int or None, media_type='movie', use_cache_only=True)
        if meta:
            me.apply_to_listitem(li, meta, addon_fanart=af)
            poster = meta.get('poster') or f['poster']
        else:
            li.setArt({'icon': 'DefaultVideo.png', 'thumb': f['poster'], 'poster': f['poster']})
            li.setInfo('video', {'title': f['title'], 'year': year_int, 'mediatype': 'movie'})
            poster = f['poster']
        li.setProperty('IsPlayable', 'false')
        url = _u(action='search_alt_prompt', q=f['title'], ot=poster, mode='movie')
        xbmcplugin.addDirectoryItem(handle=_handle(), url=url, listitem=li, isFolder=False)
    xbmcplugin.endOfDirectory(_handle())


def cache_top_meta():
    import metadata_enricher as me

    films = _fetch_top()
    if not films:
        xbmcgui.Dialog().notification("AtresDaily", "No hay películas en el top", xbmcgui.NOTIFICATION_ERROR)
        return

    items = [{'tmdb_id': f.get('id'), 'title': f['title'],
              'year': int(f['year']) if f.get('year', '').isdigit() else None,
              'media_type': 'movie'} for f in films]
    pDialog = xbmcgui.DialogProgress()
    pDialog.create("AtresDaily", "Descargando metadatos top...")
    try:
        count = me.batch_fetch_with_progress(items, pDialog)
    finally:
        pDialog.close()

    xbmcgui.Dialog().notification(
        "AtresDaily",
        "Metadatos guardados: {0}/{1}".format(count, len(items)),
        xbmcgui.NOTIFICATION_INFO,
    )
    xbmc.executebuiltin("Container.Refresh")


def clear_top_meta():
    import metadata_enricher as me

    films = _fetch_top()
    items = [{'tmdb_id': f.get('id'), 'title': f['title'], 'media_type': 'movie'} for f in films]
    me.delete_items(items)
    xbmcgui.Dialog().notification("AtresDaily", "Metadatos del top eliminados", xbmcgui.NOTIFICATION_INFO)
    xbmc.executebuiltin("Container.Refresh")


def cache_cartelera_meta():
    """Descarga y guarda metadatos TMDB para la cartelera actual de FilmAffinity."""
    import metadata_enricher as me

    films = _fetch_en_cines()
    if not films:
        xbmcgui.Dialog().notification("AtresDaily", "No hay películas en cartelera", xbmcgui.NOTIFICATION_ERROR)
        return

    items = [{'title': f['title'], 'media_type': 'movie'} for f in films]
    pDialog = xbmcgui.DialogProgress()
    pDialog.create("AtresDaily", "Descargando metadatos cartelera...")
    try:
        count = me.batch_fetch_with_progress(items, pDialog)
    finally:
        pDialog.close()

    xbmcgui.Dialog().notification(
        "AtresDaily",
        "Metadatos guardados: {0}/{1}".format(count, len(items)),
        xbmcgui.NOTIFICATION_INFO,
    )
    xbmc.executebuiltin("Container.Refresh")


def clear_cartelera_meta():
    """Elimina del caché los metadatos de las películas en cartelera."""
    import metadata_enricher as me

    films = _fetch_en_cines()
    items = [{'title': f['title'], 'media_type': 'movie'} for f in films]
    me.delete_items(items)
    xbmcgui.Dialog().notification("AtresDaily", "Metadatos de cartelera eliminados", xbmcgui.NOTIFICATION_INFO)
    xbmc.executebuiltin("Container.Refresh")


def show_root_menu():
    icon_dir = os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media')
    items = [
        ("En cartelera (FilmAffinity)", "filmaffinity_cartelera", "fa_cartelera.png"),
        ("Top valoradas (TMDB)", "filmaffinity_top", "fa_top.png"),
        ("Por género (TMDB)", "filmaffinity_list_menu", "fa_generos.png"),
    ]
    for label, action, icon_name in items:
        li = xbmcgui.ListItem(label=label)
        li.setArt({'icon': os.path.join(icon_dir, icon_name)})
        xbmcplugin.addDirectoryItem(handle=_handle(), url=_u(action=action), listitem=li, isFolder=True)
    xbmcplugin.endOfDirectory(_handle())
