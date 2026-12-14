# -*- coding: utf-8 -*-
"""Fuentes Stremio por manifest.json; reproducción torrent mediante Elementum."""
import base64
import copy
import json
import re
import urllib.parse
import urllib.request
import time
import threading
from concurrent.futures import ThreadPoolExecutor, wait, ALL_COMPLETED

import xbmc
import xbmcgui
from resources.lib import dontorrent

USER_AGENT = 'Kodi-Darky/0.5.31 (Stremio compatible)'
_REQUEST_TIMEOUT = 8
_MANIFEST_CACHE = {}
_MANIFEST_CACHE_TTL = 900
_STREAM_CACHE = {}
_STREAM_CACHE_TTL = 25
_EMPTY_STREAM_CACHE_TTL = 8
_CACHE_LOCK = threading.RLock()
# Últimas fuentes DARKFLIX válidas por contenido/episodio. Se conservan brevemente
# para que un fallo de resolución no vacíe el selector al volver a buscar el mismo título.
_DARKFLIX_RESULT_CACHE = {}
_DARKFLIX_RESULT_CACHE_TTL = 180.0
_SOURCE_SEARCH_TIMEOUT = 10.0
_SEARCH_GENERATION = 0
# Proveedores incluidos de serie: Torrentio y Peerflix. Las URLs conservan la configuración de cada servicio.
BUILTIN_MANIFESTS = (
    ('Torrentio', 'https://torrentio.strem.fun/providers=mejortorrent,wolfmax4k%7Clanguage=spanish%7Cqualityfilter=cam,unknown,480p,other,scr,threed/manifest.json'),
    ('Peerflix', 'https://addon.peerflix.mov/language=es%7Cqualityfilter=threed,vhs,screener,unknown%7Csort=seed-desc/manifest.json'),
    ('COMET', 'https://comet.feels.legal/eyJtYXhSZXN1bHRzUGVyUmVzb2x1dGlvbiI6MCwibWF4U2l6ZSI6MCwiY2FjaGVkT25seSI6ZmFsc2UsInNvcnRDYWNoZWRVbmNhY2hlZFRvZ2V0aGVyIjpmYWxzZSwicmVtb3ZlVHJhc2giOnRydWUsInJlc3VsdEZvcm1hdCI6WyJ0aXRsZSIsInZpZGVvX2luZm8iLCJhdWRpb19pbmZvIiwicXVhbGl0eV9pbmZvIiwibGFuZ3VhZ2VzIl0sImRlYnJpZFNlcnZpY2VzIjpbXSwiZW5hYmxlVG9ycmVudCI6dHJ1ZSwiZGVkdXBsaWNhdGVTdHJlYW1zIjpmYWxzZSwic2NyYXBlRGVicmlkQWNjb3VudFRvcnJlbnRzIjpmYWxzZSwic2VicmlkU3RyZWFtUHJveHlQYXNzd29yZCI6IiIsImxhbmd1YWdlcyI6eyJyZXF1aXJlZCI6WyJlcyJdLCJhbGxvd2VkIjpbImVzIl0sImV4Y2x1ZGUiOlsibGEiXSwicHJlZmVycmVkIjpbImVzIl19LCJyZXNvbHV0aW9ucyI6eyJyMzYwcCI6ZmFsc2UsInIyNDBwIjpmYWxzZSwidW5rbm93biI6ZmFsc2V9LCJvcHRpb25zIjp7InJlbW92ZV9yYW5rc191bmRlciI6LTEwMDAwMDAwMDAwLCJhbGxvd19lbmdsaXNoX2luX2xhbmd1YWdlcyI6ZmFsc2UsInJlbW92ZV91bmtub3duX2xhbmd1YWdlcyI6ZmFsc2V9fQ==/manifest.json'),
    ('DARKY ES', 'https://965d83ef8484-stremio-latino.baby-beamup.club/manifest.json'),
)


def _get(url, timeout=_REQUEST_TIMEOUT):
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as response:
        raw = response.read().decode('utf-8', 'replace')
    value = json.loads(raw)
    return value if isinstance(value, dict) else {}


def _manifest_base(url):
    url = (url or '').strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('La URL del manifiesto debe comenzar por https:// o http://')
    path = parsed.path.rstrip('/')
    if path.lower().endswith('/manifest.json'):
        path = path[:-len('/manifest.json')]
    elif path.lower() == 'manifest.json':
        path = ''
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, '', ''))


def _request_manifest_url(url):
    """Escapa separadores de configuración Stremio sin alterar query ni API."""
    parsed = urllib.parse.urlsplit(str(url or '').strip())
    path = (parsed.path or '').replace('|', '%7C')
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path,
                                    parsed.query, ''))


def _all_manifests():
    manifests = []
    try:
        from resources.lib import custom_manifests
        custom_items = custom_manifests.load()
        # Los endpoints Debrid se añaden a los proveedores internos; no los
        # sustituyen. Los añadidos manualmente se marcan para usar una etiqueta
        # compacta con el nombre del addon y únicamente la calidad.
        for name, url in BUILTIN_MANIFESTS:
            manifests.append((name, _request_manifest_url(url), False))
        for item in custom_items:
            is_generated_pair = bool(item.get('generated_debrid_pair'))
            manifests.append((item.get('name') or 'Personalizado',
                              _request_manifest_url(item.get('url') or ''),
                              not is_generated_pair))
    except Exception as exc:
        manifests = [(name, _request_manifest_url(url), False)
                     for name, url in BUILTIN_MANIFESTS]
        xbmc.log('[Darky] No se pudieron cargar complementos personalizados: %s' % exc, xbmc.LOGWARNING)
    unique, seen = [], set()
    for name, url, is_custom in manifests:
        try:
            host = (urllib.parse.urlsplit(url).hostname or '').lower()
        except Exception:
            host = ''
        # NoTorrent2 is reserved for the Clásicas catalog. If it was added
        # manually before, do not leak it into Películas, Series or searches.
        if host == 'addon.notorrent2.workers.dev':
            continue
        if url and url not in seen:
            seen.add(url)
            unique.append((name, url, is_custom))
    return unique


def _stream_url(manifest_url, kind, imdb_id, season=None, episode=None, kodi=False):
    if kind == 'tv':
        media_id = '%s:%s:%s' % (imdb_id, int(season), int(episode))
        resource = 'series'
    else:
        media_id = str(imdb_id)
        resource = 'movie'
    parsed = urllib.parse.urlsplit(manifest_url)
    path = parsed.path.rstrip('/')
    if path.lower().endswith('/manifest.json'):
        path = path[:-len('/manifest.json')]
    stream_path = '%s/stream/%s/%s.json' % (
        path.rstrip('/'), resource, urllib.parse.quote(media_id, safe=':')
    )
    # Conserva parámetros de autenticación/configuración incluidos en la URL.
    query_items = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    if kodi:
        query_items = [(key, value) for key, value in query_items if key.lower() != 'kodi']
        query_items.append(('kodi', 'true'))
    query = urllib.parse.urlencode(query_items)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, stream_path, query, ''))


# Stremio does not define a standard spoken-audio-language field on Stream
# objects. Providers usually encode it in language/audio fields or in the
# stream name/title/description. DARKY therefore uses a conservative filter:
# a stream must explicitly identify Spain Spanish; generic "Spanish" is not
# enough to distinguish it from Latin-American Spanish.
_LANGUAGE_HINT_KEYS = {
    'name', 'title', 'description', 'filename', 'file_name', 'videofilename',
    'language', 'languages', 'lang', 'languagecode', 'language_code', 'langcode', 'lang_code',
    'audiolanguage', 'audio_language', 'audiolanguages', 'audio_languages',
    'audiolang', 'audio_lang', 'audiotrack', 'audio_track', 'audiotracks', 'audio_tracks',
    'spokenlanguage', 'spoken_language',
    'spokenlanguages', 'spoken_languages', 'audio', 'release', 'releaseinfo',
    'release_info', 'quality',
}
_NESTED_HINT_KEYS = {'behaviorhints', 'behavior_hints', 'meta', 'metadata', 'file', 'stream', 'cometkodimetav1'}
_LATAM_LANGUAGE_RE = re.compile(
    r'(?<![a-z0-9])(?:es|spa)[-_. ]+(?:419|mx|ar|bo|br|cl|co|cr|cu|do|ec|gt|hn|ni|pa|pe|pr|py|sv|uy|ve)(?![a-z0-9])',
    re.I,
)
_LATAM_WORD_RE = re.compile(
    r'\b(?:latino(?:a|s)?|latam|latin.?america|español\s+latino|castellano\s+latino|spanish\s+latam|mexican\s+spanish)\b',
    re.I,
)
_ES_ES_LANGUAGE_RE = re.compile(
    r'(?<![a-z0-9])(?:es|spa)[-_. ]?es(?![a-z0-9])', re.I
)
_ES_ES_PHRASE_RE = re.compile(
    r'\b(?:español|espanol|spanish)\s*(?:\(\s*(?:es|españa|spain)\s*\)|[-_/ ]+(?:de[-_ ]+)?(?:españa|espana|spain))(?=$|[\s\]\)\}.,;])'
    r'|\b(?:spain|españa|espana)\s+spanish\b',
    re.I,
)
_CASTELLANO_RE = re.compile(r'\b(?:castellano|castilian(?:\s+spanish)?)\b', re.I)
_ESP_TAG_RE = re.compile(r'(?:^|[\s\[\(\{._/-])ESP(?:$|[\s\]\)\}._/-])', re.I)


def _language_hint_strings(value, depth=0):
    """Extrae solo campos que pueden describir el idioma hablado del stream."""
    if depth > 5:
        return
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = re.sub(r'[^a-z0-9_]', '', str(key).lower())
            compact = normalized.replace('_', '')
            if normalized in _LANGUAGE_HINT_KEYS or compact in _LANGUAGE_HINT_KEYS:
                for text in _language_hint_strings(child, depth + 1):
                    yield text
            elif normalized in _NESTED_HINT_KEYS:
                for text in _language_hint_strings(child, depth + 1):
                    yield text
    elif isinstance(value, (list, tuple, set)):
        for child in value:
            for text in _language_hint_strings(child, depth + 1):
                yield text
    elif isinstance(value, str):
        text = value.strip()
        if text:
            yield text


def _spanish_es_stream_ok(item):
    """True only when a stream explicitly indicates Spanish from Spain.

    Unknown language, generic Spanish, English-only and Latin-American Spanish
    are discarded. Subtitle labels are intentionally not inspected: Spanish
    subtitles do not prove that the spoken audio is Spanish.
    """
    hints = list(_language_hint_strings(item or {}))
    if not hints:
        return False
    # No confundir subtítulos en castellano con audio hablado. Si la etiqueta
    # indica explícitamente el bloque de subtítulos, no se usa esa parte como
    # prueba de idioma del audio.
    cleaned = []
    for hint in hints:
        hint = re.split(r'\b(?:subtitles?|subs?|subtítulos?|subtitulos?)\b\s*[:=：-]?\s*', hint, maxsplit=1, flags=re.I)[0]
        if hint.strip():
            cleaned.append(hint)
    if not cleaned:
        return False
    text = ' | '.join(cleaned)

    # A Latin-American marker always wins over a generic Spanish marker.
    if _LATAM_LANGUAGE_RE.search(text) or _LATAM_WORD_RE.search(text):
        return False

    return bool(
        _ES_ES_LANGUAGE_RE.search(text)
        or _ES_ES_PHRASE_RE.search(text)
        or _CASTELLANO_RE.search(text)
        or _ESP_TAG_RE.search(text)
        or '🇪🇸' in text
    )


