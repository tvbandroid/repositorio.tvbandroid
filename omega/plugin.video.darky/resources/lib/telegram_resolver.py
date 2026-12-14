# -*- coding: utf-8 -*-
import os
import time
from .telegram_bridge import bridge
from .telegram_matcher import score, series_queries, episode_queries, movie_queries, VIDEO_EXT, quality_label, format_size
from .telegram_process_lock import TDLibProcessLock

CACHE={}

def _is_spanish_spain(name, caption='', chat_title=''):
    """Acepta solo fuentes marcadas como español/castellano de España."""
    import re
    text = ' '.join(str(x or '') for x in (name, caption, chat_title)).lower()
    # Excluir explícitamente variantes latinoamericanas antes de buscar marcas ES.
    latino = (
        r'\blatino(?:americano|america|américa)?\b', r'\blatam\b',
        r'\blatin(?:o)?\s*(?:spanish|audio|dub|dual|castellano|español)\b',
        r'\bespañol\s+latino\b', r'\bcastellano\s+latino\b',
        r'\bdoblaje\s+latino\b', r'\baudio\s+latino\b',
        r'\b(?:mx|mex)\s*(?:audio|dub|spanish|español)\b'
    )
    if any(re.search(pattern, text, re.I) for pattern in latino):
        return False
    spain = (
        r'\bcastellano\b', r'\bespañol(?:\s+de\s+españa)?\b',
        r'\bspanish\b', r'\bes[-_]es\b', r'\bespaña\b', r'\bspain\b',
        r'\bspa\b', r'\[es\]', r'\(es\)', r'\besp\b'
    )
    return any(re.search(pattern, text, re.I) for pattern in spain)

def _unique_titles(values):
    """Devuelve títulos únicos sin perder acentos ni el texto original de TMDb."""
    out=[]
    seen=set()
    for value in values or []:
        if isinstance(value, dict):
            value=value.get('title') or value.get('name') or ''
        value=str(value or '').strip()
        if not value:
            continue
        key=' '.join(value.casefold().split())
        if key and key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _movie_title_candidates(info, localized, original):
    """Incluye el título mostrado en español y el título original de la película."""
    values=[localized, original, info.get('title'), info.get('original_title'),
            info.get('name'), info.get('original_name'), info.get('english_title'),
            info.get('localized_title')]
    # TMDb puede adjuntar traducciones de títulos; añadimos solo español e inglés
    # como alias adicionales y nunca usamos estos textos para decidir el idioma del audio.
    translations=info.get('translations') or {}
    if isinstance(translations, dict):
        translations=translations.get('translations') or []
    if isinstance(translations, list):
        for item in translations:
            if not isinstance(item, dict):
                continue
            lang=(item.get('iso_639_1') or '').lower()
            country=(item.get('iso_3166_1') or '').upper()
            if lang not in ('es','en'):
                continue
            data=item.get('data') or {}
            values.extend((data.get('title'), data.get('name')))
    return _unique_titles(values)


def _quality_rank(name):
    raw=(name or "").lower()
    import re
    if re.search(r"(?:4320p|8k)", raw): return 100
    if re.search(r"(?:2160p|4k|uhd)", raw): return 90
    if re.search(r"1080p", raw): return 80
    if re.search(r"1440p", raw): return 85
    if re.search(r"900p", raw): return 75
    if re.search(r"720p", raw): return 70
    if re.search(r"576p", raw): return 60
    if re.search(r"540p", raw): return 55
    if re.search(r"480p", raw): return 50
    if re.search(r"360p", raw): return 40
    if re.search(r"(?:bluray|bdrip|brrip)", raw): return 65
    if re.search(r"(?:web[- .]?dl|web[- .]?rip)", raw): return 64
    if re.search(r"(?:hdtv|hdrip)", raw): return 62
    return 50

