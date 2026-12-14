# -*- coding: utf-8 -*-

import re

from platformcode import config, logger, platformtools
from core import httptools, scrapertools, tmdb


def findpls(item):
    logger.info()

    plslinks = []

    if config.get_setting('developer_team'):
        platformtools.dialog_notification(config.__addon_name, '[B][COLOR palegreen]Intentar Players Extras[/COLOR][/B]')

    _tmdb_id = scrapertools.find_single_match(str(item), "'imdb_id':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "'IMDBNumber':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "'tmdb_id':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "thumbnail=.*?/ethumb_(.*?)_")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), " 'tt"  + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "'tvdb_id':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id: return plslinks

    if not 'tt' in _tmdb_id: _tmdb_id = 'tt' + _tmdb_id

    _type = scrapertools.find_single_match(str(item), "contentType=.*?'(.*?)'")

    _temporadas = False

    if _type == 'tvshow':
       _temporadas = True
       _type = 'tv'

    if _type == 'episode': _type = 'tv'

    if not _type: return plslinks

    if _type == 'movie':
        _ref = scrapertools.find_single_match(str(item), "contentTitle=.*?'(.*?)'")
    else:
        _ref = scrapertools.find_single_match(str(item), "contentSerieName=.*?'(.*?)'")

    if not _ref: return plslinks

    if _type == 'movie':
        datap = httptools.downloadpage('https://playlatinsrc.co/movie/' + _tmdb_id).data
    else:
        datap = httptools.downloadpage('https://playlatinsrc.co/serial/' + _tmdb_id).data

    if '/unlimplay.' in str(datap):
        plslinks = re_asignar_tmdb(item)
        return plslinks

    if _temporadas:
        plslinks = episodios(item, datap)
        return plslinks

    _id = scrapertools.find_single_match(str(datap), 'id:.*?"(.*?)"')

    if not _id: return plslinks

    _token = scrapertools.find_single_match(str(datap), 'token:.*?"(.*?)"')

    if not _token: return plslinks

    headers = {'Referer': _ref}

    post = {'type': _type, 'id': _id, 'token': _token}

    datae = httptools.downloadpage('https://playlatinsrc.co/api/embed-links', post = post, headers = headers).data

    if _type == 'tv':
        _season = scrapertools.find_single_match(str(item), "'season':(.*?),").strip()

        if not _season: return plslinks

        _epis = scrapertools.find_single_match(str(item), "'episode':(.*?),").strip()

        if not _epis: return plslinks

        if '"version": "latino"' in datae: lng = 'Lat'
        elif '"version": "castellano"' in datae: lng = 'Esp'
        elif '"version": "subtitulado"' in datae: lng = 'Vose'
        else: lng = '?'

        datae = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', str(datae))

        bloque = scrapertools.find_single_match(str(datae), '"season_number": ' + str(_season) + ',.*?"episode_number": ' + str(_epis) + '.*?"sources":(.*?)]')

        datae = bloque

    if '"sources": []' in str(datae):
        plslinks = re_asignar_tmdb(item)
        return plslinks

    sources = scrapertools.find_multiple_matches(str(datae), '"id":(.*?)"rank":')

    for source in sources:
        if 'castellano' in source or 'español' in source: lang = 'Esp'
        elif 'latino' in source: lang = 'Lat'
        elif 'subtitulado' in source: lang = 'Vose'
        else:
            if lng: lang = lng
            else: lang = '?'

        url = scrapertools.find_multiple_matches(str(source), '"url": "(.*?)"')

        if url:
            plslinks.append((lang, url))

    return plslinks


def episodios(item, datap):
    logger.info()

    opciones = []
    valores = []

    datap = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', str(datap))

    matches = scrapertools.find_multiple_matches(str(datap), '<div class="_ep(.*?)</div></div>')

    for match in matches:
        _title = scrapertools.find_single_match(str(match), 'data-label="(.*?)"')

        if not _title: continue

        _season = scrapertools.find_single_match(str(match), 'data-season="(.*?)"')
        _episode = scrapertools.find_single_match(str(match), 'data-episode="(.*?)"')

        if not _season or not _episode: continue

        _title = _title.replace(' — ', ' ').strip()

        opciones.append(platformtools.listitem_to_select('[COLOR hotpink]' + _title + '[/COLOR]'))

        _epis = []
        _epis.append(_title)
        _epis.append(_season)
        _epis.append(_episode)

        valores.append(_epis)

    if not valores:
        platformtools.dialog_notification(config.__addon_name + ' [COLOR palegreen]Players Extras[/COLOR]' , '[B][COLOR cyan]Sin Temporadas ni Episodios[/COLOR][/B]')
        return []

    ret = platformtools.dialog_select('Seleccione Un Episodio', opciones)

    if ret is None: return []

    if ret == -1: return []

    plslinks = []

    opcion = valores[ret]

    titulo = scrapertools.find_single_match(str(opcion), "'(.*?)'")

    titulo = titulo.replace(' — ', ' ').strip()

    nro_temporada = scrapertools.find_single_match(str(opcion), ".*?,.*?'(.*?)'")
    nro_episodio = scrapertools.find_single_match(str(opcion), ".*?,.*?,.*?'(.*?)'")

    _ref = scrapertools.find_single_match(str(item), "contentSerieName=.*?'(.*?)'")

    _id = scrapertools.find_single_match(str(datap), 'id:.*?"(.*?)"')

    _token = scrapertools.find_single_match(str(datap), 'token:.*?"(.*?)"')

    headers = {'Referer': _ref}

    post = {'type': 'tv', 'id': _id, 'token': _token}

    datae = httptools.downloadpage('https://playlatinsrc.co/api/embed-links', post = post, headers = headers).data

    if '"version": "latino"' in datae: lng = 'Lat'
    elif '"version": "castellano"' in datae: lng = 'Esp'
    elif '"version": "subtitulado"' in datae: lng = 'Vose'
    else: lng = '?'

    datae = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', str(datae))

    datae = scrapertools.find_single_match(str(datae), '"season_number": ' + str(_season) + ',.*?"episode_number": ' + str(_epis) + '.*?"sources":(.*?)]')

    sources = scrapertools.find_multiple_matches(str(datae), '"id":(.*?)"rank":')

    for source in sources:
        if 'castellano' in source or 'español' in source: lang = 'Esp'
        elif 'latino' in source: lang = 'Lat'
        elif 'subtitulado' in source: lang = 'Vose'
        else:
            if lng: lang = lng
            else: lang = '?'

        url = scrapertools.find_multiple_matches(str(source), '"url": "(.*?)"')

        if url:
            plslinks.append((lang + ' [COLOR hotpink]' + titulo, url))

    return plslinks


def re_asignar_tmdb(item):
    logger.info()

    plslinks = []

    if config.get_setting('developer_team'):
        platformtools.dialog_notification(config.__addon_name, '[B][COLOR palegreen]Re-Asignando TMDB[/COLOR][/B]')

    try: tmdb.set_infoLabels_item(item)
    except: pass

    _tmdb_id = scrapertools.find_single_match(str(item), "'imdb_id':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "'IMDBNumber':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "'tmdb_id':.*?" + "'" + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "thumbnail=.*?/ethumb_(.*?)_")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), " 'tt"  + "([^']+)" + "'")

    if not _tmdb_id:
        _tmdb_id = scrapertools.find_single_match(str(item), "'tvdb_id':.*?" + "'" + "([^']+)" + "'")

    if not 'tt' in _tmdb_id: _tmdb_id = 'tt' + _tmdb_id

    _type = scrapertools.find_single_match(str(item), "contentType=.*?'(.*?)'")

    _temporadas = False

    if _type == 'tvshow':
       _temporadas = True
       _type = 'tv'

    if _type == 'episode': _type = 'tv'

    if _type == 'movie':
        _ref = scrapertools.find_single_match(str(item), "contentTitle=.*?'(.*?)'")
    else:
        _ref = scrapertools.find_single_match(str(item), "contentSerieName=.*?'(.*?)'")

    if _type == 'movie':
        datap = httptools.downloadpage('https://playlatinsrc.co/movie/' + _tmdb_id).data
    else:
        datap = httptools.downloadpage('https://playlatinsrc.co/serial/' + _tmdb_id).data

    if _temporadas:
        plslinks = episodios(item, datap)
        return plslinks

    _id = scrapertools.find_single_match(str(datap), 'id:.*?"(.*?)"')

    if not _id: return plslinks

    _token = scrapertools.find_single_match(str(datap), 'token:.*?"(.*?)"')

    if not _token: return plslinks

    headers = {'Referer': _ref}

    post = {'type': _type, 'id': _id, 'token': _token}

    datae = httptools.downloadpage('https://playlatinsrc.co/api/embed-links', post = post, headers = headers).data

    if _type == 'tv':
        _season = scrapertools.find_single_match(str(item), "'season':(.*?),").strip()

        _epis = scrapertools.find_single_match(str(item), "'episode':(.*?),").strip()

        if '"version": "latino"' in datae: lng = 'Lat'
        elif '"version": "castellano"' in datae: lng = 'Esp'
        elif '"version": "subtitulado"' in datae: lng = 'Vose'
        else: lng = '?'

        datae = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', str(datae))

        bloque = scrapertools.find_single_match(str(datae), '"season_number": ' + str(_season) + ',.*?"episode_number": ' + str(_epis) + '.*?"sources":(.*?)]')

        datae = bloque

    sources = scrapertools.find_multiple_matches(str(datae), '"id":(.*?)"rank":')

    for source in sources:
        if 'castellano' in source or 'español' in source: lang = 'Esp'
        elif 'latino' in source: lang = 'Lat'
        elif 'subtitulado' in source: lang = 'Vose'
        else:
            if lng: lang = lng
            else: lang = '?'

        url = scrapertools.find_multiple_matches(str(source), '"url": "(.*?)"')

        if url:
            plslinks.append((lang, url))

    return plslinks