def _comet_spanish_es_stream_ok(item):
    """Filtro estricto para el perfil Comet: es requerido, la rechazado."""
    hints = list(_language_hint_strings(item or {}))
    all_text = ' | '.join(hints)
    if _LATAM_LANGUAGE_RE.search(all_text) or _LATAM_WORD_RE.search(all_text):
        return False

    behavior = item.get('behaviorHints') or item.get('behavior_hints') or {}
    comet_meta = {}
    if isinstance(behavior, dict):
        comet_meta = behavior.get('cometKodiMetaV1') or behavior.get('comet_kodi_meta_v1') or {}
    if isinstance(comet_meta, dict):
        values = []
        for key in ('language', 'languages'):
            value = comet_meta.get(key)
            if isinstance(value, (list, tuple, set)):
                values.extend(str(entry).strip() for entry in value if entry is not None)
            elif value is not None:
                values.append(str(value).strip())
        normalized = [re.sub(r'\s+', ' ', value).strip().lower() for value in values if value]
        # Comet has a dedicated excluded-language tag for Latin-American results.
        if any(re.fullmatch(r'la(?:[-_. ][a-z0-9]+)?', value) for value in normalized):
            return False
        if any(re.search(r'(?<![a-z0-9])(?:es|spa)[-_. ]+(?:419|mx|ar|bo|br|cl|co|cr|cu|do|ec|gt|hn|ni|pa|pe|pr|py|sv|uy|ve)(?![a-z0-9])', value, re.I)
               for value in normalized):
            return False
        accepted = {'es', 'spa', 'es-es', 'spa-es', 'spanish', 'español', 'espanol', 'castellano'}
        if any(value in accepted for value in normalized):
            return True

    # Si Comet no incluyera su metadata Kodi, solo aceptar etiquetas que ya
    # identifiquen expresamente español de España/castellano.
    return _spanish_es_stream_ok(item)


def _darky_es_language_ok(item, info=None, kind=None):
    """Compatibility wrapper; the same Spain-Spanish filter applies to all addons."""
    return _spanish_es_stream_ok(item)


def _manifest_supports_type(manifest, media_type):
    """Comprueba tipos e IDs aceptados por cada recurso stream del manifest."""
    global_types = manifest.get('types') or []
    if isinstance(global_types, str):
        global_types = [global_types]
    global_prefixes = manifest.get('idPrefixes') or []
    if isinstance(global_prefixes, str):
        global_prefixes = [global_prefixes]

    resources = manifest.get('resources') or []
    for resource in resources:
        if resource == 'stream':
            resource_types = global_types
            prefixes = global_prefixes
        elif isinstance(resource, dict) and resource.get('name') == 'stream':
            resource_types = resource.get('types') or global_types
            prefixes = resource.get('idPrefixes', global_prefixes)
        else:
            continue
        if isinstance(resource_types, str):
            resource_types = [resource_types]
        if isinstance(prefixes, str):
            prefixes = [prefixes]
        if resource_types and media_type not in resource_types:
            continue
        if prefixes and not any('tt1234567'.startswith(str(prefix)) for prefix in prefixes if prefix):
            continue
        return True
    return False


def _fetch_provider(label, manifest_url, kind, imdb_id, season, episode, info=None,
                    search_generation=None, deadline=None, custom_manifest=False):
    """Consulta un proveedor sin poder prolongar la búsqueda global de fuentes."""
    started = time.monotonic()
    cache_key = (manifest_url, str(kind), str(imdb_id),
                 int(season) if season is not None else None,
                 int(episode) if episode is not None else None)

    def _timeout(default):
        if deadline is None:
            return default
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Se alcanzó el límite global de búsqueda de fuentes.')
        # _get() normaliza a segundos enteros; la espera visual sigue limitada
        # por el deadline global aunque una petición ya iniciada siga en segundo plano.
        return max(1, min(int(default), int(remaining)))

    if search_generation is None:
        with _CACHE_LOCK:
            search_generation = _SEARCH_GENERATION

    with _CACHE_LOCK:
        cache_is_current = (search_generation == _SEARCH_GENERATION)
        cached_stream = _STREAM_CACHE.get(cache_key) if cache_is_current else None
        if cached_stream and time.time() < cached_stream[0]:
            return copy.deepcopy(cached_stream[1]), None
        if cached_stream:
            _STREAM_CACHE.pop(cache_key, None)

    try:
        _manifest_base(manifest_url)
        now = time.time()
        with _CACHE_LOCK:
            cached_manifest = _MANIFEST_CACHE.get(manifest_url)
        if not cached_manifest or now - cached_manifest[0] > _MANIFEST_CACHE_TTL:
            manifest = _get(manifest_url, timeout=_timeout(6))
            if not manifest.get('id'):
                raise ValueError('Manifiesto no válido')
            with _CACHE_LOCK:
                _MANIFEST_CACHE[manifest_url] = (time.time(), manifest)
        else:
            manifest = cached_manifest[1]
        media_type = 'series' if kind == 'tv' else 'movie'
        if not _manifest_supports_type(manifest, media_type):
            xbmc.log('[Darky] %s: no ofrece streams de %s; se omite.' % (label, media_type), xbmc.LOGINFO)
            return [], None
        is_comet = str(label or '').strip().lower() == 'comet'
        # Torrentio ya recibe language=spanish y los demás filtros desde su URL.
        # No se vuelve a filtrar aquí por etiquetas es-ES: muchos streams de
        # Torrentio no incluyen metadatos de idioma aunque el addon esté
        # configurado para buscar en español. Se aceptan todos los streams que
        # devuelva Torrentio y se mantiene el filtro estricto para los demás.
        provider_name = str(label or '').strip().lower()
        manifest_host = (urllib.parse.urlsplit(manifest_url).hostname or '').lower()
        is_notorrent2 = manifest_host == 'addon.notorrent2.workers.dev'
        is_darklassics = (provider_name == 'darklassics' or
                          (is_notorrent2 and provider_name != 'darkcoleccion'))
        is_darkcoleccion = (provider_name == 'darkcoleccion' or
                            (is_notorrent2 and not is_darklassics))
        is_torrentio = ('torrentio' in provider_name or
                        manifest_host == 'torrentio.strem.fun' or
                        manifest_host.endswith('.torrentio.strem.fun'))
        stream_url = _stream_url(manifest_url, kind, imdb_id, season, episode, kodi=is_comet)
        data = _get(stream_url, timeout=_timeout(25 if is_comet else 14))
        found = []
        streams_value = data.get('streams')
        raw_streams = [item for item in (streams_value or []) if isinstance(item, dict)]
        if is_torrentio and not isinstance(streams_value, list):
            xbmc.log('[Darky] Torrentio: la respuesta JSON no contiene una lista streams (claves=%s).' %
                     ','.join(sorted(str(key) for key in data.keys())), xbmc.LOGWARNING)
        configured_service = _service_from_manifest_url(manifest_url)
        configured_debrid = _manifest_uses_debrid(manifest_url, label, configured_service)
        discarded_language = 0
        for item in raw_streams:
            entry = dict(item)
            if is_torrentio:
                language_ok = True
            else:
                language_ok = (_comet_spanish_es_stream_ok(entry) if is_comet
                               else _spanish_es_stream_ok(entry))
            if not language_ok:
                discarded_language += 1
                continue
            entry['_provider'] = label
            entry['_configured_debrid'] = configured_service
            entry['_uses_debrid'] = configured_debrid
            entry['_custom_manifest'] = bool(custom_manifest)
            entry['_is_torrentio'] = bool(is_torrentio)
            entry['_is_darklassics'] = bool(is_darklassics)
            entry['_is_darkcoleccion'] = bool(is_darkcoleccion)
            found.append(entry)

        # Una tarea de una búsqueda anterior puede terminar después del límite.
        # No debe volver a introducir resultados antiguos en la caché de la nueva.
        with _CACHE_LOCK:
            if search_generation == _SEARCH_GENERATION:
                ttl = _STREAM_CACHE_TTL if found else _EMPTY_STREAM_CACHE_TTL
                _STREAM_CACHE[cache_key] = (time.time() + ttl, copy.deepcopy(found))
                if len(_STREAM_CACHE) > 160:
                    for old_key in list(_STREAM_CACHE.keys())[:40]:
                        _STREAM_CACHE.pop(old_key, None)
        if is_torrentio:
            xbmc.log('[Darky] %s: %d fuentes recibidas; filtro local de idioma desactivado (language=spanish en URL) (%.2fs)' %
                     (label, len(found), time.monotonic() - started), xbmc.LOGINFO)
        else:
            xbmc.log('[Darky] %s: %d fuentes castellano/es-ES; %d descartadas por idioma no confirmado (%.2fs)' %
                     (label, len(found), discarded_language, time.monotonic() - started), xbmc.LOGINFO)
        return found, None
    except Exception as exc:
        message = '%s: %s' % (label, exc)
        xbmc.log('[Darky] %s (%.2fs)' % (message, time.monotonic() - started), xbmc.LOGWARNING)
        return [], message


def _fetch_telegram(info, season=None, episode=None):
    """Consulta Telegram en un hilo paralelo al resto de proveedores."""
    started = time.monotonic()
    try:
        from resources.lib.telegram_bridge import bridge
        state = bridge.auth_state()
        if state != 'ready':
            xbmc.log('[Darky][TELEGRAM] Se omite la búsqueda: TDLib no está Ready (%s).' % state, xbmc.LOGINFO)
            return [], None
        from resources.lib.telegram_resolver import resolve as telegram_resolve
        found = telegram_resolve(info, season, episode) or []
        for item in found:
            item.setdefault('type', 'telegram')
        xbmc.log('[Darky][TELEGRAM] Fuentes encontradas: %d (%.2fs)' %
                 (len(found), time.monotonic() - started), xbmc.LOGINFO)
        return found, None
    except Exception as exc:
        message = 'Telegram: %s' % exc
        xbmc.log('[Darky][TELEGRAM] Búsqueda no disponible; se continúa con los demás proveedores: %s' %
                 exc, xbmc.LOGWARNING)
        return [], message



def clear_cache():
    """Invalida cachés de manifiestos/fuentes y descarta resultados de búsquedas antiguas."""
    global _SEARCH_GENERATION
    with _CACHE_LOCK:
        _SEARCH_GENERATION += 1
        _MANIFEST_CACHE.clear()
        _STREAM_CACHE.clear()
        _DARKFLIX_RESULT_CACHE.clear()


def _begin_source_search():
    """Limpia solo resultados de streams para que cada pulsación consulte fuentes nuevas."""
    global _SEARCH_GENERATION
    with _CACHE_LOCK:
        _SEARCH_GENERATION += 1
        _STREAM_CACHE.clear()
        return _SEARCH_GENERATION


def _darkflix_cache_key(kind, info, imdb_id=None, season=None, episode=None):
    """Clave estable para reutilizar enlaces tardíos del mismo contenido/capítulo."""
    media_ident = ''
    if isinstance(info, dict):
        media_ident = str(info.get('tmdb_id') or info.get('tmdb') or info.get('id') or '')
    media_ident = media_ident or str(imdb_id or '')
    return (str(kind or '').lower(), media_ident,
            str(season or ''), str(episode or ''))


def _prepare_darkflix_entries(entries, title=None):
    """Normaliza enlaces de ambos grupos DARKFLIX y descarta idiomas no válidos."""
    valid, seen = [], set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get('idioma') or '').strip().casefold() != 'castellano':
            continue
        url = str(entry.get('url') or '')
        if not (url.startswith('mgdk://server/') or url.startswith('darkflix://')):
            continue
        if entry.get('resolver_status') == 'pending' or url in seen:
            continue
        seen.add(url)
        card = dict(entry)
        card['source'] = 'vaqueri'
        card['type'] = 'vaqueri'
        card['_provider'] = 'DARKFLIX'
        display_title = str(title or entry.get('_darkflix_title') or entry.get('title') or '').strip()
        if display_title.upper() == 'DARKFLIX':
            display_title = ''
        card['_darkflix_title'] = display_title
        card['name'] = 'DARKFLIX'
        card['title'] = display_title or 'DARKFLIX'
        valid.append(card)
    return valid


