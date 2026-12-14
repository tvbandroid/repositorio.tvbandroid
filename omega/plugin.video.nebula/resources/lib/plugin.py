# -*- coding: utf-8 -*-
"""
Interfaz de Nebula para Kodi.

Interfaz nativa de Kodi (funciona con cualquier skin y con mando), cuidada al detalle:
menús con iconos propios, fichas completas con banderas de calidad, «Seguir viendo»,
«Mi lista», reanudación, siguiente episodio automático, asistente de configuración y
vinculación de cuentas debrid por PIN/código (sin teclear claves en la tele).
"""

import json
import os
import random
import sys
import time
from urllib.parse import parse_qsl, urlencode

import requests
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

import catalog_source
import linkdialog
import nbxsync
from alldebrid import AllDebridClient, AllDebridError, pin_check, pin_get
import resolver as nebula_resolver
from catalog import (
    CatalogCancelled,
    CatalogDB,
    content_type_for_ext,
    format_clock,
    format_duration,
    is_obfuscated_link,
    lang_iso,
    link_details,
    link_display,
    split_genres,
    tmdb_image_url,
)
from userdata import UserData, episode_key, movie_key

ADDON_ID = "plugin.video.nebula"
ADDON = xbmcaddon.Addon(ADDON_ID)
ADDON_PATH = ADDON.getAddonInfo("path")
MEDIA = os.path.join(ADDON_PATH, "resources", "media")
FANART = os.path.join(ADDON_PATH, "fanart.jpg")
ICON = os.path.join(ADDON_PATH, "icon.png")

BASE_URL = "plugin://plugin.video.nebula/"
HANDLE = -1

ACCENT = "FFB79CFF"  # violeta Nebula (como el logo)
MUTED = "FF9A9AA2"

try:
    KODI_MAJOR = int(xbmc.getInfoLabel("System.BuildVersion").split(".")[0])
except (ValueError, IndexError):
    KODI_MAJOR = 19
MODERN_TAGS = KODI_MAJOR >= 20

CATEGORY_LABELS = {
    "Película": "Cine",
    "Pelicula": "Cine",
    "Documental": "Documentales",
    "Dibujo": "Dibujos animados",
    "Música": "Música",
    "Musica": "Música",
    "Anime": "Anime",
    "General": "General",
}


# =============================================================================
# Utilidades
# =============================================================================
def s(setting_id, default=""):
    v = ADDON.getSetting(setting_id)
    return v if v not in (None, "") else default


def s_bool(setting_id, default=False):
    v = (ADDON.getSetting(setting_id) or "").strip().lower()
    if v == "":
        return default
    return v == "true"


def url_for(**params):
    clean = {k: str(v) for k, v in params.items() if v is not None and v != ""}
    return f"{BASE_URL}?{urlencode(clean)}"


def media(name):
    return os.path.join(MEDIA, f"{name}.png")


def color(text, c=ACCENT):
    return f"[COLOR {c}]{text}[/COLOR]"


def notify(msg, icon=None, ms=3500):
    xbmcgui.Dialog().notification("Nebula", msg, icon or ICON, ms)


def profile_dir():
    raw = ADDON.getAddonInfo("profile")
    try:
        path = xbmcvfs.translatePath(raw)
    except AttributeError:
        path = xbmc.translatePath(raw)
    os.makedirs(path, exist_ok=True)
    return path


def db_path():
    return os.path.join(profile_dir(), "catalog.sqlite")


_UD = None


def ud():
    global _UD
    if _UD is None:
        _UD = UserData(os.path.join(profile_dir(), "user.sqlite"))
    return _UD


def refresh_container():
    xbmc.executebuiltin("Container.Refresh")


def close_busy():
    xbmc.executebuiltin("Dialog.Close(busydialog)")
    xbmc.executebuiltin("Dialog.Close(busydialognocancel)")


# =============================================================================
# Catálogo
# =============================================================================
def _import_with_dialog(source, title="Preparando tu catálogo"):
    progress = xbmcgui.DialogProgress()
    where = "Descargando" if source["kind"] in ("url", "nbx") else "Leyendo"
    progress.create("Nebula", f"[B]{title}[/B]\n{where} el catálogo…")

    def _cb(done, total, _msg):
        if progress.iscanceled():
            return False
        pct = int(done * 100 / total) if total > 0 else 0
        if source["kind"] == "nbx":
            progress.update(min(99, max(1, pct)), f"[B]{title}[/B]\n{_msg}\nLa primera vez tarda un poco; luego solo baja las novedades.")
            return True
        mb = done / (1024 * 1024)
        progress.update(
            min(99, max(1, pct)),
            f"[B]{title}[/B]\n{where} el catálogo… {mb:.1f} MB\nSolo pasa la primera vez o cuando hay novedades.",
        )
        return True

    try:
        return catalog_source.run_import(source, db_path(), progress_cb=_cb)
    except (CatalogCancelled, nbxsync.SyncCancelled):
        notify("Importación cancelada")
        return None
    except catalog_source.SyncBusy:
        notify("El catálogo ya se está actualizando en segundo plano")
        return None
    except nbxsync.SyncError as exc:
        xbmcgui.Dialog().ok("Nebula · No se pudo poner al día el catálogo", str(exc))
        return None
    except requests.RequestException as exc:
        xbmcgui.Dialog().ok("Nebula · No se pudo descargar el catálogo", f"Revisa la URL y la conexión.\n\n{exc}")
        return None
    except Exception as exc:
        xbmcgui.Dialog().ok("Nebula · No se pudo importar el catálogo", str(exc))
        return None
    finally:
        progress.close()


def ensure_catalog(force=False, interactive=True):
    """Devuelve el CatalogDB listo, importando si hace falta (o None)."""
    source = catalog_source.read_source(ADDON, profile_dir())
    path = db_path()
    if force:
        reason = "force"
    else:
        try:
            reason = catalog_source.needs_import(source, path)
        except Exception:
            reason = ""
    if reason == "missing" and not catalog_source.is_configured(source):
        if interactive:
            run_wizard()
            if catalog_source.read_meta(path) is not None:
                return CatalogDB(path)
        return None
    if reason:
        if not catalog_source.is_configured(source):
            return CatalogDB(path) if catalog_source.read_meta(path) else None
        meta = _import_with_dialog(source, "Actualizando tu catálogo" if reason != "missing" else "Preparando tu catálogo")
        if meta is None and catalog_source.read_meta(path) is None:
            return None
    return CatalogDB(path)


def _request_update_if_stale(source):
    """Al entrar: si hace más del intervalo configurado que no se buscan novedades, pide al
    servicio que lo haga ya en segundo plano (el menú se abre sin esperar)."""
    hours = catalog_source.NBX_CHECK_HOURS.get(s("auto_update") or "2", 2)
    if not hours or not catalog_source.is_configured(source):
        return
    try:
        stale = catalog_source.needs_import(source, db_path(), max_age_hours=hours) == "stale"
    except Exception:
        stale = False
    if stale:
        xbmcgui.Window(10000).setProperty("nebula.check_now", str(int(time.time())))


def _end(succeeded=True, cache=True):
    xbmcplugin.endOfDirectory(HANDLE, succeeded=succeeded, cacheToDisc=cache)


# =============================================================================
# Constructores de elementos
# =============================================================================
def _set_info(li, info):
    """InfoTagVideo (Kodi 20+) con alternativa para Kodi 19."""
    if MODERN_TAGS:
        tag = li.getVideoInfoTag()
        setters = {
            "title": tag.setTitle,
            "originaltitle": tag.setOriginalTitle,
            "tvshowtitle": tag.setTvShowTitle,
            "plot": tag.setPlot,
            "plotoutline": tag.setPlotOutline,
            "tagline": tag.setTagLine,
            "imdbnumber": tag.setIMDBNumber,
            "mediatype": tag.setMediaType,
            "premiered": tag.setPremiered,
            "set": tag.setSet,
            "dateadded": tag.setDateAdded,
        }
        for k, fn in setters.items():
            v = info.get(k)
            if v:
                try:
                    fn(str(v))
                except Exception:
                    pass
        for k, fn in (("year", tag.setYear), ("duration", tag.setDuration), ("season", tag.setSeason),
                      ("episode", tag.setEpisode), ("playcount", tag.setPlaycount)):
            v = info.get(k)
            if v is not None and v != "":
                try:
                    fn(int(v))
                except Exception:
                    pass
        if info.get("rating"):
            try:
                tag.setRating(float(info["rating"]), type="tmdb", isdefault=True)
            except Exception:
                pass
        if info.get("genres"):
            tag.setGenres(list(info["genres"]))
        if info.get("tags"):
            tag.setTags(list(info["tags"]))
        if info.get("uniqueids"):
            try:
                tag.setUniqueIDs(info["uniqueids"], "tmdb")
            except Exception:
                pass
        if info.get("resume"):
            pos, total = info["resume"]
            try:
                tag.setResumePoint(float(pos), float(total))
            except Exception:
                pass
    else:
        legacy = {}
        for k in ("title", "originaltitle", "tvshowtitle", "plot", "plotoutline", "tagline", "year", "rating",
                  "duration", "imdbnumber", "season", "episode", "mediatype", "premiered", "set", "dateadded",
                  "playcount"):
            v = info.get(k)
            if v is not None and v != "":
                legacy[k] = v
        if info.get("genres"):
            legacy["genre"] = " / ".join(info["genres"])
        li.setInfo("video", legacy)
        if info.get("resume"):
            pos, total = info["resume"]
            li.setProperty("ResumeTime", str(int(pos)))
            li.setProperty("TotalTime", str(int(total)))


