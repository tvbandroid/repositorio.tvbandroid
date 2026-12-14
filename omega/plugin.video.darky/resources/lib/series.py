# -*- coding: utf-8 -*-
"""Seguimiento local de series, episodios vistos y posiciones de reanudacion."""
import json
import os
import time

import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()


def _path():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    if not xbmcvfs.exists(profile):
        xbmcvfs.mkdirs(profile)
    return os.path.join(profile, 'my_series.json')


def _read():
    try:
        with open(_path(), 'r', encoding='utf-8') as fh:
            value = json.load(fh)
        return value if isinstance(value, list) else []
    except Exception:
        return []


def _write(items):
    path = _path()
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as fh:
        json.dump(items, fh, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def _find(items, ident):
    ident = str(ident)
    for item in items:
        if str(item.get('id')) == ident:
            return item
    return None


def load():
    """Devuelve las series seguidas, de actualizacion mas reciente a mas antigua."""
    items = _read()
    items.sort(key=lambda item: float(item.get('updated_at') or item.get('added_at') or 0), reverse=True)
    result = []
    for original in items:
        item = dict(original)
        item['media_type'] = 'tv'
        item['type'] = 'tv'
        result.append(item)
    return result


def ensure_show(data):
    """Registra una serie cuando realmente comienza a reproducirse un episodio."""
    if not isinstance(data, dict) or not data.get('id'):
        return None
    items = _read()
    ident = str(data.get('id'))
    item = _find(items, ident)
    now = time.time()
    if item is None:
        item = {
            'type': 'tv', 'media_type': 'tv', 'id': ident,
            'title': data.get('name') or data.get('title') or 'Sin titulo',
            'name': data.get('name') or data.get('title') or 'Sin titulo',
            'poster_path': data.get('poster_path') or '',
            'backdrop_path': data.get('backdrop_path') or '',
            'overview': data.get('overview') or '',
            'first_air_date': data.get('first_air_date') or '',
            'vote_average': data.get('vote_average') or 0,
            'status': data.get('status') or '',
            'last_episode': data.get('last_episode_to_air') or {},
            'seasons': [], 'episodes': {}, 'added_at': now,
        }
        items.append(item)
    else:
        for field in ('name', 'poster_path', 'backdrop_path', 'overview', 'first_air_date', 'vote_average', 'status'):
            if data.get(field) not in (None, ''):
                item[field] = data.get(field)
        item['title'] = item.get('name') or item.get('title') or 'Sin titulo'
        item['media_type'] = 'tv'
        item['type'] = 'tv'
        if data.get('last_episode_to_air'):
            item['last_episode'] = data.get('last_episode_to_air')

    seasons = data.get('seasons') or []
    if seasons:
        item['seasons'] = [
            {'season_number': int(s.get('season_number') or 0),
             'episode_count': int(s.get('episode_count') or 0),
             'name': s.get('name') or ''}
            for s in seasons
            if int(s.get('season_number') or 0) > 0
        ]
    item['updated_at'] = now
    _write(items)
    return item


def _episode_key(season, episode):
    return '%s:%s' % (int(season), int(episode))


def episode_state(ident, season, episode):
    item = _find(_read(), ident)
    if not item:
        return {}
    return (item.get('episodes') or {}).get(_episode_key(season, episode), {})


def latest_watched_episode(ident):
    """Devuelve la temporada y el episodio vistos más recientemente.

    La fecha de actualización permite reflejar el último capítulo que el
    usuario terminó de ver, aunque haya visto temporadas fuera de orden.
    """
    item = _find(_read(), ident)
    if not item:
        return None
    latest = None
    latest_stamp = -1.0
    for key, state in (item.get('episodes') or {}).items():
        if not state.get('watched'):
            continue
        try:
            season, episode = key.split(':', 1)
            season = int(season)
            episode = int(episode)
            stamp = float(state.get('updated_at') or 0)
        except (TypeError, ValueError):
            continue
        if latest is None or stamp >= latest_stamp:
            latest = {'season': season, 'episode': episode, 'updated_at': stamp}
            latest_stamp = stamp
    return latest


def position(ident, season, episode):
    state = episode_state(ident, season, episode)
    if state.get('watched'):
        return 0
    try:
        return max(0.0, float(state.get('position') or 0))
    except (TypeError, ValueError):
        return 0.0


def save_progress(ident, season, episode, current, duration):
    """Guarda la ultima posicion conocida; nunca marca como visto por detenerse."""
    items = _read()
    item = _find(items, ident)
    if item is None:
        return
    episodes = item.setdefault('episodes', {})
    key = _episode_key(season, episode)
    old = episodes.get(key) or {}
    if old.get('watched'):
        return
    try:
        current = max(0.0, float(current or 0))
        duration = max(0.0, float(duration or 0))
    except (TypeError, ValueError):
        return
    if current <= 0:
        return
    episodes[key] = {
        'position': current,
        'duration': duration or float(old.get('duration') or 0),
        'watched': False,
        'updated_at': time.time(),
    }
    item['updated_at'] = time.time()
    _write(items)


def clear_progress(ident, season, episode):
    """Borra solo el progreso de un episodio, sin tocar otros episodios/series."""
    items = _read()
    item = _find(items, ident)
    if item is None:
        return False
    episodes = item.setdefault('episodes', {})
    key = _episode_key(season, episode)
    if key not in episodes:
        return False
    del episodes[key]
    item['updated_at'] = time.time()
    _write(items)
    return True


def mark_watched(ident, season, episode, duration=0):
    items = _read()
    item = _find(items, ident)
    if item is None:
        return
    episodes = item.setdefault('episodes', {})
    key = _episode_key(season, episode)
    old = episodes.get(key) or {}
    episodes[key] = {
        'position': 0,
        'duration': float(duration or old.get('duration') or 0),
        'watched': True,
        'updated_at': time.time(),
    }
    item['updated_at'] = time.time()
    _write(items)


def season_summary(ident, season):
    item = _find(_read(), ident)
    if not item:
        return 0, 0
    total = 0
    for s in item.get('seasons') or []:
        if int(s.get('season_number') or 0) == int(season):
            total = int(s.get('episode_count') or 0)
            break
    watched = 0
    prefix = str(int(season)) + ':'
    for key, state in (item.get('episodes') or {}).items():
        if key.startswith(prefix) and state.get('watched'):
            watched += 1
    return watched, total


def is_last_episode(ident, season, episode):
    """Solo considera final el ultimo episodio de una serie que TMDb marca como terminada."""
    item = _find(_read(), ident)
    if not item:
        return False
    status = (item.get('status') or '').strip().lower()
    if status not in ('ended', 'canceled', 'cancelled', 'finalizada', 'cancelada'):
        return False
    last_episode = item.get('last_episode') or {}
    if last_episode.get('season_number') is not None and last_episode.get('episode_number') is not None:
        return (int(season) == int(last_episode.get('season_number') or 0) and
                int(episode) == int(last_episode.get('episode_number') or 0))
    seasons = [s for s in (item.get('seasons') or []) if int(s.get('season_number') or 0) > 0]
    if not seasons:
        return False
    final_season = max(seasons, key=lambda s: int(s.get('season_number') or 0))
    return (int(season) == int(final_season.get('season_number') or 0) and
            int(episode) == int(final_season.get('episode_count') or 0) and
            int(final_season.get('episode_count') or 0) > 0)


def remove(ident):
    items = _read()
    kept = [item for item in items if str(item.get('id')) != str(ident)]
    if len(kept) != len(items):
        _write(kept)
        return True
    return False


def time_label(seconds):
    try:
        seconds = max(0, int(float(seconds or 0)))
    except (TypeError, ValueError):
        seconds = 0
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return '%02d:%02d:%02d' % (hours, minutes, secs)
    return '%02d:%02d' % (minutes, secs)