def _remember_darkflix_results(cache_key, entries):
    """Añade resultados a la caché temporal sin borrar enlaces ya válidos."""
    fresh = _prepare_darkflix_entries(entries)
    if not fresh:
        return 0
    now = time.monotonic()
    with _CACHE_LOCK:
        current = _DARKFLIX_RESULT_CACHE.get(cache_key)
        merged, seen = [], set()
        if current and now < current[0]:
            for entry in current[1]:
                url = str(entry.get('url') or '')
                if url and url not in seen:
                    merged.append(copy.deepcopy(entry))
                    seen.add(url)
        for entry in fresh:
            url = str(entry.get('url') or '')
            if url and url not in seen:
                merged.append(copy.deepcopy(entry))
                seen.add(url)
        _DARKFLIX_RESULT_CACHE[cache_key] = (now + _DARKFLIX_RESULT_CACHE_TTL, merged)
        if len(_DARKFLIX_RESULT_CACHE) > 120:
            for old_key, old_value in list(_DARKFLIX_RESULT_CACHE.items()):
                if now >= old_value[0]:
                    _DARKFLIX_RESULT_CACHE.pop(old_key, None)
            if len(_DARKFLIX_RESULT_CACHE) > 120:
                for old_key in list(_DARKFLIX_RESULT_CACHE.keys())[:40]:
                    _DARKFLIX_RESULT_CACHE.pop(old_key, None)
    return len(fresh)


def _cache_darkflix_late(entries, cache_key, title, info, season, episode, provider):
    """Guarda respuestas recibidas después del límite de 10 s del selector."""
    cards = _prepare_darkflix_entries(entries, title)
    if not cards:
        return
    if str(cache_key[0]).lower() == 'tv':
        try:
            cards, rejected = _filter_series_identity(cards, info, season, episode)
        except Exception:
            rejected = 0
        if rejected:
            xbmc.log('[Darky][DARKFLIX] %s tardío: %d enlaces incompatibles descartados.' %
                     (provider, rejected), xbmc.LOGINFO)
    stored = _remember_darkflix_results(cache_key, cards)
    if stored:
        xbmc.log('[Darky][DARKFLIX] Guardados %d enlaces tardíos de %s para la siguiente apertura.' %
                 (stored, provider), xbmc.LOGINFO)


def _darkflix_future_done(future, cache_key, title, info, season, episode, provider):
    try:
        found = future.result() or []
        _cache_darkflix_late(found, cache_key, title, info, season, episode, provider)
    except Exception as exc:
        xbmc.log('[Darky][DARKFLIX] Respuesta tardía de %s descartada: %s' %
                 (provider, exc), xbmc.LOGDEBUG)


def _fetch_vaqueri(info, season=None, episode=None, deadline=None):
    """Consulta MGDK y cuatro fuentes adicionales, solo en castellano de España."""
    started = time.monotonic()
    try:
        from resources.lib import darkflix_mgdk as mgdk
        from resources.lib import darkflix_extra as extra
        from resources.lib import darkflix_network as network
        try:
            mgdk.clear_search_cache()
        except Exception as cache_exc:
            xbmc.log('[Darky][DARKFLIX] No se pudo limpiar la caché: %s' % cache_exc, xbmc.LOGDEBUG)
        if not isinstance(info, dict):
            return [], None
        item = dict(info)
        tmdb_id = item.get('tmdb_id') or item.get('tmdb') or item.get('id')
        if not tmdb_id:
            return [], 'DARKFLIX: falta el identificador TMDb.'
        item['tmdb_id'] = int(str(tmdb_id).split('.')[0])
        if season is not None and episode is not None:
            item['season'], item['episode'] = int(season), int(episode)
        if season is not None:
            darkflix_title = (item.get('name') or item.get('original_name') or
                              item.get('title') or item.get('original_title') or '')
        else:
            darkflix_title = (item.get('title') or item.get('original_title') or
                              item.get('name') or item.get('original_name') or '')
        darkflix_title = str(darkflix_title or '').strip()

        # Clave de caché por episodio. Las respuestas que terminen después del
        # límite visual también se guardan mediante callbacks, sin bloquear Kodi.
        cache_kind = 'tv' if season is not None and episode is not None else 'movie'
        cache_key = _darkflix_cache_key(cache_kind, item, None, season, episode)

        def cache_extra_partial(partial):
            _cache_darkflix_late(partial, cache_key, darkflix_title, item,
                                 season, episode, 'proveedor adicional')

        pool = ThreadPoolExecutor(max_workers=2)
        def load_mgdk():
            with network.presupuesto_sondeo(deadline, None, max_request=4.5):
                return mgdk.servers(item, series=item if season is not None and episode is not None else None) or []
        def load_extra():
            return extra.search_all(item, season, episode, deadline=deadline,
                                    on_result=cache_extra_partial) or []

        mgdk_future = pool.submit(load_mgdk)
        extra_future = pool.submit(load_extra)
        futures = {mgdk_future: 'MGDK', extra_future: 'PelisflixHD/SeriesFlix/Dondever/PelisGO'}
        for future, label in futures.items():
            future.add_done_callback(
                lambda completed, provider=label: _darkflix_future_done(
                    completed, cache_key, darkflix_title, item, season, episode, provider
                )
            )

        remaining = max(0.0, deadline - time.monotonic()) if deadline is not None else 9.5
        done, pending = wait(tuple(futures), timeout=remaining, return_when=ALL_COMPLETED)
        for future in pending:
            future.cancel()
        found = []
        for future, label in futures.items():
            if future not in done or future.cancelled():
                continue
            try:
                found.extend(future.result() or [])
            except Exception as source_exc:
                xbmc.log('[Darky][DARKFLIX] %s: %s' % (label, source_exc), xbmc.LOGDEBUG)
        pool.shutdown(wait=False)

        valid = _prepare_darkflix_entries(found, darkflix_title)
        if cache_kind == 'tv':
            valid, rejected = _filter_series_identity(valid, item, season, episode)
            if rejected:
                xbmc.log('[Darky][DARKFLIX] Filtro de identidad interno: %d descartados; %d conservados.' %
                         (rejected, len(valid)), xbmc.LOGINFO)
        _remember_darkflix_results(cache_key, valid)
        xbmc.log('[Darky][DARKFLIX] %d servidores castellano (%.2fs)' % (len(valid), time.monotonic()-started), xbmc.LOGINFO)
        return valid, None
    except Exception as exc:
        xbmc.log('[Darky][DARKFLIX] Error: %s' % exc, xbmc.LOGWARNING)
        return [], 'DARKFLIX: %s' % exc


def _notorrent_manifest_label(kind, info):
    """Elige la etiqueta de Notorrent2 según el tipo y el año real del contenido.

    Darklassics: películas de 1910 a 1979, tanto desde Clásicas como desde
    cualquier otra sección o búsqueda general.
    Darkcoleccion: películas de 1980 a 2015 y series de cualquier año.
    El marcador _darky_classics conserva el nombre Darklassics dentro de la
    sección dedicada, pero el filtro de semillas se controla aparte en fetch().
    """
    if not isinstance(info, dict):
        return None

    if info.get('_darky_classics'):
        return 'Darklassics'

    media_kind = str(kind or '').strip().lower()
    if media_kind in ('tv', 'tvshow', 'series'):
        return 'Darkcoleccion'
    if media_kind != 'movie':
        return None

    # TMDb suele entregar release_date en películas. Se aceptan también los
    # nombres alternativos usados por fichas y resultados de búsqueda, y se
    # inspeccionan metadatos anidados como respaldo si la ficha es parcial.
    date_keys = (
        'release_date', 'releaseDate', 'year', 'release_year', 'premiered',
        'premiere_date', 'original_release_date', 'air_date', 'date',
        'first_air_date', 'firstAirDate',
    )
    nested_keys = ('details', 'metadata', 'item', 'seed', 'tmdb')
    candidates = []
    visited = set()

    def collect(data, depth=0):
        if not isinstance(data, dict) or id(data) in visited or depth > 2:
            return
        visited.add(id(data))
        for key in date_keys:
            value = data.get(key)
            if value not in (None, '', 0):
                candidates.append(value)
        for key in nested_keys:
            child = data.get(key)
            if isinstance(child, dict):
                collect(child, depth + 1)

    collect(info)
    for value in candidates:
        match = re.search(r'(?<!\d)(19\d{2}|20\d{2})(?!\d)', str(value))
        if not match:
            continue
        year = int(match.group(1))
        if 1910 <= year <= 1979:
            return 'Darklassics'
        if 1980 <= year <= 2015:
            return 'Darkcoleccion'
        return None
    return None