def _set_streams(li, details):
    """Banderas de calidad (4K/HDR/códec/audio) que pinta la skin."""
    if not details:
        return
    width, height = details.get("width") or 0, details.get("height") or 0
    if not width:
        width, height = {"4k": (3840, 2160), "1080p": (1920, 1080), "720p": (1280, 720)}.get(
            details["quality"], (720, 480)
        )
    vcodec = details.get("vcodec_raw") or ""
    vcodec = {"hevc": "hevc", "h265": "hevc", "h264": "h264", "avc": "h264", "av1": "av1", "vp9": "vp9"}.get(
        vcodec, vcodec
    )
    hdr = (details.get("hdr") or "").lower()
    hdrtype = "dolbyvision" if hdr.startswith("dv") or "dolby" in hdr else ("hdr10" if hdr else "")
    tracks = details.get("audio_tracks") or []
    try:
        if MODERN_TAGS:
            tag = li.getVideoInfoTag()
            tag.addVideoStream(
                xbmc.VideoStreamDetail(
                    width=int(width), height=int(height), codec=vcodec,
                    duration=int(details.get("duration") or 0), hdrType=hdrtype,
                )
            )
            for t in tracks[:4]:
                tag.addAudioStream(
                    xbmc.AudioStreamDetail(channels=int(t.get("channels") or 2), codec=t.get("codec") or "",
                                           language=lang_iso(t.get("lang")))
                )
        else:
            li.addStreamInfo("video", {"width": width, "height": height, "codec": vcodec,
                                       "duration": details.get("duration") or 0})
            for t in tracks[:4]:
                li.addStreamInfo("audio", {"channels": t.get("channels") or 2, "codec": t.get("codec") or "",
                                           "language": lang_iso(t.get("lang"))})
    except Exception:
        pass


def _art(row, season_poster=None):
    poster = tmdb_image_url(season_poster or row.get("poster"), "w500")
    fanart = tmdb_image_url(row.get("backdrop"), "w1280")
    landscape = tmdb_image_url(row.get("backdrop"), "w780")
    art = {}
    if poster:
        art.update(poster=poster, thumb=poster, icon=poster)
    if fanart:
        art.update(fanart=fanart, landscape=landscape)
    else:
        art["fanart"] = FANART
    if not poster:
        art.update(thumb=ICON, icon=ICON, poster=ICON)
    return art


def _tech_line(details, extra=None):
    bits = []
    if details:
        q = details["quality_label"]
        if details.get("hdr"):
            q += f" {details['hdr']}"
        bits.append(f"[B]{q}[/B]")
        if details.get("languages"):
            bits.append(", ".join(details["languages"][:3]))
    if extra:
        bits.extend(extra)
    return color("  ·  ".join(bits)) if bits else ""


def _menu_item(label, icon, plot="", fanart=None, poster=None, label2=""):
    li = xbmcgui.ListItem(label=label, label2=label2, offscreen=True)
    ico = poster or media(icon)
    li.setArt({"icon": ico, "thumb": ico, "poster": ico, "fanart": fanart or FANART})
    if plot:
        _set_info(li, {"title": label, "plot": plot})
    return li


def _context(items):
    return [(label, f"RunPlugin({url})") for label, url in items]


def _title_context(row, is_fav, watched=None):
    mt = "movie" if row.get("media_type") == "movie" else "series"
    items = []
    if mt == "movie":
        items.append(("Elegir enlace / calidad…", url_for(action="play", title_id=row["id"], choose=1)))
    items.append(
        ("Quitar de Mi lista" if is_fav else "Añadir a Mi lista", url_for(action="fav", title_id=row["id"], media=mt))
    )
    if watched is not None:
        items.append(
            (
                ("Marcar como no vista" if watched else "Marcar como vista"),
                url_for(action="watched", title_id=row["id"], media=mt, value=0 if watched else 1),
            )
        )
    out = _context(items)
    out.append(("Más como esta", f"Container.Update({url_for(action='similar', title_id=row['id'])})"))
    if row.get("collection") and mt == "movie":
        saga = url_for(action="list", media="movie", collection=row["collection"], sort="year_asc")
        out.append((f"Ver la saga «{row['collection']}»", f"Container.Update({saga})"))
    return out


def movie_item(row, prog=None, fav=False, label_suffix=""):
    year = int(row.get("year") or 0)
    title = row.get("title") or "Sin título"
    label = f"{title} ({year})" if year else title
    if label_suffix:
        label += label_suffix
    li = xbmcgui.ListItem(label=label, offscreen=True)
    details = link_details(row["best_link"]) if row.get("best_link") else None
    duration = int(row.get("duration_sec") or 0) or (details or {}).get("duration") or 0
    extra = []
    if duration:
        extra.append(format_duration(duration))
    n = int(row.get("nlinks") or 0)
    if n > 1:
        extra.append(f"{n} versiones")
    header = _tech_line(details, extra)
    overview = row.get("overview") or "Sin sinopsis."
    watched = bool(prog and prog.get("watched"))
    resume = None
    if prog and not watched and float(prog.get("position") or 0) > 0:
        total = float(prog.get("total") or 0) or float(duration or 0)
        if total > 0:
            resume = (float(prog["position"]), total)
            header = color(f"Te quedaste en {format_clock(prog['position'])}", "FFFFD27A") + "\n" + header
    info = {
        "title": title,
        "originaltitle": row.get("original_title") or "",
        "plot": f"{header}\n\n{overview}" if header else overview,
        "tagline": CATEGORY_LABELS.get(row.get("category") or "", row.get("category") or ""),
        "year": year or None,
        "rating": row.get("rating") or 0,
        "duration": duration or None,
        "genres": split_genres(row.get("genres")),
        "imdbnumber": row.get("imdb_id") or "",
        "mediatype": "movie",
        "premiered": row.get("release_date") or "",
        "set": row.get("collection") or "",
        "dateadded": (row.get("added_at") or "")[:19],
        "playcount": 1 if watched else 0,
        "uniqueids": {k: v for k, v in (("tmdb", row.get("tmdb_id")), ("imdb", row.get("imdb_id"))) if v},
        "resume": resume,
    }
    _set_info(li, info)
    _set_streams(li, details)
    li.setArt(_art(row))
    li.addContextMenuItems(_title_context(row, fav, watched=watched))
    li.setProperty("IsPlayable", "true")
    return li


def series_item(row, progress_map=None, fav=False, label_suffix=""):
    year = int(row.get("year") or 0)
    title = row.get("title") or "Sin título"
    label = f"{title} ({year})" if year else title
    if label_suffix:
        label += label_suffix
    li = xbmcgui.ListItem(label=label, offscreen=True)
    total_eps = int(row.get("neps") or 0)
    watched_eps = 0
    if progress_map:
        watched_eps = sum(1 for p in progress_map.values() if p.get("watched"))
    nseasons = len({s.get("number") for s in row.get("seasons_list") or [] if isinstance(s, dict)})
    extra = []
    if total_eps:
        extra.append(f"{total_eps} episodios")
    if watched_eps:
        extra.append(f"{watched_eps} vistos")
    header = color("  ·  ".join(extra)) if extra else ""
    overview = row.get("overview") or "Sin sinopsis."
    all_watched = total_eps > 0 and watched_eps >= total_eps
    _set_info(
        li,
        {
            "title": title,
            "tvshowtitle": title,
            "originaltitle": row.get("original_title") or "",
            "plot": f"{header}\n\n{overview}" if header else overview,
            "tagline": CATEGORY_LABELS.get(row.get("category") or "", row.get("category") or ""),
            "year": year or None,
            "rating": row.get("rating") or 0,
            "genres": split_genres(row.get("genres")),
            "imdbnumber": row.get("imdb_id") or "",
            "mediatype": "tvshow",
            "premiered": row.get("release_date") or "",
            "dateadded": (row.get("added_at") or "")[:19],
            "playcount": 1 if all_watched else 0,
            "uniqueids": {k: v for k, v in (("tmdb", row.get("tmdb_id")), ("imdb", row.get("imdb_id"))) if v},
        },
    )
    if total_eps:
        li.setProperty("TotalEpisodes", str(total_eps))
        li.setProperty("WatchedEpisodes", str(watched_eps))
        li.setProperty("UnWatchedEpisodes", str(max(0, total_eps - watched_eps)))
    if nseasons:
        li.setProperty("TotalSeasons", str(nseasons))
    li.setArt(_art(row))
    li.addContextMenuItems(_title_context(row, fav, watched=all_watched if total_eps else None))
    return li


def add_titles(rows, show_type=False):
    """Añade películas y series al directorio actual."""
    items = title_items(rows, show_type)
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))


def title_items(rows, show_type=False):
    """(url, ListItem, carpeta) para películas y series.""" 
    fav_m = set(ud().favorite_ids("movie"))
    fav_s = set(ud().favorite_ids("series"))
    prog_m = ud().all_for("movie")
    prog_e = ud().all_for("series")
    by_series = {}
    for p in prog_e.values():
        by_series.setdefault(p["title_id"], {})[p["key"]] = p
    items = []
    for r in rows:
        if r.get("media_type") == "movie":
            suffix = "  " + color("· Película", MUTED) if show_type else ""
            li = movie_item(r, prog_m.get(movie_key(r["id"])), r["id"] in fav_m, suffix)
            items.append((url_for(action="play", title_id=r["id"]), li, False))
        else:
            suffix = "  " + color("· Serie", MUTED) if show_type else ""
            li = series_item(r, by_series.get(r["id"]), r["id"] in fav_s, suffix)
            items.append((url_for(action="show", title_id=r["id"]), li, True))
    return items


def _pinned(li, where="top"):
    """Fija el elemento arriba/abajo aunque el usuario cambie el orden en Kodi."""
    li.setProperty("SpecialSort", where)
    return li


