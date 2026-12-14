# -*- coding: utf-8 -*-
"""Lista personal local de Darky."""
import json
import os
import xbmcvfs
import xbmcaddon

ADDON = xbmcaddon.Addon()


def _path():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
    if not xbmcvfs.exists(profile):
        xbmcvfs.mkdirs(profile)
    return os.path.join(profile, 'my_list.json')


def load():
    try:
        with open(_path(), 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def contains(kind, ident):
    target = (str(kind), str(ident))
    return any((str(x.get('type')), str(x.get('id'))) == target for x in load())


def toggle(item):
    items = load()
    kind, ident = str(item.get('media_type', 'movie')), str(item.get('id', ''))
    found = None
    for existing in items:
        if str(existing.get('type')) == kind and str(existing.get('id')) == ident:
            found = existing
            break
    if found:
        items.remove(found)
        added = False
    else:
        entry = {
            'type': kind, 'id': ident,
            'title': item.get('title') or item.get('name') or 'Sin título',
            'poster_path': item.get('poster_path') or '',
            'backdrop_path': item.get('backdrop_path') or '',
            'overview': item.get('overview') or '',
            'release_date': item.get('release_date') or item.get('first_air_date') or '',
            'vote_average': item.get('vote_average') or 0,
        }
        if kind == 'collection':
            for key in ('collection_type', 'person_id', 'person_name', 'person_profile_path',
                        'person_role', 'person_media_type'):
                entry[key] = item.get(key) or ''
        items.append(entry)
        added = True
    with open(_path(), 'w', encoding='utf-8') as fh:
        json.dump(items, fh, ensure_ascii=False, indent=2)
    return added


def remove(kind, ident):
    """Elimina un título de Mi lista sin alternar accidentalmente su estado."""
    target = (str(kind), str(ident))
    items = load()
    kept = [x for x in items if (str(x.get('type')), str(x.get('id'))) != target]
    changed = len(kept) != len(items)
    if changed:
        with open(_path(), 'w', encoding='utf-8') as fh:
            json.dump(kept, fh, ensure_ascii=False, indent=2)
    return changed