def fetch(kind, imdb_id, season=None, episode=None, info=None):
    """Busca fuentes en paralelo; termina al completar todos o al llegar a 10 segundos."""
    started = time.monotonic()
    deadline = started + _SOURCE_SEARCH_TIMEOUT
    search_generation = _begin_source_search()
    manifests = _all_manifests()
    is_classics_search = isinstance(info, dict) and bool(info.get('_darky_classics'))
    notorrent2_url = 'https://addon.notorrent2.workers.dev/manifest.json'
    notorrent_label = _notorrent_manifest_label(kind, info)
    if notorrent_label:
        # El manifiesto solo se consulta cuando el tipo/año del contenido
        # corresponde; el alias cambia entre Darklassics y Darkcoleccion.
        if not any(url == notorrent2_url for _label, url, _custom in manifests):
            manifests.append((notorrent_label, notorrent2_url, False))
    results, errors = [], []
    tasks = {}
    try:
        import xbmcaddon
        addon = xbmcaddon.Addon()
        telegram_enabled = str(addon.getSetting('telegram_enabled') or 'true').strip().lower() in ('true', '1', 'yes')
    except Exception:
        telegram_enabled = False
    include_telegram = telegram_enabled and kind == 'movie' and isinstance(info, dict) and bool(info)
    if telegram_enabled and kind != 'movie':
        xbmc.log('[Darky][TELEGRAM] Se omite en búsquedas de series: Telegram está reservado para películas.', xbmc.LOGINFO)
    # Limpiar resultados y fichas de DonTorrent en cada pulsación. Se conserva
    # la caché de URLs de descarga ya resueltas para no alterar la reproducción.
    try:
        dontorrent_generation = dontorrent.clear_search_cache()
    except Exception:
        dontorrent_generation = None
    include_dontorrent = dontorrent.enabled()
    include_vaqueri = isinstance(info, dict) and bool(info.get('tmdb_id') or info.get('tmdb') or info.get('id'))
    provider_count = len(manifests) + (1 if include_telegram else 0) + (1 if include_dontorrent else 0) + (1 if include_vaqueri else 0)
    workers = max(1, min(12, provider_count))
    pool = ThreadPoolExecutor(max_workers=workers)
    pending = set()
    timed_out = False
    try:
        if include_telegram:
            future = pool.submit(_fetch_telegram, info, season, episode)
            tasks[future] = 'Telegram'
        for label, url, is_custom_manifest in manifests:
            future = pool.submit(
                _fetch_provider, label, url, kind, imdb_id, season, episode, info,
                search_generation, deadline, is_custom_manifest
            )
            tasks[future] = label
        if include_dontorrent:
            future = pool.submit(dontorrent.fetch, kind, imdb_id, season, episode, info, dontorrent_generation, deadline)
            tasks[future] = 'DonTorrent'
        if include_vaqueri:
            future = pool.submit(_fetch_vaqueri, info, season, episode, deadline)
            tasks[future] = 'DARKFLIX'

        remaining = max(0.0, deadline - time.monotonic())
        done, pending = wait(tuple(tasks.keys()), timeout=remaining, return_when=ALL_COMPLETED)
        timed_out = bool(pending)

        # No esperar al cierre de los hilos: la ventana debe recuperar el control
        # al completar los proveedores o al llegar exactamente al deadline.
        for future in pending:
            future.cancel()
        for future, label in tasks.items():
            if future not in done or future.cancelled():
                continue
            try:
                found, error = future.result()
                results.extend(found)
                if error:
                    errors.append(error)
            except Exception as exc:
                errors.append('%s: %s' % (label, exc))
    finally:
        pool.shutdown(wait=False)

    elapsed = time.monotonic() - started
    if timed_out:
        pending_labels = [tasks.get(future, 'Proveedor') for future in pending]
        xbmc.log('[Darky] Límite de %.1fs alcanzado; se muestran %d fuentes recibidas. Pendientes: %s' %
                 (_SOURCE_SEARCH_TIMEOUT, len(results), ', '.join(pending_labels)), xbmc.LOGINFO)
        # Los proveedores pendientes no son errores. Se omiten también los
        # avisos técnicos de esta tanda para no abrir diálogos de error al usuario.
        errors = []

    xbmc.log('[Darky] Búsqueda completada: %d fuentes de %d proveedores en %.2fs%s' %
             (len(results), len(tasks), elapsed, ' (parcial)' if timed_out else ''), xbmc.LOGINFO)

    if str(kind or '').lower() == 'tv' and isinstance(info, dict):
        before_identity = len(results)
        results, identity_rejected = _filter_series_identity(results, info, season, episode)
        if identity_rejected:
            xbmc.log('[Darky][Series] Filtro de identidad: %d fuentes incompatibles descartadas; %d conservadas.' %
                     (identity_rejected, len(results)), xbmc.LOGINFO)
        elif before_identity:
            xbmc.log('[Darky][Series] Filtro de identidad: no se encontraron contradicciones claras; se conservan %d fuentes.' %
                     len(results), xbmc.LOGDEBUG)

    # Recoge tanto fuentes inmediatas como resultados tardíos que hayan terminado
    # después del límite de búsqueda. La caché no reemplaza enlaces buenos por cero.
    darkflix_key = _darkflix_cache_key(kind, info, imdb_id, season, episode)
    fresh_darkflix = [entry for entry in results if isinstance(entry, dict) and
                      (entry.get('source') == 'vaqueri' or entry.get('type') == 'vaqueri')]
    if fresh_darkflix:
        _remember_darkflix_results(darkflix_key, fresh_darkflix)
    now_mono = time.monotonic()
    recovered = []
    with _CACHE_LOCK:
        cached_darkflix = _DARKFLIX_RESULT_CACHE.get(darkflix_key)
        if cached_darkflix and now_mono < cached_darkflix[0]:
            existing_urls = {str(entry.get('url') or '') for entry in results}
            recovered = [copy.deepcopy(entry) for entry in cached_darkflix[1]
                         if str(entry.get('url') or '') not in existing_urls]
            if recovered:
                results.extend(recovered)
        elif cached_darkflix:
            _DARKFLIX_RESULT_CACHE.pop(darkflix_key, None)
    if recovered:
        xbmc.log('[Darky][DARKFLIX] Recuperadas %d fuentes de la caché de la misma búsqueda/episodio.' %
                 len(recovered), xbmc.LOGINFO)

    def _seed_count(item):
        """Extrae semillas/peers de campos Stremio, incluidos metadatos anidados."""
        seed_keys = {
            'seeders', 'seeder', 'seeds', 'seed', 'numseeders', 'num_seeders',
            'peers', 'peer', 'numpeers', 'num_peers'
        }

        def walk(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    normalized = re.sub(r'[^a-z_]', '', str(key).lower())
                    if normalized in seed_keys and not isinstance(child, (dict, list, tuple)):
                        match = re.search(r'\d+', str(child).replace(',', ''))
                        if match:
                            return int(match.group(0))
                    found = walk(child) if isinstance(child, (dict, list, tuple)) else 0
                    if found:
                        return found
            elif isinstance(value, (list, tuple)):
                for child in value:
                    found = walk(child)
                    if found:
                        return found
            return 0

        count = walk(item)
        if count:
            return count
        text = ' '.join(_text_values(item))
        patterns = (
            r'(?:seeders?|semillas?|seeds?)\s*[:=]?\s*(\d+)',
            r'(?:peers?|peer\s+count)\s*[:=]?\s*(\d+)',
            r'\bS\s*[:=]\s*(\d+)',
            r'[👤🌱🌳]\s*(\d+)'
        )
        for pattern in patterns:
            match = re.search(pattern, text, re.I)
            if match:
                return int(match.group(1))
        return 0

    def _is_torrent_source(item):
        if item.get('_dontorrent'):
            return True
        if item.get('infoHash') or item.get('magnet'):
            return True
        url = str(item.get('url') or '').strip().lower()
        if url.startswith('magnet:') or url.endswith('.torrent'):
            return True
        # Estos proveedores entregan torrents cuando no están configurados
        # con Debrid/TorBox; también aplicarles el mínimo si el hash no viene
        # como campo de primer nivel en su respuesta.
        provider_kind = _source_provider_kind(item)
        if provider_kind in ('torrentio', 'peerflix', 'comet', 'darky') and not _is_debrid_source(item):
            return True
        return False

    def _is_debrid_source(item):
        # Los manifests personalizados con TorBox/Debrid también van en el
        # primer bloque, aunque el addon no exponga el código TB/RD/AD en el stream.
        return _item_uses_debrid(item)

    def rank(item):
        text = ' '.join(str(item.get(k) or '') for k in ('name', 'title', 'description')).lower()
        # Torrentio ya limita el idioma desde su manifest URL; no aplicar de
        # nuevo la detección local ni penalizar sus resultados en el orden.
        is_torrentio = bool(item.get('_is_torrentio')) or 'torrentio' in str(item.get('_provider') or '').lower()
        spanish = True if is_torrentio else _spanish_es_stream_ok(item)
        quality = 0
        for token, score in (('2160p', 4), ('4k', 4), ('1080p', 3), ('720p', 2), ('480p', 1)):
            if token in text:
                quality = max(quality, score)
        # Orden fijo:
        # 0 Torrentio Debrid/TorBox, 1 Peerflix Debrid/TorBox,
        # 2 manifests personalizados Debrid/TorBox, 3 torrents por semillas,
        # 4 DonTorrent, 5 DARKFLIX y 6 Telegram.
        # Así los manifests añadidos desde Ajustes quedan justo debajo de las
        # dos parejas Debrid internas, sin mezclarse con los torrents normales.
        if item.get('_dontorrent'):
            group = 4
        elif item.get('source') == 'vaqueri' or item.get('type') == 'vaqueri':
            group = 5
        elif item.get('type') == 'telegram':
            group = 6
        elif _is_debrid_source(item):
            provider_kind = _source_provider_kind(item)
            if provider_kind == 'torrentio':
                group = 0
            elif provider_kind == 'peerflix':
                group = 1
            else:
                group = 2
        else:
            # Los torrents sin Debrid se ordenan por semillas de mayor a menor.
            group = 3
        seeds = _seed_count(item) if group == 3 else 0
        return (group, -seeds, not spanish, -quality)

    if is_classics_search:
        # En Clásicas solo se muestran torrents con al menos cinco semillas/peers.
        # Darklassics, DARKFLIX y cualquier resultado Debrid/TorBox son excepciones
        # explícitas; esta regla no se ejecuta en Películas, Series u otras secciones.
        filtered_results = []
        hidden_low_seed = 0
        for item in results:
            is_darklassics = bool(item.get('_is_darklassics'))
            is_darkflix = (item.get('source') == 'vaqueri' or item.get('type') == 'vaqueri')
            if is_darklassics or is_darkflix or _is_debrid_source(item):
                filtered_results.append(item)
                continue
            if _is_torrent_source(item) and _seed_count(item) < 5:
                hidden_low_seed += 1
                continue
            filtered_results.append(item)
        results = filtered_results
        xbmc.log('[Darky][Clásicas] Filtro mínimo 5 semillas/peers: %d torrents ocultos; %d enlaces conservados.' %
                 (hidden_low_seed, len(results)), xbmc.LOGINFO)

    results.sort(key=rank)
    return results, errors


def _magnet(item):
    info_hash = (item.get('infoHash') or '').strip()
    if not re.match(r'^[a-fA-F0-9]{40}$', info_hash):
        return ''
    title = item.get('title') or item.get('name') or 'Darky'
    parts = [
        'xt=urn:btih:' + info_hash,
        'dn=' + urllib.parse.quote(title)
    ]
    for source in item.get('sources') or []:
        if isinstance(source, str) and source.startswith('tracker:'):
            tracker = source[8:]
            if tracker.startswith(('udp://', 'http://', 'https://')):
                parts.append('tr=' + urllib.parse.quote(tracker, safe=''))
    return 'magnet:?' + '&'.join(parts)



def _prepare_elementum_resolve_timeout(seconds=30):
    """Aplica temporalmente el timeout de resolución de magnet de Elementum.

    Se guarda el valor original y se restaura desde ui.py cuando Elementum
    inicia vídeo o cuando vence/cancela la espera de DARKY.
    """
    window = xbmcgui.Window(10000)
    try:
        import xbmcaddon
        elementum = xbmcaddon.Addon('plugin.video.elementum')
        previous = str(elementum.getSetting('magnet_resolve_timeout') or '').strip()
        if not previous:
            xbmc.log('[Darky][Elementum] Esta versión no expone magnet_resolve_timeout; se aplicará el límite de espera de DARKY.', xbmc.LOGWARNING)
            return False
        if window.getProperty('darky.elementum_timeout_restore_pending') != 'true':
            window.setProperty('darky.elementum_timeout_previous', previous)
            window.setProperty('darky.elementum_timeout_restore_pending', 'true')
        elementum.setSetting('magnet_resolve_timeout', str(int(seconds)))
        xbmc.log('[Darky][Elementum] Timeout temporal de resolución configurado a %d segundos (valor anterior: %s).' % (int(seconds), previous), xbmc.LOGINFO)
        return True
    except Exception as exc:
        xbmc.log('[Darky][Elementum] No se pudo configurar el timeout interno: %s' % exc, xbmc.LOGWARNING)
        return False


def restore_elementum_resolve_timeout():
    """Restaura el timeout de Elementum que tenía el usuario antes de DARKY."""
    window = xbmcgui.Window(10000)
    if window.getProperty('darky.elementum_timeout_restore_pending') != 'true':
        return False
    previous = window.getProperty('darky.elementum_timeout_previous')
    try:
        import xbmcaddon
        elementum = xbmcaddon.Addon('plugin.video.elementum')
        if previous:
            elementum.setSetting('magnet_resolve_timeout', previous)
            xbmc.log('[Darky][Elementum] Timeout original restaurado: %s segundos.' % previous, xbmc.LOGINFO)
        return True
    except Exception as exc:
        xbmc.log('[Darky][Elementum] No se pudo restaurar el timeout original: %s' % exc, xbmc.LOGWARNING)
        return False
    finally:
        window.clearProperty('darky.elementum_timeout_previous')
        window.clearProperty('darky.elementum_timeout_restore_pending')


def _play_elementum(uri, kind, tmdb_id, darkytorrent_compat=False):
    """Entrega un magnet o torrent a Elementum y deja que gestione el playback.

    DonTorrent usa el mismo contrato de Elementum que DarkyTorrent: uri local nativa,
    sin prefijo file://. Se puede probar doresume=never de forma aislada para este
    proveedor, sin cambiar el lanzamiento de Torrentio, Peerflix o Stremio.
    """
    if not uri:
        return False
    if not xbmc.getCondVisibility('System.HasAddon(plugin.video.elementum)'):
        xbmcgui.Dialog().ok(
            'Darky',
            'Para reproducir torrents sin Debrid necesitas instalar y activar '
            'Elementum en Kodi.'
        )
        return False

    _prepare_elementum_resolve_timeout(30)
    xbmcgui.Window(10000).setProperty('darky.elementum_launching', 'true')

    plugin_url = 'plugin://plugin.video.elementum/play?uri=' + urllib.parse.quote(uri, safe='')
    # Torrentio, Peerflix y Stremio ya usaban doresume=never. Se añade ahora
    # también a DonTorrent, que conserva su ruta local nativa y PlayMedia normal.
    plugin_url += '&doresume=never'
    xbmc.log('[Darky] Lanzando Elementum%s: %s' % (
        ' (compatibilidad DarkyTorrent/DonTorrent)' if darkytorrent_compat else '',
        plugin_url), xbmc.LOGINFO)
    try:
        if darkytorrent_compat:
            # Reproduce el flujo probado en DarkyTorrent: Elementum recibe en uri
            # la ruta local nativa y aplica su propio doresume=false por defecto.
            xbmc.executebuiltin('PlayMedia(%s)' % plugin_url)
        else:
            xbmc.executebuiltin('PlayMedia(%s,noresume)' % plugin_url)
        return True
    except Exception as exc:
        xbmcgui.Window(10000).clearProperty('darky.elementum_launching')
        restore_elementum_resolve_timeout()
        xbmc.log('[Darky] No se pudo iniciar Elementum: %s' % exc, xbmc.LOGERROR)
        xbmcgui.Dialog().notification(
            'Darky', 'No se pudo iniciar Elementum.',
            xbmcgui.NOTIFICATION_ERROR, 5000
        )
        return False


def _is_torrent_url(url):
    value = str(url or '').strip().lower()
    if value.startswith('magnet:'):
        return True
    if not value.startswith(('http://', 'https://')):
        return False
    path = urllib.parse.urlsplit(value).path
    return path.endswith('.torrent')


def _proxy_darkflix_hls(stream_url):
    """Impide que cualquier resolvedor entregue HLS externo directamente a Kodi."""
    if not isinstance(stream_url, str) or not stream_url:
        return stream_url
    raw_url, separator, options = stream_url.partition('|')
    if raw_url.startswith(('http://127.0.0.1:', 'https://127.0.0.1:')):
        return stream_url
    parsed = urllib.parse.urlsplit(raw_url)
    decoded = urllib.parse.unquote(raw_url).lower()
    path = (parsed.path or '').lower()
    is_hls = (path.endswith(('.m3u8', '.m3u')) or '.m3u8' in decoded or
              '/engine/hls' in path or '/hls/' in path or '/manifest' in path)
    if not is_hls:
        return stream_url
    headers = dict(urllib.parse.parse_qsl(options, keep_blank_values=True)) if separator else {}
    if not any(str(key).lower() == 'user-agent' for key in headers):
        headers['User-Agent'] = USER_AGENT
    from resources.lib import darkflix_hls_proxy
    local_url = darkflix_hls_proxy.start(raw_url, headers)
    xbmc.log('[Darky][DARKFLIX] HLS encaminado al proxy local (%s).' %
             (urllib.parse.urlsplit(raw_url).hostname or 'CDN'), xbmc.LOGINFO)
    return local_url


def _darkflix_playback(stream_url, title):
    """Prepara el elemento DARKFLIX; HLS externo usa InputStream Adaptive."""
    if not isinstance(stream_url, str) or not stream_url:
        raise ValueError('DARKFLIX devolvió una URL vacía')

    raw_url, separator, options = stream_url.partition('|')
    headers = dict(urllib.parse.parse_qsl(options, keep_blank_values=True)) if separator else {}
    parsed = urllib.parse.urlsplit(raw_url)
    path = (parsed.path or '').lower()
    decoded = urllib.parse.unquote(raw_url).lower()
    is_hls = (path.endswith(('.m3u8', '.m3u')) or '.m3u8' in decoded or
              '/engine/hls' in path or '/hls/' in path or '/manifest' in path or
              str(headers.get('ext') or '').lower() in ('.m3u8', 'm3u8'))

    # Las URLs locales solo se conservan para formatos especiales que ya han
    # necesitado transformación del resolvedor (por ejemplo PNG+TS).
    is_local_proxy = raw_url.startswith(('http://127.0.0.1:', 'https://127.0.0.1:'))
    if not is_hls or is_local_proxy:
        list_item = xbmcgui.ListItem(label=title, path=stream_url)
        list_item.setInfo('video', {'title': title})
        return stream_url, list_item

    if not any(str(key).lower() == 'user-agent' for key in headers):
        headers['User-Agent'] = USER_AGENT
    # ext es una opción de Kodi para identificar el formato, no una cabecera HTTP.
    adaptive_headers = {key: value for key, value in headers.items()
                        if str(key).lower() != 'ext'}
    encoded_headers = urllib.parse.urlencode(adaptive_headers)

    list_item = xbmcgui.ListItem(label=title, path=raw_url)
    list_item.setInfo('video', {'title': title})
    list_item.setMimeType('application/vnd.apple.mpegurl')
    list_item.setContentLookup(False)
    list_item.setProperty('inputstream', 'inputstream.adaptive')
    list_item.setProperty('inputstream.adaptive.manifest_type', 'hls')
    list_item.setProperty('inputstream.adaptive.manifest_headers', encoded_headers)
    list_item.setProperty('inputstream.adaptive.stream_headers', encoded_headers)
    xbmc.log('[Darky][DARKFLIX] HLS directo con InputStream Adaptive: %s' %
             (parsed.hostname or 'servidor HLS'), xbmc.LOGINFO)
    return raw_url, list_item


def play(item, kind, tmdb_id, player=None):
    """Streams Telegram, Debrid y torrents Elementum desde el reproductor Kodi."""
    player = player or xbmc.Player()

    # DonTorrent obtiene un torrent protegido y entrega a Elementum la ruta nativa.
    if isinstance(item, dict) and item.get('_dontorrent'):
        if not xbmc.getCondVisibility('System.HasAddon(plugin.video.elementum)'):
            xbmcgui.Dialog().ok(
                'Darky',
                'Para reproducir DonTorrent necesitas instalar y activar Elementum en Kodi.'
            )
            return False
        try:
            torrent_uri = dontorrent.resolve_download(item)
            return _play_elementum(torrent_uri, kind, tmdb_id, darkytorrent_compat=True)
        except Exception as exc:
            xbmc.log('[Darky] DonTorrent: error preparando el torrent: %s' % exc, xbmc.LOGERROR)
            xbmcgui.Dialog().ok('DonTorrent', str(exc))
            return False
    if item.get('type') == 'telegram':
        try:
            from resources.lib import telegram_service
            file_id = int(item.get('file_id') or str(item.get('url') or '').replace('telegram://', '') or 0)
            if not file_id:
                raise ValueError('Identificador de archivo de Telegram no válido')
            name = item.get('file_name') or item.get('name') or 'Telegram video'
            stream_url = telegram_service.start_stream(
                file_id, name, int(item.get('size') or 0),
                str(item.get('persistent_id') or ''),
                int(item.get('chat_id') or 0), int(item.get('message_id') or 0)
            )
            list_item = xbmcgui.ListItem(label=name, path=stream_url)
            list_item.setInfo('video', {'title': name})
            player.play(stream_url, list_item, windowed=False)
            xbmc.log('[Darky][TELEGRAM] Reproducción iniciada: %s' % name, xbmc.LOGINFO)
            return True
        except Exception as exc:
            xbmc.log('[Darky][TELEGRAM] Error al iniciar reproducción: %s' % exc, xbmc.LOGERROR)
            xbmcgui.Dialog().notification('Darky', 'No se pudo reproducir la fuente de Telegram.', xbmcgui.NOTIFICATION_ERROR, 5000)
            return False
    if item.get('source') == 'vaqueri' or item.get('type') == 'vaqueri':
        try:
            source_url = str(item.get('url') or '')
            if source_url.startswith('darkflix://'):
                from resources.lib import darkflix_extra as extra
                stream_url = extra.resolve(source_url)
            else:
                from resources.lib import darkflix_mgdk as mgdk
                stream_url = mgdk.resolve(source_url)
            if not stream_url:
                raise RuntimeError('DARKFLIX no devolvió un enlace reproducible')
            title = item.get('title') or item.get('name') or 'DARKFLIX Castellano'
            # Únicamente DARKFLIX usa InputStream Adaptive en HLS externo.
            # Torrentio, Peerflix, COMET, Telegram y el resto mantienen su ruta.
            play_url, list_item = _darkflix_playback(stream_url, title)
            player.play(play_url, list_item, windowed=False)
            xbmc.log('[Darky][DARKFLIX] Reproducción iniciada: %s' % title, xbmc.LOGINFO)
            return True
        except Exception as exc:
            xbmc.log('[Darky][DARKFLIX] Error al reproducir: %s' % exc, xbmc.LOGERROR)
            xbmcgui.Dialog().notification('DARKFLIX', 'No se pudo reproducir este servidor.', xbmcgui.NOTIFICATION_ERROR, 5000)
            return False

    direct = str(item.get('url') or '').strip()

    # 1. Priorizar siempre enlaces HTTP/HTTPS directos (Debrid) antes que infoHash
    if direct.startswith(('http://', 'https://')) and not _is_torrent_url(direct):
        try:
            title = item.get('title') or item.get('name') or 'Darky Stream'
            play_url = '%s|User-Agent=%s' % (direct, urllib.parse.quote(USER_AGENT))
            # Usar la API nativa de Kodi con ListItem para conservar los
            # metadatos y el comportamiento de reproducción a pantalla completa.
            player_item = xbmcgui.ListItem(label=title, path=play_url)
            player_item.setInfo('video', {'title': title})
            player.play(play_url, player_item, windowed=False)
            return True
        except Exception as exc:
            xbmc.log('[Darky] Error reproduciendo enlace directo: %s' % exc, xbmc.LOGERROR)
            xbmcgui.Dialog().notification(
                'Darky', 'No se pudo abrir el enlace Debrid.',
                xbmcgui.NOTIFICATION_ERROR, 5000
            )
            return False

    # 2. Si no hay URL directa HTTP, tratar como torrent P2P mediante Elementum
    magnet = _magnet(item)
    if magnet:
        return _play_elementum(magnet, kind, tmdb_id)

    if direct.startswith('magnet:') or _is_torrent_url(direct):
        return _play_elementum(direct, kind, tmdb_id)

    xbmcgui.Dialog().notification(
        'Darky', 'Esta fuente no contiene un enlace reproducible.',
        xbmcgui.NOTIFICATION_INFO, 4000
    )
    return False


def _service_from_manifest_url(url):
    """Identifica el servicio Debrid configurado en la ruta o en JSON base64."""
    try:
        parsed = urllib.parse.urlsplit(url)
        config_text = urllib.parse.unquote((parsed.path or '') + '|' + (parsed.query or '')).lower()
        for key, code in (('torbox', 'TB'), ('alldebrid', 'AD'), ('realdebrid', 'RD')):
            if re.search(r'(?:^|[|/?&])%s=' % key, config_text):
                return code
        path = parsed.path
        for segment in reversed(path.split('/')):
            if len(segment) < 12:
                continue
            padded = segment + ('=' * ((4 - len(segment) % 4) % 4))
            try:
                decoded = base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8')
                config = json.loads(decoded)
            except Exception:
                continue
            if not isinstance(config, dict):
                continue
            services = config.get('debridServices') or config.get('debridService') or []
            if isinstance(services, str):
                services = [services]
            text = ' '.join(str(x) for x in services).lower().replace('_', '').replace('-', '')
            if 'torbox' in text:
                return 'TB'
            if 'alldebrid' in text:
                return 'AD'
            if 'realdebrid' in text:
                return 'RD'
    except Exception:
        pass
    return ''


def _manifest_uses_debrid(url, label='', service=''):
    """Detecta cuentas Debrid/TorBox configuradas en la URL o nombre del addon."""
    if service:
        return True
    try:
        text = urllib.parse.unquote(str(url or '')).lower()
    except Exception:
        text = str(url or '').lower()
    text += ' ' + str(label or '').lower()
    return any(token in text for token in (
        'torbox', 'realdebrid', 'real-debrid', 'alldebrid', 'all-debrid', 'debrid'
    ))


def _text_values(value):
    """Devuelve textos de los campos de un stream, incluidos metadatos anidados."""
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, (dict, list, tuple)):
                found.extend(_text_values(child))
            elif isinstance(child, (str, int, float)):
                found.append(str(child))
    elif isinstance(value, (list, tuple)):
        for child in value:
            found.extend(_text_values(child))
    elif isinstance(value, str):
        found.append(value)
    return found