def _sorts(*methods):
    for m in methods:
        xbmcplugin.addSortMethod(HANDLE, m)


LIST_SORTS = (
    xbmcplugin.SORT_METHOD_UNSORTED,
    xbmcplugin.SORT_METHOD_LABEL_IGNORE_THE,
    xbmcplugin.SORT_METHOD_VIDEO_YEAR,
    xbmcplugin.SORT_METHOD_VIDEO_RATING,
    xbmcplugin.SORT_METHOD_DATEADDED,
)


# =============================================================================
# Vistas
# =============================================================================
def continue_entries(db, limit=40):
    """Lo que el usuario está viendo: películas a medias y el siguiente episodio de cada serie."""
    out = []
    for p in ud().continue_watching(limit=limit * 2):
        row = db.get_title(p["title_id"])
        if not row:
            continue
        if p["media_type"] == "movie":
            if p["watched"] or float(p["position"] or 0) <= 0:
                continue
            out.append({"kind": "movie", "row": row, "prog": p})
        else:
            season, episode = p["season"], p["episode"]
            if season is None or episode is None:
                continue
            if p["watched"]:
                nxt = db.get_next_episode(p["title_id"], season, episode)
                if not nxt:
                    continue
                nprog = ud().get(episode_key(p["title_id"], *nxt))
                if nprog and nprog.get("watched"):
                    continue
                out.append({"kind": "episode", "row": row, "season": nxt[0], "episode": nxt[1],
                            "prog": nprog, "next": True})
            else:
                out.append({"kind": "episode", "row": row, "season": season, "episode": episode, "prog": p,
                            "next": False})
        if len(out) >= limit:
            break
    return out


