# -*- coding: utf-8 -*-
"""Progreso local de peliculas para reanudar o empezar de nuevo."""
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
    return os.path.join(profile, 'movie_progress.json')


def _read():
    try:
        with open(_path(), 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(data):
    path = _path()
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def load():
    """Devuelve las peliculas incompletas para mostrarlas en Seguimiento."""
    data = _read()
    result = []
    for ident, original in data.items():
        item = dict(original)
        item['id'] = str(ident)
        item['type'] = 'movie'
        item['media_type'] = 'movie'
        item['title'] = item.get('title') or item.get('name') or 'Película'
        result.append(item)
    result.sort(key=lambda item: float(item.get('updated_at') or 0), reverse=True)
    return result


def ensure_movie(data):
    """Registra metadatos de una película que ha comenzado a reproducirse."""
    if not isinstance(data, dict) or not data.get('id'):
        return
    records = _read()
    ident = str(data.get('id'))
    item = records.get(ident) or {}
    fields = ('title', 'name', 'poster_path', 'backdrop_path', 'overview',
              'release_date', 'vote_average')
    for field in fields:
        if data.get(field) not in (None, ''):
            item[field] = data.get(field)
    item['title'] = item.get('title') or item.get('name') or 'Película'
    item['type'] = 'movie'
    item['media_type'] = 'movie'
    item.setdefault('added_at', time.time())
    item['updated_at'] = time.time()
    records[ident] = item
    _write(records)


def progress_info(ident):
    """Devuelve la posición y duración guardadas de una película."""
    state = _read().get(str(ident)) or {}
    try:
        position = max(0.0, float(state.get('position') or 0))
    except (TypeError, ValueError):
        position = 0.0
    try:
        duration = max(0.0, float(state.get('duration') or 0))
    except (TypeError, ValueError):
        duration = 0.0
    return {'position': position, 'duration': duration}


def position(ident):
    state = _read().get(str(ident)) or {}
    try:
        return max(0.0, float(state.get('position') or 0))
    except (TypeError, ValueError):
        return 0.0


def save_progress(ident, current, duration):
    try:
        current = max(0.0, float(current or 0))
        duration = max(0.0, float(duration or 0))
    except (TypeError, ValueError):
        return
    if not ident or current <= 0:
        return
    data = _read()
    old = data.get(str(ident)) or {}
    old.update({
        'position': current,
        'duration': duration or float(old.get('duration') or 0),
        'updated_at': time.time(),
        'type': 'movie',
        'media_type': 'movie',
    })
    data[str(ident)] = old
    _write(data)


def clear_progress(ident):
    data = _read()
    key = str(ident)
    if key not in data:
        return False
    del data[key]
    _write(data)
    return True