def _resolve_locked(info, season=None, episode=None):
    try:
        available=bool(bridge.available())
        state=bridge.auth_state() if available else "unavailable"
        import xbmc
        xbmc.log('[DARKY][TELEGRAM] resolver disponible=%s estado=%s temporada=%s episodio=%s' % (available,state,season,episode), xbmc.LOGINFO)
    except Exception as e:
        try:
            import xbmc
            xbmc.log('[DARKY][TELEGRAM] resolver error comprobando estado: %s' % e, xbmc.LOGWARNING)
        except Exception: pass
        return []
    if not available or state != "ready":
        try:
            import xbmc
            xbmc.log('[DARKY][TELEGRAM] No se busca porque TDLib no está Ready: %s' % state, xbmc.LOGWARNING)
        except Exception: pass
        return []
    typ=info.get("media_type") or ("movie" if "title" in info else "tv")
    title=info.get("title") or info.get("name") or ""
    original=info.get("original_title") or info.get("original_name") or ""
    year=(info.get("release_date") or info.get("first_air_date") or "")[:4]
    year=int(year) if year.isdigit() else None
    ext=info.get("external_ids") or {}
    key=(ext.get("imdb_id") or str(info.get("id")),season,episode)
    hit=CACHE.get(key)
    if hit and time.time()<hit[0]: return hit[1]
    if typ == 'movie':
        # La búsqueda de películas incluye tanto el título localizado (normalmente
        # español) como el título original; el filtro de idioma se aplica aparte.
        titles=_movie_title_candidates(info, title, original)
    else:
        titles=_unique_titles((title, original))
    # Primero buscamos por título puro. Telegram busca por palabras y esto
    # permite encontrar archivos cuyo nombre/caption lleve el año, idioma,
    # calidad o separadores distintos. Después añadimos las variantes
    # específicas de temporada/episodio o año.
    queries=[]
    episode_names=[]
    sn = en = None
    if season is not None and episode is not None:
        # Priorizar las formas habituales del episodio para no gastar TDLib
        # en decenas de permutaciones antes de buscar lo que realmente importa.
        try:
            sn, en = int(season), int(episode)
            markers = ('S%02dE%02d' % (sn, en), '%dx%02d' % (sn, en))
            for t in titles:
                for marker in markers:
                    queries.extend(('%s %s' % (t, marker), '%s %s' % (marker, t)))
        except (TypeError, ValueError):
            queries.extend(series_queries(titles, season, episode))

        # Un archivo puede no llevar el nombre de la serie: "1x07 Grey Skies".
        # Conservamos esa detección, pero limitamos las llamadas adicionales de
        # TMDb a cuatro segundos para no retrasar el selector de fuentes.
        try:
            from . import tmdb
            show_id = info.get('id')
            if show_id is not None:
                episode_names = tmdb.episode_titles(show_id, season, episode)
        except Exception as e:
            try:
                import xbmc
                xbmc.log('[DARKY][TELEGRAM] No se pudieron obtener títulos del episodio: %s' % e, xbmc.LOGWARNING)
            except Exception:
                pass
        if episode_names:
            queries.extend(episode_queries(episode_names, season, episode))
        # Como respaldo, añadir variantes menos frecuentes solo si el primer
        # grupo no cubre los resultados; se conservan los formatos previos.
        queries=list(dict.fromkeys(q for q in queries if q))
        primary_keys=set(q.casefold() for q in queries)
        fallback_queries=[]
        if sn is not None and en is not None:
            fallback_queries=[q for q in series_queries(titles, sn, en) if q.casefold() not in primary_keys]
        queries.extend(fallback_queries[:4])
    else:
        queries.extend(movie_queries(titles,year))
    queries=list(dict.fromkeys(q for q in queries if q))
    messages=[]; seen=set()
    try:
        import xbmc
        xbmc.log('[DARKY][TELEGRAM] Título=%r original=%r episodio_títulos=%r año=%r consultas=%d' % (title,original,episode_names,year,len(queries)), xbmc.LOGINFO)
    except Exception: pass
    # La consulta global no debe quedar abierta indefinidamente en Android.
    # Cada operación TDLib tiene un timeout y el conjunto tiene un presupuesto.
    search_deadline = time.monotonic() + 15.0
    searched = 0
    for q in queries[:20]:
        remaining = search_deadline - time.monotonic()
        if remaining <= 0.5:
            break
        try:
            hits=bridge.search(q,80,timeout=min(7.0,max(2.0,remaining)))
            searched += 1
            import xbmc
            xbmc.log('[DARKY][TELEGRAM] consulta=%r resultados=%d' % (q, len(hits)), xbmc.LOGINFO)
        except Exception as e:
            hits=[]
            try:
                import xbmc
                xbmc.log('[DARKY][TELEGRAM] consulta=%r error=%s' % (q,e), xbmc.LOGWARNING)
            except Exception: pass
        for m in hits:
            k=(m.get("file_name",""),int(m.get("file_size",0) or 0))
            if k not in seen: seen.add(k); messages.append(m)
    out=[]
    for m in messages:
        fname=m.get("file_name") or m.get("filename") or ""
        caption=m.get("caption") or ""
        # Solo resultados con una indicación explícita de castellano/español de
        # España en el nombre, texto del mensaje o canal. Se descarta LATAM.
        if not _is_spanish_spain(fname, caption, m.get("chat_title") or ""):
            continue
        s=score(fname,caption,title,year,season,episode,localized=title,english=title,
                original=original,episode_titles=episode_names,
                title_candidates=titles)
        if s<55: continue
        # No descargamos el archivo mientras construimos la lista de fuentes.
        # Los archivos de Telegram pueden ser grandes y downloadFile síncrono
        # bloquearía la pantalla de fuentes. La descarga se realiza solamente
        # cuando el usuario selecciona esta fuente para reproducirla.
        file_id=m.get("file_id")
        if not file_id: continue
        name=(fname or caption or "Vídeo").strip()
        # Telegram a veces adjunta el nombre de archivo y otras el nombre útil
        # solo en el caption. Examinar ambos permite aceptar .MP4 incluso si
        # el documento llega con MIME application/octet-stream.
        ext_ok=bool(VIDEO_EXT.search(fname) or VIDEO_EXT.search(caption) or VIDEO_EXT.search(name))
        mime=str(m.get("mime_type") or '').lower().strip()
        if m.get('content_type') != 'messageVideo' and not ext_ok and not mime.startswith('video/'):
            continue
        size=m.get("file_size") or m.get("size",0)
        # Telegram muestra únicamente título + calidad + tamaño.
        # El canal/grupo nunca forma parte de la etiqueta de la fuente.
        label="Telegram · %s · %s · %s" % (title, quality_label(name), format_size(size))
        item={"label":label,"url":"telegram://%s" % file_id,"score":s,"size":size,"source":"Telegram","file_id":file_id,"persistent_id":m.get("persistent_id") or m.get("persistent_file_id") or "","chat_id":m.get("chat_id"),"message_id":m.get("message_id"),"file_name":fname,"name":name,"tg_quality_rank":_quality_rank(name)}
        out.append(item)
        try:
            import xbmc
            xbmc.log('[DARKY][TELEGRAM] FUENTE ACEPTADA: %s score=%s file_id=%s' % (item.get('label'),s,file_id), xbmc.LOGINFO)
        except Exception:
            pass
    out.sort(key=lambda x:(x.get("tg_quality_rank",0),x.get("size",0),x.get("score",0)),reverse=True)
    try:
        import xbmc
        xbmc.log('[DARKY][TELEGRAM] Búsqueda terminada: %d/%d consultas, %d archivos candidatos, %d fuentes válidas.' % (searched, min(20, len(queries)), len(messages), len(out)), xbmc.LOGINFO)
    except Exception:
        pass
    # No conservar durante horas un resultado vacío: si un mensaje aparece
    # en Telegram después de una búsqueda fallida, debe poder detectarse enseguida.
    if out:
        CACHE[key]=(time.time()+(7200 if typ=="tv" else 86400),out)
    else:
        CACHE.pop(key,None)
    return out


def resolve(info, season=None, episode=None):
    # Cada URL plugin:// puede ejecutarse en un proceso Python distinto.
    # TDLib no permite dos clientes usando simultáneamente el mismo td.binlog.
    # Serializamos las búsquedas y liberamos el bloqueo siempre.
    import xbmc
    # TDLibManager stores the real database under the addon profile. The lock
    # MUST live beside that database; using the addon installation directory
    # would not protect td.binlog across Kodi Python processes.
    session = bridge.m.session
    lock = TDLibProcessLock(os.path.join(session, 'tdlib.process.lock'), 15.0)
    if not lock.acquire():
        xbmc.log('[DARKY][TDLIB] No se pudo adquirir el bloqueo interproceso; se evita abrir otra instancia TDLib', xbmc.LOGWARNING)
        return []
    try:
        return _resolve_locked(info, season, episode)
    finally:
        try:
            bridge.close()
        except Exception:
            pass
        lock.close()