def show_root():
    xbmcplugin.setPluginCategory(HANDLE, "Nebula")
    source = catalog_source.read_source(ADDON, profile_dir())
    has_db = catalog_source.read_meta(db_path()) is not None
    if not has_db and not catalog_source.is_configured(source):
        run_wizard()
        has_db = catalog_source.read_meta(db_path()) is not None
    db = ensure_catalog(interactive=False) if (has_db or catalog_source.is_configured(source)) else None
    if db is not None:
        _request_update_if_stale(source)

    items = []
    if db is None:
        li = _menu_item("Configurar Nebula", "wizard",
                        "Te guío paso a paso: se descarga el catálogo y vinculas tu cuenta en un minuto.")
        items.append((url_for(action="setup"), li, False))
    else:
        nm, ns = db.counts()
        cont = continue_entries(db, limit=40)
        if cont:
            first = cont[0]["row"]
            li = _menu_item("Seguir viendo", "continue",
                            f"{color(str(len(cont)) + (' pendiente' if len(cont) == 1 else ' pendientes'))}\n\nRetoma justo donde lo dejaste y "
                            "el siguiente episodio de tus series.", fanart=tmdb_image_url(first.get("backdrop"), "w1280") or None,
                            label2=str(len(cont)))
            items.append((url_for(action="continue"), li, True))
        if nm:
            li = _menu_item("Películas", "movies", f"{color(str(nm) + ' películas')}\n\nNovedades, populares, "
                            "mejor valoradas, géneros, décadas y sagas.", label2=str(nm))
            items.append((url_for(action="movies"), li, True))
        if ns:
            li = _menu_item("Series", "series", f"{color(str(ns) + ' series')}\n\nCon temporadas, episodios y "
                            "paso automático al siguiente episodio.", label2=str(ns))
            items.append((url_for(action="series"), li, True))
        nfav = len(ud().favorites())
        li = _menu_item("Mi lista", "mylist",
                        (f"{color(str(nfav) + ' guardadas')}\n\n" if nfav else "")
                        + "Lo que guardas para ver más tarde. Añade títulos desde el menú contextual "
                          "(botón de opciones o clic derecho).", label2=str(nfav) if nfav else "")
        items.append((url_for(action="mylist"), li, True))
        li = _menu_item("Buscar", "search", "Busca por título, título original, saga, año, género o ID de "
                        "IMDb/TMDB. Entiende faltas de ortografía y tildes.")
        items.append((url_for(action="search_menu"), li, True))
    li = _menu_item("Ajustes y herramientas", "settings", "Cuentas, catálogo, asistente y estado del addon.")
    items.append((url_for(action="tools"), li, True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_NONE)
    _end(cache=False)


def _category_entries(db, media_type):
    cats = db.facets(media_type, "category")
    return cats if len(cats) > 1 else []


def show_media_menu(media_type):
    db = ensure_catalog()
    if db is None:
        return _end(False)
    is_movie = media_type == "movie"
    xbmcplugin.setPluginCategory(HANDLE, "Películas" if is_movie else "Series")
    noun = "películas" if is_movie else "series"
    entries = [
        ("Novedades", "new", "recent",
         "Lo último que ha llegado al catálogo." if is_movie else "Series con episodios nuevos."),
        ("Populares", "popular", "popular", f"Las {noun} que más se están viendo."),
        ("Mejor valoradas", "toprated", "rating", f"Las {noun} con mejor nota (ponderada por popularidad)."),
        (f"Todas las {noun}", "all", "title", "El catálogo completo, de la A a la Z."),
    ]
    items = []
    for label, icon, sort, plot in entries:
        li = _menu_item(label, icon, plot)
        items.append((url_for(action="list", media=media_type, sort=sort), li, True))
    if is_movie:
        n4k = db.browse_page("movie", per_page=1, quality="4k", sort="popular")[1]
        if n4k:
            li = _menu_item("En 4K", "uhd", color(f"{n4k} película{'s' if n4k != 1 else ''} en 4K") +
                            "\n\nPara lucir la tele: lo mejor del catálogo en máxima calidad.", label2=str(n4k))
            items.append((url_for(action="list", media="movie", quality="4k", sort="popular"), li, True))
    if s_bool("show_random", True):
        li = _menu_item("Sorpréndeme", "random", f"¿No sabes qué ver? Una selección al azar de {noun} bien "
                        "valoradas que aún no has visto. Cada vez, distinta.")
        items.append((url_for(action="random", media=media_type), li, True))

    for c in _category_entries(db, media_type):
        sample = c["sample"] or {}
        label = CATEGORY_LABELS.get(c["name"], c["name"])
        li = _menu_item(label, "genres", f"{color(str(c['count']) + ' títulos')}",
                        fanart=tmdb_image_url(sample.get("backdrop"), "w1280") or None,
                        poster=tmdb_image_url(sample.get("poster"), "w500") or None, label2=str(c["count"]))
        items.append((url_for(action="list", media=media_type, category=c["name"], sort="popular"), li, True))

    li = _menu_item("Géneros", "genres", "Acción, comedia, drama, terror…")
    items.append((url_for(action="facet", media=media_type, field="genre"), li, True))
    if is_movie:
        li = _menu_item("Por décadas", "decades", "De los clásicos a los estrenos.")
        items.append((url_for(action="facet", media=media_type, field="decade"), li, True))
        if db.facets("movie", "collection"):
            li = _menu_item("Sagas y colecciones", "collections", "Todas las películas de una saga, en orden.")
            items.append((url_for(action="facet", media=media_type, field="collection"), li, True))
    li = _menu_item(f"Buscar {noun}", "search", f"Busca solo entre las {noun}.")
    items.append((url_for(action="search_menu", media=media_type), li, True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_NONE)
    _end()


LIST_KEYS = ("media", "sort", "genre", "category", "decade", "collection", "quality", "unseen")
SORT_CHOICES = (
    ("popular", "Populares"),
    ("recent", "Novedades"),
    ("rating", "Mejor valoradas"),
    ("title", "Título (A-Z)"),
    ("year", "Año: más recientes primero"),
    ("year_asc", "Año: más antiguas primero"),
)
SORT_NAMES = dict(SORT_CHOICES)


def _page_size():
    v = s("page_size", "50")
    return int(v) if v.isdigit() else 0  # 0 = todos


def _list_filters(params):
    return {k: params[k] for k in LIST_KEYS if params.get(k) not in (None, "")}


def _hide_watched(params):
    v = params.get("unseen")
    if v in ("0", "1"):
        return v == "1"
    return s_bool("hide_watched")


def _watched_movie_ids():
    return [p["title_id"] for p in ud().all_for("movie").values() if p.get("watched")]


def _list_title(params, media_type, sort):
    return (
        params.get("genre")
        or (CATEGORY_LABELS.get(params["category"], params["category"]) if params.get("category") else "")
        or (_decade_label(params["decade"]) if params.get("decade") else "")
        or params.get("collection")
        or ("En 4K" if params.get("quality") == "4k" else "")
        or {"recent": "Novedades", "popular": "Populares", "rating": "Mejor valoradas"}.get(sort)
        or ("Todas las películas" if media_type == "movie" else "Todas las series")
    )


def _query(db, media_type, params, offset, per_page):
    hide = media_type == "movie" and _hide_watched(params)
    return db.browse_page(
        media_type,
        offset=offset,
        per_page=per_page,
        exclude_ids=_watched_movie_ids() if hide else None,
        quality=params.get("quality"),
        sort=params.get("sort") or "title",
        genre=params.get("genre"),
        category=params.get("category"),
        decade=params.get("decade"),
        collection=params.get("collection"),
    )


def show_list(params):
    db = ensure_catalog()
    if db is None:
        return _end(False)
    media_type = params.get("media") or "movie"
    sort = params.get("sort") or "title"
    per_page = _page_size()
    offset = max(0, int(params.get("offset") or 0))
    rows, total = _query(db, media_type, params, offset, per_page)
    filters = _list_filters(params)
    title = _list_title(params, media_type, sort)
    paged = bool(per_page) and total > per_page
    end = offset + len(rows)
    xbmcplugin.setPluginCategory(HANDLE, f"{title} · {offset + 1}–{end} de {total}" if paged else title)
    xbmcplugin.setContent(HANDLE, "movies" if media_type == "movie" else "tvshows")

    items = []
    hide = media_type == "movie" and _hide_watched(params)
    if offset == 0 and not params.get("collection"):
        state = SORT_NAMES.get(sort, "")
        if hide:
            state += " · sin las vistas"
        li = _menu_item("Ordenar y filtrar", "sort",
                        color(f"Ahora: {state}") + "\n\nCambia el orden o esconde lo que ya has visto.",
                        label2=state)
        items.append((url_for(action="list_options", **filters), _pinned(li), False))
    if sort == "title" and paged:
        li = _menu_item("Ir a la letra…", "letter", "Salta directamente a los títulos que empiezan por una letra.")
        items.append((url_for(action="jump_letter", **filters), _pinned(li), False))
    if not rows:
        li = _menu_item("No hay nada aquí todavía" if not hide else "Ya lo has visto todo por aquí", "info",
                        "Prueba con otro orden o filtro." if hide else "")
        items.append((url_for(action="list_options", **filters), li, False))
    items.extend(title_items(rows))
    if paged and end < total:
        nxt = min(end + per_page, total)
        li = _menu_item("Página siguiente", "page", color(f"Títulos {end + 1}–{nxt} de {total}") +
                        f"\n\nAhora ves del {offset + 1} al {end}.", label2=f"{end + 1}–{nxt}")
        li.addContextMenuItems([
            ("Volver al principio", f"Container.Update({url_for(action='list', **filters)},replace)"),
        ])
        items.append((url_for(action="list", offset=end, **filters), _pinned(li, "bottom"), True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(*LIST_SORTS)
    _end(cache=False)


def list_options(params):
    """Diálogo «Ordenar y filtrar» de una lista; recarga la misma lista con el nuevo criterio."""
    filters = _list_filters(params)
    media_type = filters.get("media") or "movie"
    cur = filters.get("sort") or "title"
    labels, actions = [], []
    for key, name in SORT_CHOICES:
        labels.append(("[B]" + name + "[/B]  " + color("· ahora")) if key == cur else name)
        actions.append(("sort", key))
    if media_type == "movie":
        hide = _hide_watched(params)
        labels.append(color(("Mostrar también las que ya he visto" if hide else "Ocultar las que ya he visto"), MUTED))
        actions.append(("unseen", "0" if hide else "1"))
        if not filters.get("collection"):
            q4 = filters.get("quality") == "4k"
            labels.append(color("Ver todas las calidades" if q4 else "Solo en 4K", MUTED))
            actions.append(("quality", "" if q4 else "4k"))
    idx = [k for k, _ in SORT_CHOICES].index(cur) if cur in SORT_NAMES else 0
    sel = xbmcgui.Dialog().select("Ordenar y filtrar", labels, preselect=idx)
    if sel < 0:
        return
    key, value = actions[sel]
    filters[key] = value
    xbmc.executebuiltin(f"Container.Update({url_for(action='list', **filters)},replace)")


def jump_letter(params):
    db = ensure_catalog()
    if db is None:
        return
    filters = _list_filters(params)
    media_type = filters.get("media") or "movie"
    hide = media_type == "movie" and _hide_watched(params)
    letters = db.letter_offsets(
        media_type,
        exclude_ids=_watched_movie_ids() if hide else None,
        genre=filters.get("genre"),
        category=filters.get("category"),
        decade=filters.get("decade"),
        collection=filters.get("collection"),
    )
    if not letters:
        return
    labels = [f"[B]{l}[/B]   " + color(f"{n} título{'s' if n != 1 else ''}", MUTED) for l, _, n in letters]
    sel = xbmcgui.Dialog().select("Ir a la letra", labels)
    if sel < 0:
        return
    filters["sort"] = "title"
    xbmc.executebuiltin(f"Container.Update({url_for(action='list', offset=letters[sel][1], **filters)})")


def show_similar(title_id):
    db = ensure_catalog()
    if db is None:
        return _end(False)
    base = db.get_title(title_id) or {}
    rows = db.similar(title_id)
    xbmcplugin.setPluginCategory(HANDLE, f"Como «{base.get('title', '')}»")
    xbmcplugin.setContent(HANDLE, "movies" if base.get("media_type") == "movie" else "tvshows")
    if not rows:
        li = _menu_item("No encontramos nada parecido", "similar", "El catálogo aún es pequeño para este título.")
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="noop"), li, False)
    else:
        add_titles(rows)
    _sorts(*LIST_SORTS)
    _end(cache=False)


def show_random(media_type):
    db = ensure_catalog()
    if db is None:
        return _end(False)
    seen = set(_watched_movie_ids()) if media_type == "movie" else set()
    pool = [r for r in db.browse(media_type, sort="popular", with_best_link=False) if r["id"] not in seen]
    good = [r for r in pool if float(r.get("rating") or 0) >= 6.5]
    if len(good) >= 25:
        pool = good
    pick = random.sample(pool, min(25, len(pool)))
    rows = db.browse(media_type, ids=[r["id"] for r in pick]) if pick else []
    random.shuffle(rows)
    xbmcplugin.setPluginCategory(HANDLE, "Sorpréndeme")
    xbmcplugin.setContent(HANDLE, "movies" if media_type == "movie" else "tvshows")
    li = _menu_item("Otra tanda", "random", "Mezcla de nuevo y saca otra selección.")
    items = [(url_for(action="refresh"), _pinned(li), False)]
    items.extend(title_items(rows))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_UNSORTED, *LIST_SORTS[1:])
    _end(cache=False)


def _decade_label(decade):
    d = int(decade)
    if d <= 0:
        return "Sin año"
    return f"Años {d}" if d >= 2000 or d < 1900 else f"Años {str(d)[2:]}"


def show_facet(params):
    db = ensure_catalog()
    if db is None:
        return _end(False)
    media_type = params.get("media") or "movie"
    field = params.get("field") or "genre"
    groups = db.facets(media_type, field)
    names = {"genre": "Géneros", "decade": "Por décadas", "collection": "Sagas y colecciones", "category": "Categorías"}
    xbmcplugin.setPluginCategory(HANDLE, names.get(field, ""))
    xbmcplugin.setContent(HANDLE, "videos")
    items = []
    icon = {"genre": "genres", "decade": "decades", "collection": "collections"}.get(field, "genres")
    for g in groups:
        sample = g["sample"] or {}
        name = g["name"]
        if field == "decade":
            label = _decade_label(name)
        else:
            label = str(name)
        n = g["count"]
        plot = color(f"{n} {'película' if media_type == 'movie' else 'serie'}{'s' if n != 1 else ''}")
        if sample.get("title"):
            plot += f"\n\nCon «{sample['title']}» y más."
        li = _menu_item(label, icon, plot, fanart=tmdb_image_url(sample.get("backdrop"), "w1280") or None,
                        poster=tmdb_image_url(sample.get("poster"), "w500") or None, label2=str(n))
        params_out = {"action": "list", "media": media_type, "sort": "popular"}
        if field == "decade":
            params_out.update(decade=name, sort="popular")
        elif field == "collection":
            params_out.update(collection=name, sort="year_asc")
        else:
            params_out[field] = name
        items.append((url_for(**params_out), li, True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_UNSORTED, xbmcplugin.SORT_METHOD_LABEL)
    _end()


def show_series(title_id):
    """Pantalla de una serie: si solo hay una temporada, directamente sus episodios."""
    db = ensure_catalog()
    if db is None:
        return _end(False)
    seasons = db.list_seasons(title_id)
    if len(seasons) == 1:
        return show_episodes(title_id, seasons[0]["season"], db=db, single=True)
    row = db.get_title(title_id) or {}
    name = row.get("title") or "Serie"
    xbmcplugin.setPluginCategory(HANDLE, name)
    xbmcplugin.setContent(HANDLE, "seasons")
    progress = ud().for_title(title_id, "series")
    items = []
    nxt = _series_next_up(db, title_id, progress)
    if nxt:
        items.append(_next_up_item(row, nxt))
    for se in seasons:
        snum = se["season"]
        label = se.get("name") or (f"Temporada {snum}" if snum > 0 else "Especiales")
        li = xbmcgui.ListItem(label=label, offscreen=True)
        watched = sum(1 for p in progress.values() if p.get("season") == snum and p.get("watched"))
        total = se["ep_count"]
        extra = [f"{total} episodios"]
        if watched:
            extra.append(f"{watched} vistos")
        if se.get("air_date"):
            extra.append(se["air_date"][:4])
        _set_info(li, {"title": label, "tvshowtitle": name, "season": snum, "mediatype": "season",
                       "plot": color("  ·  ".join(extra)) + "\n\n" + (row.get("overview") or ""),
                       "playcount": 1 if total and watched >= total else 0,
                       "premiered": se.get("air_date") or ""})
        li.setProperty("TotalEpisodes", str(total))
        li.setProperty("WatchedEpisodes", str(watched))
        li.setProperty("UnWatchedEpisodes", str(max(0, total - watched)))
        li.setArt(_art(row, season_poster=se.get("poster")))
        li.addContextMenuItems(
            _context([
                ("Marcar temporada como vista", url_for(action="watched", title_id=title_id, media="series",
                                                        season=snum, value=1)),
                ("Marcar temporada como no vista", url_for(action="watched", title_id=title_id, media="series",
                                                           season=snum, value=0)),
            ])
        )
        items.append((url_for(action="episodes", title_id=title_id, season=snum), li, True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_NONE)
    _end()


def _series_next_up(db, title_id, progress):
    """(season, episode, prog) del episodio con el que seguir, o None si no hay actividad."""
    if not progress:
        return None
    last = max(progress.values(), key=lambda p: p["updated_at"])
    if last.get("season") is None or last.get("episode") is None:
        return None
    if not last.get("watched"):
        return last["season"], last["episode"], last
    if last.get("watched"):
        nxt = db.get_next_episode(title_id, last["season"], last["episode"])
        if nxt and not (progress.get(episode_key(title_id, *nxt)) or {}).get("watched"):
            return nxt[0], nxt[1], progress.get(episode_key(title_id, *nxt))
    return None


def _next_up_item(row, nxt):
    season, episode, prog = nxt
    resuming = bool(prog and float(prog.get("position") or 0) > 0 and not prog.get("watched"))
    verb = "Continuar" if resuming else "Siguiente"
    label = f"{verb}: {season}x{episode:02d}"
    li = xbmcgui.ListItem(label=f"[B]{label}[/B]", offscreen=True)
    plot = color(f"Te quedaste en {format_clock(prog['position'])}") if resuming else color("Tu próximo episodio")
    _set_info(li, {"title": label, "tvshowtitle": row.get("title") or "", "season": season, "episode": episode,
                   "mediatype": "episode", "plot": plot + "\n\n" + (row.get("overview") or "")})
    art = _art(row)
    art.update(icon=media("next"), thumb=media("next"))
    li.setArt(art)
    li.setProperty("IsPlayable", "true")
    return (url_for(action="play", title_id=row["id"], season=season, episode=episode), li, False)


def show_episodes(title_id, season, db=None, single=False):
    db = db or ensure_catalog()
    if db is None:
        return _end(False)
    row = db.get_title(title_id) or {}
    name = row.get("title") or "Serie"
    season = int(season)
    xbmcplugin.setPluginCategory(HANDLE, name if single else f"{name} · Temporada {season}")
    xbmcplugin.setContent(HANDLE, "episodes")
    season_meta = next((x for x in db.list_seasons(title_id) if x["season"] == season), {})
    progress = ud().for_title(title_id, "series")
    best = db.episode_best_links(title_id, season)
    fav = ud().is_favorite(title_id, "series")
    items = []
    if single:
        nxt = _series_next_up(db, title_id, progress)
        if nxt:
            items.append(_next_up_item(row, nxt))
    for ep in db.list_episodes(title_id, season):
        e = ep["episode"]
        prog = progress.get(episode_key(title_id, season, e))
        watched = bool(prog and prog.get("watched"))
        details = link_details(best[e]) if e in best else None
        label = f"{season}x{e:02d}  Episodio {e}"
        li = xbmcgui.ListItem(label=label, offscreen=True)
        duration = (details or {}).get("duration") or int(row.get("duration_sec") or 0)
        extra = [format_duration(duration)] if duration else []
        if ep.get("link_count", 0) > 1:
            extra.append(f"{ep['link_count']} versiones")
        resume = None
        header = _tech_line(details, extra)
        if prog and not watched and float(prog.get("position") or 0) > 0:
            total = float(prog.get("total") or 0) or float(duration or 0)
            if total:
                resume = (float(prog["position"]), total)
                header = color(f"Te quedaste en {format_clock(prog['position'])}", "FFFFD27A") + "\n" + header
        _set_info(li, {"title": f"Episodio {e}", "tvshowtitle": name, "season": season, "episode": e,
                       "mediatype": "episode", "plot": header + "\n\n" + (row.get("overview") or ""),
                       "duration": duration or None, "playcount": 1 if watched else 0, "resume": resume,
                       "premiered": season_meta.get("air_date") or ""})
        _set_streams(li, details)
        art = _art(row, season_poster=season_meta.get("poster"))
        if row.get("backdrop"):
            art["thumb"] = tmdb_image_url(row.get("backdrop"), "w780")
        li.setArt(art)
        li.addContextMenuItems(
            _context([
                ("Elegir enlace / calidad…", url_for(action="play", title_id=title_id, season=season, episode=e, choose=1)),
                ("Marcar como no visto" if watched else "Marcar como visto",
                 url_for(action="watched", title_id=title_id, media="series", season=season, episode=e,
                         value=0 if watched else 1)),
                ("Marcar hasta aquí como visto",
                 url_for(action="watched_until", title_id=title_id, season=season, episode=e)),
                ("Quitar de Mi lista" if fav else "Añadir serie a Mi lista",
                 url_for(action="fav", title_id=title_id, media="series")),
            ])
        )
        li.setProperty("IsPlayable", "true")
        items.append((url_for(action="play", title_id=title_id, season=season, episode=e), li, False))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_EPISODE, xbmcplugin.SORT_METHOD_UNSORTED)
    _end()


def show_continue():
    db = ensure_catalog()
    if db is None:
        return _end(False)
    xbmcplugin.setPluginCategory(HANDLE, "Seguir viendo")
    entries = continue_entries(db)
    only_movies = all(e["kind"] == "movie" for e in entries)
    xbmcplugin.setContent(HANDLE, "movies" if only_movies else "episodes")
    items = []
    for entry in entries:
        row = entry["row"]
        prog = entry.get("prog")
        hide = ("Quitar de Seguir viendo",
                url_for(action="hide_continue", title_id=row["id"], media="movie" if entry["kind"] == "movie" else "series"))
        if entry["kind"] == "movie":
            best = db.browse("movie", ids=[row["id"]])
            r = best[0] if best else row
            li = movie_item(r, prog, ud().is_favorite(row["id"], "movie"))
            li.addContextMenuItems(_context([hide]))
            items.append((url_for(action="play", title_id=row["id"]), li, False))
        else:
            se, ep = entry["season"], entry["episode"]
            tag = "Siguiente" if entry["next"] else "Continuar"
            label = f"{row.get('title')}  {color(f'{se}x{ep:02d}', MUTED)}"
            li = xbmcgui.ListItem(label=label, offscreen=True)
            resume = None
            plot = color(f"{tag}: temporada {se}, episodio {ep}")
            if prog and not entry["next"] and float(prog.get("position") or 0) > 0 and float(prog.get("total") or 0) > 0:
                resume = (float(prog["position"]), float(prog["total"]))
                plot = color(f"Te quedaste en {format_clock(prog['position'])} · {se}x{ep:02d}")
            _set_info(li, {"title": f"Episodio {ep}", "tvshowtitle": row.get("title") or "", "season": se,
                           "episode": ep, "mediatype": "episode", "resume": resume,
                           "plot": plot + "\n\n" + (row.get("overview") or "")})
            art = _art(row)
            if row.get("backdrop"):
                art["thumb"] = tmdb_image_url(row.get("backdrop"), "w780")
            li.setArt(art)
            li.addContextMenuItems(
                [("Ir a la serie", f"Container.Update({url_for(action='show', title_id=row['id'])})")]
                + _context([
                    ("Elegir enlace / calidad…", url_for(action="play", title_id=row["id"], season=se, episode=ep, choose=1)),
                    hide,
                ])
            )
            li.setProperty("IsPlayable", "true")
            items.append((url_for(action="play", title_id=row["id"], season=se, episode=ep), li, False))
    if not items:
        li = _menu_item("Aún no has empezado nada", "info", "Cuando veas algo aparecerá aquí para seguir donde lo dejaste.")
        items.append((url_for(action="noop"), li, False))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _end(cache=False)


def show_mylist():
    db = ensure_catalog()
    if db is None:
        return _end(False)
    xbmcplugin.setPluginCategory(HANDLE, "Mi lista")
    xbmcplugin.setContent(HANDLE, "movies")
    favs = ud().favorites()
    rows = []
    movies = {r["id"]: r for r in db.browse("movie", ids=[f["title_id"] for f in favs if f["media_type"] == "movie"])}
    series = {r["id"]: r for r in db.browse("series", ids=[f["title_id"] for f in favs if f["media_type"] == "series"])}
    for f in favs:
        r = (movies if f["media_type"] == "movie" else series).get(f["title_id"])
        if r:
            rows.append(r)
    if not rows:
        li = _menu_item("Tu lista está vacía", "mylist",
                        "Abre el menú de opciones sobre cualquier película o serie y elige «Añadir a Mi lista».")
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="noop"), li, False)
        return _end(cache=False)
    add_titles(rows, show_type=bool(movies) and bool(series))
    _sorts(*LIST_SORTS)
    _end(cache=False)