# Comprobación tolerante de identidad para evitar mezclar series con títulos
# que comparten una parte (por ejemplo, "9-1-1", "9-1-1 Nashville" y
# "9-1-1 Lone Star"). Solo descarta cuando hay una contradicción reconocible;
# si el proveedor no informa del título, conserva el resultado.
_IDENTITY_STRONG_SERIES_KEYS = {
    'series_name', 'seriesname', 'series_title', 'seriestitle',
    'show_name', 'showname', 'show_title', 'showtitle',
    'program_name', 'programname', 'program_title', 'programtitle',
    'tvshow_title', 'tvshowtitle', 'tvshow_name', 'tvshowname',
    'original_series_title', 'original_show_title', 'parent_title', 'parenttitle',
}
_IDENTITY_TEXT_KEYS = {
    'name', 'title', 'description', 'filename', 'file_name', 'videofilename',
    'episode_name', 'episodename', 'episode_title', 'episodetitle',
    'episode_original_title', 'original_episode_title', 'chapter_title', 'caption',
    'releaseinfo', 'release_info', 'foldername', 'folder_name', 'path', 'file',
    'video_file_name', 'series_name', 'seriesname', 'series_title', 'seriestitle',
    'show_name', 'showname', 'show_title', 'showtitle', 'program_name',
    'programname', 'program_title', 'programtitle', 'tvshow_title',
    'tvshowtitle', 'tvshow_name', 'tvshowname', 'original_series_title',
    'original_show_title', 'parent_title', 'parenttitle',
}
_SERIES_SPINOFF_PHRASES = (
    'nashville', 'lone star', 'miami', 'new york', 'los angeles',
    'special victims unit', 'svu', 'hawaii', 'vegas', 'las vegas',
    'international', 'cyber', 'origins', 'legacy', 'next generation',
    'boston', 'chicago', 'london', 'tokyo', 'paris', 'atlanta',
    'san francisco', 'new orleans', 'young', 'junior', 'uk', 'us',
    'beyond', 'rescue', 'spin off', 'spinoff', 'fire', 'med', 'pd',
    'feds', 'most wanted', 'toronto', 'daryl dixon', 'dead city', 'world beyond',
    'house of the dragon', 'house of dragon', 'the bad batch', 'strange new worlds',
    'new blood', 'newblood', 'resurrection', 'rebirth', 'the original',
    'original sin', 'the originals', 'the next generation', 'the revival',
    'revival', 'reboot', 'returns', 'return', 'bloodline', 'first generation',
)
_IDENTITY_RELEASE_NOISE = {
    'web', 'dl', 'rip', 'webdl', 'webrip', 'bluray', 'brrip', 'bdrip', 'dvdrip',
    'hdtv', 'uhd', '4k', '8k', '2160p', '1080p', '720p', '480p', '360p',
    'x264', 'x265', 'h264', 'h265', 'hevc', 'avc', 'hdr', 'hdr10', 'dv', 'p', 'k', 'x',
    'aac', 'ac3', 'eac3', 'dts', 'ddp', 'atmos', 'proper', 'repack',
    'remux', 'extended', 'proper', 'dual', 'audio', 'spa', 'esp', 'cast',
    'castellano', 'spanish', 'english', 'multi', 'subs', 'sub', 'es', 'eng',
    'amzn', 'nf', 'dsnp', 'hmax', 'atvp', 'hulu', 'xvid', '10bit', '8bit',
    'episode', 'episodes', 'episodio', 'episodios', 'chapter', 'chapters',
    'capitulo', 'capitulos', 'season', 'temporada', 'complete', 'series',
}
_SERIES_EPISODE_PATTERNS = (
    re.compile(r'(?i)(?<![a-z0-9])s\s*0*(\d{1,2})\s*[._ -]*e\s*0*(\d{1,3})(?!\d)'),
    re.compile(r'(?i)(?<!\d)0*(\d{1,2})\s*[xх]\s*0*(\d{1,3})(?!\d)'),
    re.compile(r'(?i)\b(?:season|temporada)\s*0*(\d{1,2})\D{0,12}(?:episode|episodio|cap[ií]tulo)\s*0*(\d{1,3})'),
)