# ----------------------------------------------------------------------------- búsqueda
def show_search_menu(media_type=""):
    noun = {"movie": "películas", "series": "series"}.get(media_type, "")
    xbmcplugin.setPluginCategory(HANDLE, f"Buscar {noun}".strip())
    items = []
    li = _menu_item("[B]Nueva búsqueda…[/B]", "search",
                    "Escribe un título (o parte), el título original, una saga, un año, un género o un ID de "
                    "IMDb/TMDB.\n\n" + color("Da igual las tildes, el orden de las palabras y las faltas: "
                                              "«senor anilos» encuentra El señor de los anillos.", MUTED))
    items.append((url_for(action="search_new", media=media_type), _pinned(li), False))
    for q in ud().searches():
        li = _menu_item(q, "history", "Búsqueda reciente")
        li.addContextMenuItems(_context([
            ("Editar esta búsqueda…", url_for(action="search_new", media=media_type, q=q)),
            ("Borrar esta búsqueda", url_for(action="search_del", q=q)),
            ("Borrar todo el historial", url_for(action="search_clear")),
        ]))
        items.append((url_for(action="search", q=q, media=media_type), li, True))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_NONE)
    _end(cache=False)


def search_new(media_type="", initial=""):
    kb = xbmc.Keyboard(initial, {"movie": "Buscar películas", "series": "Buscar series"}.get(media_type,
                                                                                           "¿Qué quieres ver?"))
    kb.doModal()
    query = (kb.getText() or "").strip() if kb.isConfirmed() else ""
    if query:
        # Acción suelta (no carpeta): así «atrás» vuelve al menú de búsqueda y no reabre el teclado.
        xbmc.executebuiltin(f"Container.Update({url_for(action='search', q=query, media=media_type)})")


def _enrich(db, rows):
    """Añade enlaces/episodios a filas de búsqueda conservando su orden."""
    ids_m = [r["id"] for r in rows if r.get("media_type") == "movie"]
    ids_s = [r["id"] for r in rows if r.get("media_type") != "movie"]
    enriched = {("movie", r["id"]): r for r in db.browse("movie", ids=ids_m)} if ids_m else {}
    enriched.update({("series", r["id"]): r for r in db.browse("series", ids=ids_s)} if ids_s else {})
    return [enriched.get(("movie" if r.get("media_type") == "movie" else "series", r["id"]), r) for r in rows]


def show_search(query, media_type=""):
    db = ensure_catalog()
    if db is None:
        return _end(False)
    results = db.search_titles(query, limit=200, media_type=media_type or None)
    if results:
        ud().add_search(query)  # solo se recuerdan las búsquedas que encontraron algo
    n_all = len(results)
    n_mov = sum(1 for r in results if r.get("media_type") == "movie")
    xbmcplugin.setPluginCategory(HANDLE, f"«{query}» · {len(results)} resultado{'s' if len(results) != 1 else ''}")
    xbmcplugin.setContent(HANDLE, "movies" if media_type != "series" else "tvshows")
    items = []
    if not results:
        li = _menu_item(f"Nada con «{query}»", "search",
                        "Toca aquí para cambiar la búsqueda.\n\nPrueba con menos palabras, el título original "
                        "o el año.")
        items.append((url_for(action="search_new", media=media_type, q=query), _pinned(li), False))
        sugg = db.suggest(query, media_type=media_type or None)
        if sugg:
            li = _menu_item("¿Quizás buscabas…?", "info", "Títulos con un nombre parecido.")
            items.append((url_for(action="noop"), _pinned(li), False))
            items.extend(title_items(_enrich(db, sugg), show_type=not media_type))
        xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
        _sorts(xbmcplugin.SORT_METHOD_UNSORTED)
        return _end(cache=False)

    mixed = 0 < n_mov < n_all
    if mixed and not media_type:
        for mt, n, label, icon in (("movie", n_mov, "Solo películas", "movies"),
                                   ("series", n_all - n_mov, "Solo series", "series")):
            li = _menu_item(label, icon, color(f"{n} resultado{'s' if n != 1 else ''}"), label2=str(n))
            items.append((url_for(action="search", q=query, media=mt), _pinned(li), True))
    li = _menu_item("Buscar otra cosa…", "search", "Abre el teclado con esta búsqueda para retocarla.")
    items.append((url_for(action="search_new", media=media_type, q=query), _pinned(li, "bottom"), False))
    items[-1:-1] = title_items(_enrich(db, results), show_type=mixed and not media_type)
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_UNSORTED, *LIST_SORTS[1:])
    _end(cache=False)


# ----------------------------------------------------------------------------- herramientas
def show_tools():
    xbmcplugin.setPluginCategory(HANDLE, "Ajustes y herramientas")
    meta = catalog_source.read_meta(db_path()) or {}
    when = ""
    if meta.get("imported_at"):
        when = time.strftime("%d/%m/%Y %H:%M", time.localtime(int(meta["imported_at"])))
    accounts = []
    if s("alldebrid_apikey"):
        accounts.append("AllDebrid")
    entries = [
        ("Asistente de configuración", "wizard", url_for(action="setup"),
         "Vuelve a configurar el catálogo y la cuenta paso a paso."),
        ("Actualizar catálogo ahora", "refresh", url_for(action="reload_catalog"),
         (color(f"Última actualización: {when}") + "\n\n" if when else "")
         + f"{meta.get('movie_count', '0')} películas · {meta.get('series_count', '0')} series · "
           f"{meta.get('link_count', '0')} enlaces"),
        ("Cuenta AllDebrid", "account", url_for(action="accounts"),
         color("Estado: " + ("vinculada" if accounts else "sin vincular")) + "\n\n"
         "Vincula tu cuenta de AllDebrid con un código QR, sin escribir claves."),
        ("Todos los ajustes", "settings", url_for(action="settings"), "Calidad, reanudación, siguiente episodio…"),
    ]
    items = []
    for label, icon, u, plot in entries:
        items.append((u, _menu_item(label, icon, plot), False))
    xbmcplugin.addDirectoryItems(HANDLE, items, len(items))
    _sorts(xbmcplugin.SORT_METHOD_NONE)
    _end(cache=False)


# =============================================================================
# Reproducción
# =============================================================================
def get_providers():
    ad_key = s("alldebrid_apikey").strip()
    return [("AllDebrid", AllDebridClient(ad_key))] if ad_key else []


def _resolve_nebula_ref(primary, previous, progress, base_pct, label):
    if not nebula_resolver.is_nebula_ref(primary):
        return primary, previous
    public_id = nebula_resolver.extract_public_id(primary)
    progress.update(base_pct, f"{label}\nObteniendo enlace desde Nebula…")
    boot = nbxsync.load_bootstrap()
    base_url, app_secret = nebula_resolver.get_resolver_config(boot)
    addon_ver = ADDON.getAddonInfo("version") or ""
    kodi_ver = xbmc.getInfoLabel("System.BuildVersion") or ""
    try:
        data = nebula_resolver.resolve_link(
            public_id,
            base_url=base_url,
            app_secret=app_secret,
            addon_version=addon_ver,
            kodi_version=kodi_ver,
            cancel_cb=progress.iscanceled,
        )
    except nebula_resolver.ResolverError as err:
        if err.code == "CANCELLED":
            raise AllDebridError("CANCELLED", "Cancelado")
        raise RuntimeError(err.message)
    return data["url"], (data.get("previous_url") or previous).strip()


def _unlock(providers, link, progress, base_pct, label):
    errors = []
    primary = link.get("url") or ""
    previous = (link.get("previous_url") or "").strip()
    primary, previous = _resolve_nebula_ref(primary, previous, progress, base_pct, label)
    for pname, client in providers:
        if progress.iscanceled():
            raise AllDebridError("CANCELLED", "Cancelado")
        progress.update(base_pct, f"{label}\nPidiendo el enlace a {pname}…")
        try:
            return pname, client.unlock_link(primary, cancel_cb=progress.iscanceled)
        except AllDebridError as err:
            if err.code == "CANCELLED":
                raise
            if previous and err.code in ("LINK_DOWN", "LINK_ERROR", "LINK_HOST_UNAVAILABLE"):
                progress.update(base_pct + 5, f"{label}\n{pname}: probando el enlace anterior…")
                try:
                    return pname, client.unlock_link(previous, cancel_cb=progress.iscanceled)
                except AllDebridError as prev_err:
                    if prev_err.code == "CANCELLED":
                        raise
                    errors.append(f"{pname}: {prev_err.message}")
            else:
                errors.append(f"{pname}: {err.message}")
    raise RuntimeError("\n".join(errors) or "No se pudo desbloquear el enlace")


def _prepare(link, providers, progress, label, pct):
    """Desbloquea el enlace en el proveedor debrid y devuelve dict de reproducción directa."""
    if is_obfuscated_link(link):
        raise RuntimeError("Este enlace antiguo está cifrado y ya no es compatible. Actualiza el catálogo.")
    used, unlocked = _unlock(providers, link, progress, pct, label)
    direct = unlocked["link"]
    details = link_details(link)
    return {"url": direct, "ext": details["ext"], "seekable": True, "provider": used, "details": details}


def _quality_allowed(links):
    cap = s("max_quality", "0")
    order = {"4k": 4, "1080p": 3, "720p": 2, "sd": 1}
    limit = {"1": 3, "2": 2}.get(cap)
    if not limit:
        return links
    allowed = [l for l in links if order[link_details(l)["quality"]] <= limit]
    return allowed or links


def _link_dialog(heading, links, preselect=-1, last_link_id=None):
    entries = []
    for l in links:
        title, subtitle, d = link_display(l)
        if last_link_id and int(l.get("id") or 0) == int(last_link_id):
            title += "  " + color("· el último que usaste", MUTED)
        li = xbmcgui.ListItem(label=title, label2=subtitle or " ")
        badge = media({"4k": "q_4k", "1080p": "q_1080p", "720p": "q_720p"}.get(d["quality"], "q_sd"))
        li.setArt({"icon": badge, "thumb": badge})
        entries.append(li)
    close_busy()
    return xbmcgui.Dialog().select(heading, entries, preselect=preselect, useDetails=True)


def play(params):
    """Desde una lista (HANDLE >= 0) el elemento es reproducible: Kodi pregunta si reanudar y nosotros
    resolvemos la URL. Desde RunPlugin (siguiente episodio, «Elegir enlace») reproducimos nosotros."""
    resolved = HANDLE >= 0
    li = None
    try:
        li = _play(params, resolved)
    finally:
        if resolved:
            if li is not None:
                xbmcplugin.setResolvedUrl(HANDLE, True, li)
            else:
                xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
    if li is not None and not resolved:
        xbmc.Player().play(li.getPath(), li)