def _identity_tokens(value):
    """Normaliza acentos, puntuación y separadores sin perder números."""
    try:
        import unicodedata
        value = unicodedata.normalize('NFKD', str(value or ''))
        value = ''.join(ch for ch in value if not unicodedata.combining(ch))
    except Exception:
        value = str(value or '')
    value = value.lower()
    # Separa números pegados a letras (por ejemplo 911Nashville -> 911 Nashville)
    # sin romper códigos habituales que empiezan por letras (x264, h265).
    value = re.sub(r'(?<=\d)(?=[a-z])', ' ', value)
    return re.findall(r'[a-z0-9]+', value)


def _identity_aliases(info, keys):
    found = []
    if not isinstance(info, dict):
        return found

    def add(value):
        if isinstance(value, str):
            value = value.strip()
            tokens = _identity_tokens(value)
            if tokens and len(''.join(tokens)) >= 2 and value not in found:
                found.append(value)
        elif isinstance(value, dict):
            for k in ('title', 'name', 'iso_639_1'):
                if value.get(k) and k != 'iso_639_1':
                    add(value.get(k))
        elif isinstance(value, (list, tuple)):
            for child in value:
                add(child)

    for key in keys:
        add(info.get(key))
    return found[:16]


def _identity_strings(item):
    """Extrae solo campos textuales típicos de nombres de archivo y release."""
    found = []

    def walk(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                normalized = re.sub(r'[^a-z0-9_]', '', str(key).lower())
                compact = normalized.replace('_', '')
                if normalized in _IDENTITY_TEXT_KEYS or compact in _IDENTITY_TEXT_KEYS:
                    for text in _text_values(child):
                        text = str(text).strip()
                        if text and text not in found:
                            found.append(text)
                elif isinstance(child, (dict, list, tuple)):
                    walk(child, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    walk(item)
    return found[:40]


def _alias_token_span(tokens, alias):
    """Localiza un título completo, también si 9-1-1 llega como 911."""
    alias_tokens = _identity_tokens(alias)
    target = ''.join(alias_tokens)
    if not target:
        return None
    for start in range(len(tokens)):
        combined = ''
        for end in range(start, min(len(tokens), start + max(1, len(alias_tokens) + 2))):
            combined += tokens[end]
            if combined == target:
                return start, end + 1
            if len(combined) > len(target) or not target.startswith(combined):
                break
    return None


def _episode_pairs(text):
    pairs = []
    for pattern in _SERIES_EPISODE_PATTERNS:
        for match in pattern.finditer(text or ''):
            try:
                pair = (int(match.group(1)), int(match.group(2)))
                if pair not in pairs:
                    pairs.append(pair)
            except Exception:
                pass
    # Soporta episodios dobles como S01E01-E02.
    for match in re.finditer(r'(?i)(?<![a-z0-9])s\s*0*(\d{1,2})\s*e\s*0*(\d{1,3})\s*[-+&]\s*e?\s*0*(\d{1,3})', text or ''):
        try:
            season_no, first_ep, last_ep = map(int, match.groups())
            if last_ep >= first_ep:
                for ep_no in range(first_ep, min(last_ep, first_ep + 5) + 1):
                    pair = (season_no, ep_no)
                    if pair not in pairs:
                        pairs.append(pair)
        except Exception:
            pass
    return pairs


def _has_series_extension(suffix_tokens, allow_unknown=False):
    """Detecta un subtítulo/identificador añadido al nombre de una serie.

    Primero reconoce extensiones conocidas (New Blood, Nashville, Lone Star,
    etc.). Solo acepta una extensión desconocida de dos o más palabras cuando
    procede de un campo explícito de identidad de serie (series_name/show_title).
    En filenames genéricos evita confundir el título de un episodio con un spin-off.
    """
    if not suffix_tokens:
        return False
    useful = [token for token in suffix_tokens
              if token not in _IDENTITY_RELEASE_NOISE and not token.isdigit()]
    if not useful:
        return False

    for phrase in _SERIES_SPINOFF_PHRASES:
        phrase_tokens = _identity_tokens(phrase)
        width = len(phrase_tokens)
        for index in range(0, len(useful) - width + 1):
            if useful[index:index + width] == phrase_tokens:
                return True

    return bool(allow_unknown and len(useful) >= 2)


def _series_stream_conflicts(item, aliases, season, episode, episode_aliases):
    texts = _identity_strings(item)
    if not texts:
        return False
    combined = ' | '.join(texts)
    tokens_all = _identity_tokens(combined)
    if not tokens_all:
        return False

    expected_pair = None
    try:
        if season is not None and episode is not None:
            expected_pair = (int(season), int(episode))
    except Exception:
        expected_pair = None

    # Si el proveedor no incluye el título del programa, no se descarta la
    # fuente: algunos manifests solo devuelven calidad, tamaño o un hash.
    show_span = None
    for alias in aliases:
        show_span = _alias_token_span(tokens_all, alias)
        if show_span:
            break
    if not show_span:
        return False

    pairs = _episode_pairs(combined)
    if expected_pair and pairs and expected_pair not in pairs:
        return True

    # Comprobar extensiones típicas de spin-off inmediatamente después del
    # título base y antes del marcador SxxExx. Si ese texto es el título real
    # del episodio, se conserva para no perder un release válido.
    first_marker = None
    for pattern in _SERIES_EPISODE_PATTERNS:
        match = pattern.search(combined)
        if match and (first_marker is None or match.start() < first_marker.start()):
            first_marker = match
    prefix = combined[:first_marker.start()] if first_marker else combined
    prefix_tokens = _identity_tokens(prefix)
    prefix_span = None
    for alias in aliases:
        prefix_span = _alias_token_span(prefix_tokens, alias)
        if prefix_span:
            break
    suffixes = []
    if prefix_span:
        suffixes.append(prefix_tokens[prefix_span[1]:])
    # Algunos providers colocan SxxExx antes del nombre del archivo; comprobar
    # también el texto posterior al título para esos formatos menos habituales.
    full_span = None
    for alias in aliases:
        full_span = _alias_token_span(tokens_all, alias)
        if full_span:
            break
    if full_span and first_marker:
        marker_tokens = len(_identity_tokens(combined[:first_marker.start()]))
        if full_span[0] >= marker_tokens:
            suffixes.append(tokens_all[full_span[1]:])
    if any(_has_series_extension(suffix) for suffix in suffixes):
        # Un título de episodio sirve como excepción solo si aparece después
        # del marcador SxxExx (donde suelen publicarse los nombres de capítulo),
        # para que una palabra como "Nashville" en el nombre de otro spin-off
        # no se haga pasar por el título del episodio solicitado.
        episode_text = combined[first_marker.end():] if first_marker else combined
        episode_tokens = _identity_tokens(episode_text)
        episode_title_found = any(
            _alias_token_span(episode_tokens, title) for title in episode_aliases
        )
        if not episode_title_found:
            return True
    return False



_EPISODE_TITLE_STOP_RE = re.compile(
    r'(?i)(?<![a-z0-9])(?:4320p|2160p|1440p|1080[pi]?|900p|720p|576p|540p|480p|360p|4k|8k|uhd|'
    r'web[ ._-]?(?:dl|rip)|blu[ ._-]?ray|bluray|brrip|bdrip|dvdrip|hdtv|hdrip|remux|'
    r'x264|x265|h\.?264|h\.?265|hevc|avc|aac|ac3|eac3|dts|ddp|atmos|proper|repack|'
    r'dual|multi|castellano|spanish|english|esp|spa)(?![a-z0-9])'
)
_EPISODE_TITLE_FILLER = {
    'the', 'a', 'an', 'and', 'or', 'of', 'to', 'in', 'on', 'at', 'for',
    'episode', 'episodio', 'chapter', 'capitulo', 'capítulo', 'season', 'temporada',
}


def _episode_title_mismatch(text, marker, episode_aliases, show_aliases):
    """Detecta un título de capítulo claramente distinto sin castigar metadatos vagos.

    Solo se activa si el mismo campo identifica la serie y contiene SxxExx.
    Los sufijos técnicos se eliminan; títulos cortos/ambiguos o sin coincidencia
    suficiente se conservan para no perder releases válidos.
    """
    if not episode_aliases or marker is None:
        return False
    suffix = str(text or '')[marker.end():]
    # El nombre del capítulo suele ir después de SxxExx y antes de la calidad.
    candidate_text = _EPISODE_TITLE_STOP_RE.split(suffix, 1)[0]
    candidate_tokens = _identity_tokens(candidate_text)
    if not candidate_tokens:
        return False

    # Algunas fuentes ponen el nombre de la serie después del código SxxExx.
    for alias in show_aliases:
        span = _alias_token_span(candidate_tokens, alias)
        if span:
            candidate_tokens = candidate_tokens[:span[0]] + candidate_tokens[span[1]:]
            break

    def meaningful(tokens):
        return [token for token in tokens
                if token not in _IDENTITY_RELEASE_NOISE
                and token not in _EPISODE_TITLE_FILLER
                and not token.isdigit()]

    candidate = meaningful(candidate_tokens)
    # Un token aislado puede ser un grupo de publicación o una abreviatura;
    # no se usa como prueba suficiente para descartar.
    if len(candidate) < 2:
        return False

    candidate_set = set(candidate)
    expected_signatures = []
    for alias in episode_aliases:
        expected_tokens = _identity_tokens(alias)
        expected = meaningful(expected_tokens)
        if not expected:
            continue
        # Si el título esperado aparece, la fuente es compatible.
        if _alias_token_span(candidate_tokens, alias):
            return False
        expected_signatures.append(set(expected))

    if not expected_signatures:
        return False
    # Ser tolerantes con traducciones parciales, abreviaturas y pequeñas
    # variaciones: basta una palabra significativa compartida para conservar.
    if any(candidate_set.intersection(expected) for expected in expected_signatures):
        return False
    # Solo se considera contradicción clara cuando tenemos un nombre esperado
    # de al menos dos términos y otro título de al menos dos términos.
    return any(len(expected) >= 2 for expected in expected_signatures)

def _identity_explicit_series_strings(item):
    """Extrae campos cuyo contrato declara que contienen el título de la serie."""
    found = []
    strong = set(_IDENTITY_STRONG_SERIES_KEYS)

    def walk(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                normalized = re.sub(r'[^a-z0-9_]', '', str(key).lower())
                compact = normalized.replace('_', '')
                if normalized in strong or compact in strong:
                    for value in _text_values(child):
                        value = str(value).strip()
                        if value and value not in found:
                            found.append(value)
                if isinstance(child, (dict, list, tuple)):
                    walk(child, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    walk(item)
    return found

def _provider_series_conflicts(item, aliases, season, episode, episode_aliases):
    """Filtro común y tolerante para torrents, streams y Telegram.

    Descarta solo contradicciones claras: otra serie/spin-off añadido al título,
    episodio explícitamente distinto o nombre de capítulo incompatible cuando
    ambos títulos están disponibles. Si faltan metadatos, conserva la fuente.
    """
    texts = _identity_strings(item)
    if not texts:
        return False

    explicit_series_texts = set(_identity_explicit_series_strings(item))
    expected_pair = None
    try:
        if season is not None and episode is not None:
            expected_pair = (int(season), int(episode))
    except Exception:
        expected_pair = None

    ordered_aliases = sorted(aliases, key=lambda value: len(_identity_tokens(value)), reverse=True)

    for text in texts:
        tokens = _identity_tokens(text)
        if not tokens:
            continue

        show_span = None
        for alias in ordered_aliases:
            show_span = _alias_token_span(tokens, alias)
            if show_span:
                break
        if not show_span:
            continue

        pairs = _episode_pairs(text)
        if expected_pair and pairs and expected_pair not in pairs:
            return True

        first_marker = None
        for pattern in _SERIES_EPISODE_PATTERNS:
            match = pattern.search(text)
            if match and (first_marker is None or match.start() < first_marker.start()):
                first_marker = match

        if first_marker and _episode_title_mismatch(text, first_marker, episode_aliases, ordered_aliases):
            return True

        if first_marker:
            marker_token_index = len(_identity_tokens(text[:first_marker.start()]))
            if show_span[0] < marker_token_index:
                series_suffix = tokens[show_span[1]:marker_token_index]
            else:
                series_suffix = tokens[show_span[1]:]
        else:
            # Algunos manifests devuelven un campo seriesName/showTitle sin SxxExx.
            series_suffix = tokens[show_span[1]:]

        if series_suffix:
            episode_title_in_suffix = any(
                _alias_token_span(series_suffix, title) for title in episode_aliases
            )
            allow_unknown = text in explicit_series_texts
            if not episode_title_in_suffix and _has_series_extension(series_suffix, allow_unknown=allow_unknown):
                return True

    return False


def _filter_series_identity(results, info, season, episode):
    """Aplica la misma comprobación tolerante a torrents, streams y Telegram.

    Solo elimina contradicciones claras: otra serie/spin-off identificado,
    temporada/episodio explícitamente distinto o título de capítulo claramente
    incompatible. Si faltan metadatos o son ambiguos, conserva la fuente.
    """
    aliases = _identity_aliases(
        info,
        ('name', 'original_name', 'title', 'original_title',
         'series_name', 'series_title', 'also_known_as', 'aliases')
    )
    episode_aliases = _identity_aliases(
        info, ('_darky_episode_title', '_darky_episode_original_title')
    )
    if not aliases:
        return results, 0

    kept = []
    rejected = 0
    for item in results:
        try:
            conflict = _provider_series_conflicts(
                item, aliases, season, episode, episode_aliases
            )
        except Exception:
            # Un dato atípico nunca debe provocar que desaparezcan fuentes.
            conflict = False
        if conflict:
            rejected += 1
        else:
            kept.append(item)
    return kept, rejected



def _debrid_code(item):
    """Identifica el servicio solo cuando el stream lo declara explícitamente."""
    text = ' '.join(_text_values(item)).lower()
    compact = re.sub(r'[^a-z0-9]+', '', text)
    if ('torbox' in compact or re.search(r'\bTB\s*\+', text, re.I) or '[tb]' in text):
        return 'TB'
    if ('alldebrid' in compact or 'all-debrid' in text or
            re.search(r'\bAD\s*\+', text, re.I) or '[ad]' in text):
        return 'AD'
    if ('realdebrid' in compact or 'real-debrid' in text or
            re.search(r'\bRD\s*\+', text, re.I) or '[rd]' in text):
        return 'RD'
    return item.get('_configured_debrid', '') or ''


def _item_uses_debrid(item):
    """True para resultados de manifests configurados con Debrid/TorBox."""
    if item.get('_uses_debrid') or _debrid_code(item):
        return True
    if item.get('_custom_manifest'):
        text = ' '.join(_text_values(item)).lower()
        return any(token in text for token in (
            'torbox', 'realdebrid', 'real-debrid', 'alldebrid', 'all-debrid', 'debrid'
        ))
    return False


def _source_provider_kind(item):
    """Devuelve el proveedor normalizado para el nombre y color del selector.

    Primero reconoce proveedores conocidos por su nombre/URL, incluso cuando
    el manifest se ha añadido manualmente desde Ajustes. Solo el resto queda
    como manifest personalizado.
    """
    if item.get('_dontorrent'):
        return 'dontorrent'
    if item.get('_is_darklassics'):
        return 'darklassics'
    if item.get('_is_darkcoleccion'):
        return 'darkcoleccion'
    if item.get('source') == 'vaqueri' or item.get('type') == 'vaqueri':
        return 'vaqueri'
    if item.get('type') == 'telegram':
        return 'telegram'
    provider = str(item.get('_provider', 'Stremio') or 'Stremio').strip()
    provider_lower = provider.lower()
    if '965d83ef8484-stremio-latino' in provider_lower or provider_lower == 'darky es':
        return 'darky'
    if 'peerflix' in provider_lower or 'addon.peerflix.mov' in provider_lower:
        return 'peerflix'
    if 'torrentio' in provider_lower or 'torrentio.strem.fun' in provider_lower:
        return 'torrentio'
    if provider_lower == 'comet' or 'comet.feels.legal' in provider_lower:
        return 'comet'
    return 'custom'


def _custom_provider_label(item):
    """Nombre corto del addon personalizado, sin sufijos de servicio repetidos."""
    name = _clean_source_title(item.get('_provider', 'Stremio') or 'Stremio')
    name = re.sub(
        r'\s*[\[(]\s*(?:TorBox|Real[- ]?Debrid|All[- ]?Debrid|TB|RD|AD)\s*[\])]\s*$',
        '', name, flags=re.I
    )
    name = re.sub(r'\s+', ' ', name).strip(' []()')
    return name.upper() or 'STREMIO'

def _source_label(item):
    """Nombre visible; cualquier resultado Debrid identifica proveedor y servicio."""
    provider_kind = _source_provider_kind(item)
    service = _debrid_code(item)
    names = {
        'dontorrent': 'DONTORRENT',
        'vaqueri': 'DARKFLIX',
        'telegram': 'Telegram',
        'darky': 'DARKY',
        'torrentio': 'TORRENTIO',
        'peerflix': 'PEERFLIX',
        'comet': 'COMET',
        'darklassics': 'Darklassics',
        'darkcoleccion': 'Darkcoleccion',
    }
    provider = names.get(provider_kind) or _custom_provider_label(item)
    if service in ('TB', 'RD', 'AD'):
        return '[%s][%s]' % (provider.upper(), service)
    return provider

def _clean_source_title(value):
    """Quita dominios usados como nombre técnico, sin tocar calidad/idioma."""
    title = str(value or '').strip()
    title = re.sub(r'(?i)addon\.peerflix\.mov', 'Peerflix', title)
    title = re.sub(r'(?i)torrentio\.strem\.fun', 'Torrentio', title)
    title = re.sub(r'(?i)\s{2,}', ' ', title)
    return title.strip(' |–-')


# Calidad y procedencia habituales en los campos name/title/description de Stremio.
_QUALITY_TOKEN_RE = re.compile(
    r'(?i)(?<![a-z0-9])(?:2160p|1440p|1080p|1080i|720p|576p|540p|480p|360p|4k|8k|uhd|'
    r'web[- .]?dl|web[- .]?rip|bluray|blu[- .]?ray|bdrip|brrip|hdtv|hdrip|remux|dvdrip|'
    r'hdr10\+?|hdr|dolby[ ._-]?vision|dv|hevc|x265|h\.?265|x264|h\.?264)(?![a-z0-9])'
)

_DEBRID_QUALITY_RE = re.compile(
    r'(?i)(?<![a-z0-9])(?:2160p|1440p|1080p|1080i|720p|576p|540p|480p|360p|4k|8k|uhd)(?![a-z0-9])'
)
_DEBRID_SIZE_RE = re.compile(
    r'(?i)(?<![a-z0-9.])(\d+(?:[.,]\d+)?)\s*(tib|tb|gib|gb|mib|mb|kib|kb)(?![a-z])'
)


def _debrid_size_label(item):
    """Extrae solo el tamaño del archivo; acepta texto o tamaño numérico en bytes."""
    size_keys = {
        'size', 'filesize', 'file_size', 'sizebytes', 'size_bytes',
        'filesizebytes', 'file_size_bytes', 'videosize', 'video_size', 'bytes'
    }

    def format_text(value):
        if value is None or isinstance(value, bool):
            return ''
        match = _DEBRID_SIZE_RE.search(str(value))
        if not match:
            return ''
        amount = match.group(1).replace(',', '.')
        unit = match.group(2).upper()
        unit = {'TIB': 'TB', 'GIB': 'GB', 'MIB': 'MB', 'KIB': 'KB'}.get(unit, unit)
        try:
            number = float(amount)
            amount = ('%.1f' % number).rstrip('0').rstrip('.') if number % 1 else str(int(number))
        except Exception:
            pass
        return amount + unit

    def visit(value, depth=0):
        if depth > 7:
            return ''
        if isinstance(value, dict):
            for key, child in value.items():
                normalized = re.sub(r'[^a-z0-9]+', '', str(key).lower())
                if normalized in size_keys:
                    label = format_text(child)
                    if label:
                        return label
                    if isinstance(child, (int, float)) and not isinstance(child, bool) and child >= 1000000:
                        return _bytes_label(child)
            for child in value.values():
                label = visit(child, depth + 1)
                if label:
                    return label
        elif isinstance(value, (list, tuple)):
            for child in value:
                label = visit(child, depth + 1)
                if label:
                    return label
        elif isinstance(value, str):
            return format_text(value)
        return ''

    def _bytes_label(byte_count):
        value = float(byte_count)
        for divisor, suffix in ((1000000000000.0, 'TB'), (1000000000.0, 'GB'),
                                (1000000.0, 'MB'), (1000.0, 'KB')):
            if value >= divisor:
                amount = ('%.1f' % (value / divisor)).rstrip('0').rstrip('.')
                return amount + suffix
        return ''

    # Prefer explicitly named size metadata, then scan textual descriptions.
    label = visit(item)
    if label:
        return label
    for value in _text_values(item):
        label = format_text(value)
        if label:
            return label
    return ''


def _debrid_quality_labels(item):
    """Recoge solo resoluciones/calidad visual, sin códecs ni datos del release."""
    found = []
    seen = set()
    for value in _text_values(item):
        for token in _DEBRID_QUALITY_RE.findall(str(value)):
            normalized = token.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            # Presentación compacta solicitada: 2160p se muestra como 2160;
            # 4K conserva la etiqueta 4K si también viene declarada.
            if normalized == '2160p':
                display = '2160'
            elif normalized in ('4k', '8k', 'uhd'):
                display = normalized.upper()
            else:
                display = normalized
            found.append(display)
    return found



def _nested_source_title(value, generic, depth=0):
    """Busca recursivamente un título/nombre de archivo útil en metadata anidada."""
    if depth > 6 or not isinstance(value, dict):
        return ''
    preferred = (
        'file_name', 'filename', 'videoFilename', 'video_filename',
        'releaseInfo', 'release_info', 'description', 'title', 'name',
    )
    for key in preferred:
        child = value.get(key)
        if isinstance(child, (str, int, float)):
            candidate = _clean_source_title(child)
            if candidate and candidate.casefold() not in generic:
                return candidate
    for child in value.values():
        if isinstance(child, dict):
            candidate = _nested_source_title(child, generic, depth + 1)
            if candidate:
                return candidate
        elif isinstance(child, (list, tuple)):
            for entry in child:
                if isinstance(entry, dict):
                    candidate = _nested_source_title(entry, generic, depth + 1)
                    if candidate:
                        return candidate
    return ''


def _source_display_title(item):
    """Devuelve el texto secundario compacto que acompaña al nombre del proveedor."""
    provider_kind = _source_provider_kind(item)
    service = _debrid_code(item)
    if provider_kind in ('custom', 'darklassics', 'darkcoleccion'):
        # Los manifests añadidos desde Ajustes y Darklassics muestran solo
        # calidad; si usan
        # Debrid/TorBox se añade también el tamaño, igual que Torrentio/Peerflix.
        parts = _debrid_quality_labels(item)
        if service in ('RD', 'TB', 'AD'):
            size = _debrid_size_label(item)
            if size:
                parts.append(size)
        return ' '.join(parts)
    if provider_kind in ('torrentio', 'peerflix') and service in ('RD', 'TB', 'AD'):
        parts = _debrid_quality_labels(item)
        size = _debrid_size_label(item)
        if size:
            parts.append(size)
        return ' '.join(parts)
    if item.get('_dontorrent'):
        title = (item.get('_dontorrent_title') or item.get('title') or
                 item.get('file_name') or item.get('name') or '')
    elif provider_kind == 'darky':
        # DARKY ES puede devolver el nombre del stream en title/name y guardar
        # la edición/resolución dentro de description, behaviorHints o metadata.
        # Evitar que el propio nombre del proveedor sustituya al título real.
        generic = {'darky', 'darky es', 'darky stream', 'stream', 'enlace', 'enlace torrent'}
        title = _nested_source_title(item, generic) or 'DARKY'
    else:
        # En Stremio, title suele contener el nombre del archivo y name el
        # proveedor/resolución. Priorizar title evita mostrar solo "Torrentio 1080p".
        title = (item.get('file_name') or item.get('title') or
                 item.get('name') or item.get('description') or 'Enlace torrent')
    title = _clean_source_title(title)
    if provider_kind == 'vaqueri':
        return _clean_source_title(item.get('_darkflix_title') or '')

    found = []
    seen = set()
    # No limitarse a campos de primer nivel: algunos addons, especialmente
    # DARKY ES, anidan filename, releaseInfo y quality en behaviorHints/metadata.
    # _text_values recorre diccionarios y listas de forma recursiva.
    for value in _text_values(item):
        for token in _QUALITY_TOKEN_RE.findall(str(value)):
            token = re.sub(r'\s+', ' ', token).strip()
            normalized = token.lower().replace(' ', '').replace('-', '').replace('.', '')
            if normalized and normalized not in seen:
                seen.add(normalized)
                found.append(token)


    # En los proveedores sin cuenta Debrid, el selector debe mostrar solo
    # la calidad, no repetir el título de la película/serie que ya figura
    # en la ficha. DARKY ES siempre sigue esta presentación; Torrentio y
    # Peerflix solo cuando no usan RD/TB/AD. Las cuentas configuradas no se
    # alteran y conservan el título completo como antes.
    service = _debrid_code(item)
    if (provider_kind in ('darky', 'comet') or
            (provider_kind in ('torrentio', 'peerflix') and service not in ('RD', 'TB', 'AD'))):
        return ' '.join(found)

    title_lower = title.lower()
    missing = []
    for token in found:
        normalized = token.lower()
        if normalized not in title_lower and not any(
            token.lower() in existing.lower() for existing in missing
        ):
            missing.append(token)
    if missing:
        title = ('%s %s' % (title, ' '.join(missing))).strip()
    return title or 'Enlace torrent'


def _source_color(item):
    """Colores Kodi en ARGB (8 dígitos); Telegram conserva su cyan original."""
    provider_kind = _source_provider_kind(item)
    service = _debrid_code(item)

    # Kodi interpreta de forma consistente los colores hexadecimales con alpha
    # explícito (AARRGGBB). Los códigos RGB de seis dígitos podían mostrarse
    # como texto sin colorear según la ventana/skin usada por Dialog.select.
    if provider_kind == 'telegram':
        return 'cyan'
    if service in ('AD', 'RD', 'TB') or _item_uses_debrid(item):
        # Cualquier proveedor configurado con Debrid/TorBox aparece en amarillo.
        return 'FFFFD700'
    if provider_kind == 'torrentio':
        # Torrentio sin TorBox/Debrid: naranja solicitado.
        return 'FFFF7328'
    if provider_kind in ('darklassics', 'darkcoleccion'):
        return 'FFC6B783'
    if provider_kind == 'peerflix':
        return 'FF23CC98'
    if provider_kind == 'darky':
        return 'FFFEE6C2'
    if provider_kind == 'dontorrent':
        return 'FF04A6E7'
    if provider_kind == 'vaqueri':
        return 'FFFF5154'
    if provider_kind == 'comet':
        return 'FF8A5BAB'
    return None

def choose_from_results(results, preselect=-1, title='Fuentes disponibles'):
    """Muestra una lista de fuentes ya consultada, sin volver a buscar.

    Conserva el inventario completo y el índice elegido dentro del elemento
    seleccionado para poder reabrir exactamente la misma lista si falla DARKFLIX.
    """
    results = list(results or [])
    if not results:
        return None

    labels = []
    for item in results:
        provider = _source_label(item)
        display_title = _source_display_title(item)
        label = ' '.join(part for part in (provider, display_title) if part)
        color = _source_color(item)
        if color:
            label = '[COLOR %s]%s[/COLOR]' % (color, label)
        labels.append(label)

    try:
        preferred = int(preselect)
    except Exception:
        preferred = -1
    preferred = max(-1, min(preferred, len(labels) - 1))
    try:
        selected = xbmcgui.Dialog().select(
            title, labels, preselect=preferred, useDetails=False
        )
    except TypeError:
        # Compatibilidad con instalaciones que no admitan el argumento preselect.
        selected = xbmcgui.Dialog().select(title, labels, useDetails=False)
    if selected < 0:
        return None

    chosen = dict(results[selected])
    chosen['_darky_source_context'] = {
        'results': results,
        'index': int(selected),
    }
    return chosen


def choose(kind, imdb_id, season=None, episode=None, info=None):
    """Busca las fuentes una vez y devuelve el elemento elegido."""
    results, errors = fetch(kind, imdb_id, season, episode, info)
    if not results:
        # Mensaje único y neutral: no revelar qué proveedores han respondido
        # sin fuentes o han fallado durante la búsqueda. Los detalles técnicos
        # permanecen únicamente en el registro de Kodi.
        xbmcgui.Dialog().ok('Darky', 'No hay enlaces disponibles')
        return None
    return choose_from_results(results)

def choose_and_play(kind, tmdb_id, imdb_id, season=None, episode=None):
    selected = choose(kind, imdb_id, season, episode)
    if not selected:
        return False
    return play(selected, kind, tmdb_id)