def _play(params, resolved):
    title_id = int(params["title_id"])
    is_ep = params.get("season") not in (None, "")
    season = int(params["season"]) if is_ep else None
    episode = int(params["episode"]) if is_ep else None
    auto = params.get("auto") == "1"
    choose = params.get("choose") == "1"
    from_start = params.get("from_start") == "1"

    db = ensure_catalog()
    if db is None:
        return
    row = db.get_title(title_id)
    if not row:
        notify("Este título ya no está en el catálogo")
        return
    links = db.list_episode_links(title_id, season, episode) if is_ep else db.list_movie_links(title_id)
    if not links:
        xbmcgui.Dialog().ok("Nebula", "Este título no tiene enlaces ahora mismo.")
        return
    name = row.get("title") or ""
    label = f"[B]{name}[/B]" + (f"  {season}x{episode:02d}" if is_ep else "")

    key = episode_key(title_id, season, episode) if is_ep else movie_key(title_id)
    prog = ud().get(key)

    # 1) ¿Reanudar?
    start = 0.0
    if not resolved and prog and not prog.get("watched") and float(prog.get("position") or 0) > 0 and not from_start:
        mode = s("resume_mode", "0")
        pos = float(prog["position"])
        if mode == "1" or auto:
            start = pos
        elif mode == "0":
            close_busy()
            sel = xbmcgui.Dialog().contextmenu([f"Reanudar desde {format_clock(pos)}", "Empezar desde el principio"])
            if sel < 0:
                return
            start = pos if sel == 0 else 0.0

    # 2) ¿Qué enlace?
    providers = get_providers()
    if not providers:
        close_busy()
        if xbmcgui.Dialog().yesno(
            "Nebula · Falta tu cuenta",
            "Para reproducir necesitas vincular AllDebrid.\n¿Lo hacemos ahora? Solo tienes que "
            "escanear el QR o escribir un código en el móvil.",
            nolabel="Ahora no", yeslabel="Vincular",
        ):
            accounts_action()
            providers = get_providers()
        if not providers:
            return

    candidates = _quality_allowed(links)
    last_link_id = (prog or {}).get("link_id")
    ask = choose or (s("link_mode", "0") == "0" and len(candidates) > 1 and not auto)
    failed = set()
    heading = f"{name}{f'  {season}x{episode:02d}' if is_ep else ''} · Elige versión"

    while True:
        remaining = [l for l in candidates if l["id"] not in failed]
        if not remaining:
            xbmcgui.Dialog().ok("Nebula · No se pudo reproducir", "Ninguna de las versiones funciona ahora mismo. "
                                "Prueba más tarde o con otra cuenta debrid.")
            return
        if ask:
            pre = next((i for i, l in enumerate(remaining) if last_link_id and l["id"] == last_link_id), 0)
            idx = _link_dialog(heading, remaining, preselect=pre, last_link_id=last_link_id)
            if idx < 0:
                return
            order = [remaining[idx]]
        else:
            order = sorted(remaining, key=lambda l: 0 if last_link_id and l["id"] == last_link_id else 1)

        progress = xbmcgui.DialogProgress()
        progress.create("Nebula", f"{label}\nPreparando…")
        result = None
        errors = []
        try:
            for i, link in enumerate(order):
                pct = 10 + int(60 * i / max(1, len(order)))
                if i:
                    progress.update(pct, f"{label}\nEsa versión falla, probando otra ({i + 1}/{len(order)})…")
                try:
                    result = _prepare(link, providers, progress, label, pct)
                    result["link"] = link
                    break
                except AllDebridError as err:
                    if err.code == "CANCELLED":
                        return
                    failed.add(link["id"])
                    errors.append(err.message)
                except Exception as exc:
                    failed.add(link["id"])
                    errors.append(str(exc))
                if progress.iscanceled():
                    return
        finally:
            progress.close()

        if result:
            break
        msg = errors[-1] if errors else "Error desconocido"
        others = [l for l in candidates if l["id"] not in failed]
        if ask and others:
            if xbmcgui.Dialog().yesno("Nebula · Esta versión no funciona", f"{msg}\n\n¿Quieres probar otra versión?",
                                      nolabel="Cancelar", yeslabel="Probar otra"):
                continue
            return
        xbmcgui.Dialog().ok("Nebula · No se pudo reproducir", msg)
        return

    if not result["seekable"]:
        notify(f"{result['provider']} aún está preparando el archivo: se reproduce desde el principio", ms=5000)
        start = 0.0

    li = xbmcgui.ListItem(label=name, path=result["url"])
    li.setMimeType(content_type_for_ext(result["ext"]))
    li.setContentLookup(False)
    info = {
        "title": f"Episodio {episode}" if is_ep else name,
        "tvshowtitle": name if is_ep else "",
        "originaltitle": row.get("original_title") or "",
        "plot": row.get("overview") or "",
        "year": row.get("year") or None,
        "genres": split_genres(row.get("genres")),
        "mediatype": "episode" if is_ep else "movie",
        "season": season,
        "episode": episode,
        "imdbnumber": row.get("imdb_id") or "",
    }
    _set_info(li, info)
    _set_streams(li, result["details"])
    li.setArt(_art(row))

    nxt = db.get_next_episode(title_id, season, episode) if is_ep else None
    pending = {
        "ts": time.time(),
        "key": key,
        "title_id": title_id,
        "media_type": "series" if is_ep else "movie",
        "season": season,
        "episode": episode,
        "link_id": result["link"]["id"],
        "resume": start,
        "url": result["url"].split("|", 1)[0],
        "name": name,
        "next": list(nxt) if nxt else None,
    }
    xbmcgui.Window(10000).setProperty("nebula.pending", json.dumps(pending))
    close_busy()
    return li


# =============================================================================
# Acciones
# =============================================================================
def toggle_fav(params):
    added = ud().toggle_favorite(int(params["title_id"]), params.get("media") or "movie")
    notify("Añadido a Mi lista" if added else "Quitado de Mi lista", media("mylist"))
    refresh_container()


def set_watched(params):
    title_id = int(params["title_id"])
    media_type = params.get("media") or "movie"
    value = params.get("value") == "1"
    if media_type == "movie":
        ud().set_watched([(movie_key(title_id), title_id, "movie", None, None)], value)
    else:
        db = ensure_catalog()
        if db is None:
            return
        if params.get("episode"):
            eps = [(int(params["season"]), int(params["episode"]))]
        else:
            eps = db.list_all_episodes(title_id, int(params["season"]) if params.get("season") else None)
        ud().set_watched([(episode_key(title_id, se, ep), title_id, "series", se, ep) for se, ep in eps], value)
    refresh_container()


def watched_until(params):
    db = ensure_catalog()
    if db is None:
        return
    title_id, season, episode = int(params["title_id"]), int(params["season"]), int(params["episode"])
    eps = [(se, ep) for se, ep in db.list_all_episodes(title_id) if se > 0 and (se, ep) <= (season, episode)]
    ud().set_watched([(episode_key(title_id, se, ep), title_id, "series", se, ep) for se, ep in eps], True)
    refresh_container()


def reload_catalog_action():
    source = catalog_source.read_source(ADDON, profile_dir())
    if not catalog_source.is_configured(source):
        xbmcgui.Dialog().ok("Nebula", "Este addon no trae los datos del catálogo. Instala la versión oficial.")
        return
    before = catalog_source.title_ids(db_path())
    meta = _import_with_dialog(source, "Actualizando tu catálogo")
    if meta:
        new = len(catalog_source.title_ids(db_path()) - before) if before else 0
        xbmcgui.Dialog().ok(
            "Nebula · Catálogo al día",
            f"[B]{meta.get('movie_count', '0')}[/B] películas · [B]{meta.get('series_count', '0')}[/B] series · "
            f"{meta.get('link_count', '0')} enlaces"
            + (f"\n{color(f'{new} títulos nuevos')}" if new else ""),
        )
        refresh_container()


def _account_summary(name, info):
    status = "Premium" if info.get("is_premium") else color("Gratuita (necesitas premium para ver)", "FFFF5A5A")
    until = ""
    if info.get("premium_until"):
        until = time.strftime("%d/%m/%Y", time.localtime(int(info["premium_until"])))
    elif info.get("expiration"):
        until = str(info["expiration"])[:10]
    return (f"Cuenta de {name}: [B]{info.get('username') or '-'}[/B]\nEstado: {status}"
            + (f" hasta el {until}" if until and info.get("is_premium") else ""))


def _link_ok(name, info_fn):
    try:
        xbmcgui.Dialog().ok("Nebula · ¡Cuenta vinculada!", _account_summary(name, info_fn()))
    except AllDebridError:
        notify(f"{name} vinculado")


def link_alldebrid():
    """PIN de AllDebrid con QR: el QR abre alldebrid.com/pin con el PIN ya escrito."""
    close_busy()
    try:
        pin = pin_get()
    except AllDebridError as err:
        xbmcgui.Dialog().ok("Nebula · AllDebrid", f"No se pudo pedir el código.\n{err.message}")
        return False
    try:
        api_key = linkdialog.run(
            MEDIA, profile_dir(), "AllDebrid", pin["user_url"], "alldebrid.com/pin", pin["pin"],
            pin["expires_in"], lambda: pin_check(pin["check"], pin["pin"]), interval=3,
        )
    except AllDebridError as err:
        xbmcgui.Dialog().ok("Nebula · AllDebrid", err.message)
        return False
    if not api_key:
        return False
    ADDON.setSetting("alldebrid_apikey", api_key)
    _link_ok("AllDebrid", lambda: AllDebridClient(api_key).get_account_info())
    return True


def alldebrid_password_info():
    """AllDebrid no deja iniciar sesión desde apps (su web pide captcha): se hace en el móvil vía QR."""
    xbmcgui.Dialog().ok(
        "Nebula · AllDebrid con usuario y contraseña",
        "AllDebrid protege su inicio de sesión con un captcha, así que no se puede hacer desde la tele.\n"
        "Con el QR es igual de fácil: en el móvil inicias sesión con tu usuario y contraseña y queda vinculado.",
    )
    return link_alldebrid()


def choose_link_method(name="AllDebrid"):
    """Menú de métodos para vincular AllDebrid. Devuelve True si quedó vinculada."""
    options = (
        ("Código QR (recomendado)", "Escanéalo con el móvil y confirma; o escribe el PIN en alldebrid.com/pin",
         "qr", link_alldebrid),
        ("Usuario y contraseña", "Se inicia sesión en el móvil (AllDebrid pide un captcha)", "account",
         alldebrid_password_info),
        ("Pegar la clave API", "Si ya la tienes copiada", "settings", type_api_key),
    )
    items = []
    for label, sub, icon, _ in options:
        li = xbmcgui.ListItem(label=label, label2=sub)
        li.setArt({"icon": media(icon), "thumb": media(icon)})
        items.append(li)
    close_busy()
    sel = xbmcgui.Dialog().select(f"Vincular {name}", items, useDetails=True)
    if sel < 0:
        return False
    return options[sel][3]()


def type_api_key(_sel=None):
    sid = "alldebrid_apikey"
    key = xbmcgui.Dialog().input("Pega o escribe la clave API de AllDebrid", defaultt=s(sid),
                                 option=xbmcgui.ALPHANUM_HIDE_INPUT).strip()
    if not key:
        return False
    ADDON.setSetting(sid, key)
    try:
        info = AllDebridClient(key).get_account_info()
        xbmcgui.Dialog().ok("Nebula · Clave correcta", _account_summary("AllDebrid", info))
        return True
    except AllDebridError as err:
        xbmcgui.Dialog().ok("Nebula · La clave no funciona", err.message)
        return False


def accounts_action():
    """Gestor de cuenta AllDebrid: estado + vincular/desvincular."""
    while True:
        linked = bool(s("alldebrid_apikey"))
        entries = []
        li = xbmcgui.ListItem(
            label="AllDebrid  " + (color("· vinculada") if linked else color("· sin vincular", MUTED)),
            label2=("Comprobar cuenta o desvincular" if linked else
                    "Vincular con código QR o clave API"),
        )
        li.setArt({"icon": media("alldebrid"), "thumb": media("alldebrid")})
        entries.append(li)
        li = xbmcgui.ListItem(label="Escribir la clave API a mano", label2="Si prefieres pegar tu clave de AllDebrid")
        li.setArt({"icon": media("settings"), "thumb": media("settings")})
        entries.append(li)
        close_busy()
        idx = xbmcgui.Dialog().select("Cuenta AllDebrid", entries, useDetails=True)
        if idx < 0:
            return
        if idx == 1:
            type_api_key()
            continue
        if not linked:
            choose_link_method("AllDebrid")
            continue
        opt = xbmcgui.Dialog().contextmenu(["Comprobar cuenta", "Volver a vincular", "Desvincular"])
        if opt == 0:
            test_account("AllDebrid")
        elif opt == 1:
            choose_link_method("AllDebrid")
        elif opt == 2 and xbmcgui.Dialog().yesno("Nebula", "¿Desvincular AllDebrid de este dispositivo?"):
            ADDON.setSetting("alldebrid_apikey", "")


def test_account(name="AllDebrid"):
    try:
        info = AllDebridClient(s("alldebrid_apikey")).get_account_info()
        xbmcgui.Dialog().ok(f"Nebula · {name}", _account_summary(name, info))
    except AllDebridError as err:
        xbmcgui.Dialog().ok(f"Nebula · {name}", f"La cuenta no responde bien:\n{err.message}")


def run_wizard():
    close_busy()
    dlg = xbmcgui.Dialog()
    dlg.ok(
        "Bienvenido a Nebula",
        "Vamos a dejarlo listo en dos pasos:\n"
        "[B]1.[/B] Descargar el catálogo (solo, sin hacer nada)\n"
        "[B]2.[/B] Vincular tu cuenta de AllDebrid",
    )

    # Paso 1: catálogo (sale solo del repo de GitHub)
    have_catalog = catalog_source.read_meta(db_path()) is not None
    while True:
        source = catalog_source.read_source(ADDON, profile_dir())
        try:
            fresh = not catalog_source.needs_import(source, db_path())
        except Exception:
            fresh = False
        if have_catalog and fresh:
            break
        meta = _import_with_dialog(source, "Descargando tu catálogo")
        if meta:
            have_catalog = True
            dlg.ok("Paso 1 de 2 · ¡Catálogo listo!",
                   f"[B]{meta.get('movie_count')}[/B] películas y [B]{meta.get('series_count')}[/B] series.\n"
                   "Se mantendrá al día solo.")
            break
        if not dlg.yesno("Nebula", "No se ha podido descargar el catálogo. Revisa la conexión. ¿Probamos otra vez?",
                         nolabel="Salir", yeslabel="Reintentar"):
            return

    # Paso 2: cuenta
    if s("alldebrid_apikey"):
        if not dlg.yesno("Paso 2 de 2 · Cuenta", "Ya tienes AllDebrid vinculado. ¿Quieres cambiarlo?",
                         nolabel="Está bien así", yeslabel="Cambiar"):
            _wizard_done()
            return
    while True:
        opts = []
        for label, sub, icon in (
            ("AllDebrid (QR)", "Escanéalo con el móvil o escribe el PIN en alldebrid.com/pin", "alldebrid"),
            ("Escribir la clave a mano", "Si ya tienes tu clave API de AllDebrid copiada", "settings"),
            ("Ahora no", "Podrás vincularla luego desde «Ajustes y herramientas»", "next"),
        ):
            li = xbmcgui.ListItem(label=label, label2=sub)
            li.setArt({"icon": media(icon)})
            opts.append(li)
        sel = dlg.select("Paso 2 de 2 · Vincula tu cuenta", opts, useDetails=True)
        if sel in (-1, 2):
            break
        ok = (lambda: choose_link_method("AllDebrid"), type_api_key)[sel]()
        if ok:
            break
    _wizard_done()


def _wizard_done():
    ADDON.setSetting("setup_done", "true")
    ready = catalog_source.read_meta(db_path()) is not None and bool(get_providers())
    xbmcgui.Dialog().ok(
        "Nebula · ¡Todo listo!" if ready else "Nebula",
        "Ya puedes disfrutar.\n"
        "Mantén pulsado OK sobre un título para ver más opciones.\n"
        "Lo que empieces aparecerá en «Seguir viendo»."
        if ready else "Puedes terminar la configuración cuando quieras desde «Ajustes y herramientas».",
    )
    refresh_container()


def clear_history_action(which):
    if which == "progress":
        if xbmcgui.Dialog().yesno("Nebula", "¿Borrar todo el historial de reproducción y los vistos?"):
            ud().clear_progress()
            notify("Historial borrado")
    else:
        ud().clear_searches()
        notify("Búsquedas borradas")
        refresh_container()


# =============================================================================
# Router
# =============================================================================
def router(argv):
    global HANDLE, BASE_URL
    BASE_URL = argv[0] if argv and argv[0] else BASE_URL
    HANDLE = int(argv[1]) if len(argv) > 1 and argv[1].lstrip("-").isdigit() else -1
    params = dict(parse_qsl((argv[2] if len(argv) > 2 else "").lstrip("?")))
    action = params.get("action") or ""

    folder_actions = {
        "": show_root,
        "movies": lambda: show_media_menu("movie"),
        "series": lambda: show_media_menu("series"),
        "list": lambda: show_list(params),
        "facet": lambda: show_facet(params),
        "show": lambda: show_series(int(params["title_id"])),
        "seasons": lambda: show_series(int(params["title_id"])),  # compatibilidad con favoritos antiguos
        "episodes": lambda: show_episodes(int(params["title_id"]), int(params["season"])),
        "continue": show_continue,
        "mylist": show_mylist,
        "search_menu": lambda: show_search_menu(params.get("media", "")),
        "search": lambda: show_search(params.get("q", ""), params.get("media", "")) if params.get("q")
        else show_search_menu(params.get("media", "")),
        "tools": show_tools,
        "similar": lambda: show_similar(int(params["title_id"])),
        "random": lambda: show_random(params.get("media") or "movie"),
    }
    other_actions = {
        "play": lambda: play(params),
        "search_new": lambda: search_new(params.get("media", ""), params.get("q", "")),
        "list_options": lambda: list_options(params),
        "jump_letter": lambda: jump_letter(params),
        "refresh": refresh_container,
        "movie_links": lambda: play(params),  # compatibilidad con favoritos antiguos
        "episode_links": lambda: play(params),
        "fav": lambda: toggle_fav(params),
        "watched": lambda: set_watched(params),
        "watched_until": lambda: watched_until(params),
        "hide_continue": lambda: (ud().hide_from_continue(int(params["title_id"]), params.get("media") or "movie"),
                                  refresh_container()),
        "search_del": lambda: (ud().remove_search(params.get("q", "")), refresh_container()),
        "search_clear": lambda: clear_history_action("searches"),
        "clear_progress": lambda: clear_history_action("progress"),
        "reload_catalog": reload_catalog_action,
        "setup": run_wizard,
        "accounts": accounts_action,
        "auth_ad": link_alldebrid,
        "test_alldebrid": lambda: test_account("AllDebrid"),
        "settings": ADDON.openSettings,
        "noop": lambda: None,
    }
    if action in folder_actions:
        folder_actions[action]()
    elif action in other_actions:
        other_actions[action]()
    else:
        show_root()
