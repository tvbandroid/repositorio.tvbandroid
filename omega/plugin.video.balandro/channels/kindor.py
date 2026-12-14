# -*- coding: utf-8 -*-

import re, base64

from platformcode import config, logger, platformtools
from core.item import Item
from core import httptools, scrapertools, servertools, jsontools, tmdb

from lib import serverpls


host = 'https://kindor.pro/'


def do_downloadpage(url, post=None, headers=None):
    data = httptools.downloadpage(url, post=post, headers=headers).data

    return data


def mainlist(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( title = 'Buscar ...', action = 'search', search_type = 'all', text_color = 'yellow' ))

    itemlist.append(item.clone( title = 'Películas', action = 'mainlist_pelis', text_color = 'deepskyblue' ))
    itemlist.append(item.clone( title = 'Series', action = 'mainlist_series', text_color = 'hotpink' ))

    return itemlist


def mainlist_pelis(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( title = 'Buscar película ...', action = 'search', search_type = 'movie', text_color = 'deepskyblue' ))

    itemlist.append(item.clone( title = 'Catálogo', action = 'list_all', url = host + 'peliculas/', search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Estrenos', action = 'list_all', url = host + 'peliculas/estrenos/', search_type = 'movie', text_color='cyan' ))

    itemlist.append(item.clone( title = 'Por género', action = 'generos', search_type = 'movie' ))

    return itemlist


def mainlist_series(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( title = 'Buscar serie ...', action = 'search', search_type = 'tvshow', text_color = 'hotpink' ))

    itemlist.append(item.clone( title = 'Catálogo', action = 'list_all', url = host + 'series/', search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Por género', action = 'generos', search_type = 'tvshow' ))

    return itemlist


def generos(item):
    logger.info()
    itemlist = []

    if item.search_type == 'movie':
        url_gen = host + 'peliculas/'
        text_color = 'deepskyblue'
    else:
        url_gen = host + 'series/'
        text_color = 'hotpink'

    data = do_downloadpage(url_gen)

    bloque = scrapertools.find_single_match(data, '>Géneros<(.*?)</ul>')

    matches = re.compile('<a href="(.*?)">(.*?)</a>').findall(bloque)

    for url, title in matches:
        itemlist.append(item.clone( title = title.capitalize(), action = 'list_all', url = url, text_color=text_color ))

    return itemlist


def list_all(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(item.url)

    bloque = scrapertools.find_single_match(data, '<h1(.*?)</section>')

    patron = '<div class="pogd">.*?href="(.*?)".*?data-src="(.*?)".*?<h3 class="pogd_tit"><a.*?>(.*?)</a>'

    matches = scrapertools.find_multiple_matches(bloque, patron)

    for url, thumb, title in matches:
        if thumb.startswith('//'): thumb = 'https:' + thumb

        if not 'https' in url: url = host[:-1] + url

        tipo = 'movie' if '/pelicula/' in url else 'tvshow'
        sufijo = '' if item.search_type != 'all' else tipo

        if tipo == 'tvshow':
            if item.search_type != 'all':
                if item.search_type == 'movie': continue

            itemlist.append(item.clone( action='temporadas', url=url, title=title, thumbnail=thumb, fmt_sufijo=sufijo,
                                        contentType = 'tvshow', contentSerieName = title, infoLabels={'year': '-'} ))

        if tipo == 'movie':
            if item.search_type != 'all':
                if item.search_type == 'tvshow': continue

            itemlist.append(item.clone( action='findvideos', url=url, title=title, thumbnail=thumb, fmt_sufijo=sufijo,
                                        contentType='movie', contentTitle=title, infoLabels={'year': '-'} ))

    tmdb.set_infoLabels(itemlist)

    if itemlist:
        next_url = scrapertools.find_single_match(bloque, '<div class="pazza">.*?<a class="ffas">.*?<a href="(.*?)"')

        if next_url:
            itemlist.append(item.clone( title = 'Siguientes ...', url = next_url, action = 'list_all', text_color = 'coral' ))

    return itemlist


def temporadas(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(item.url)

    fom = scrapertools.find_single_match(data, "fom:(.*?),hash:")

    jdata = jsontools.load(fom)

    i = 0

    for elem in jdata:
        i +=1

    if i == 1:
        depi = jdata[elem]

        platformtools.dialog_notification(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), 'solo [COLOR tan]Temporada' + str(i) + '[/COLOR]')
        item.page = 0
        item.depi = depi
        item.contentType = 'season'
        item.contentSeason = 1
        itemlist = episodios(item)
        return itemlist


    for elem in jdata:
        depi = jdata[elem]

        season = str(elem)
        if i > 9:
            if len(str(season)) == 1: season = '0' + season 

        titulo = 'Temporada ' + season

        itemlist.append(item.clone( action = 'episodios', title = titulo, page = 0,
                                    depi = depi, contentType = 'season', contentSeason = season, text_color = 'tan' ))

    tmdb.set_infoLabels(itemlist)

    return sorted(itemlist, key=lambda x: x.title)


def episodios(item):
    logger.info()
    itemlist = []

    tab_epis = []

    if not item.page: item.page = 0
    if not item.perpage: item.perpage = 50

    matches = item.depi

    matches = list(matches.items())

    season = str(item.contentSeason)

    if season.startswith('0'): season = season.replace('0', '')

    num_matches = len(matches)

    if item.page == 0 and item.perpage == 50:
        sum_parts = len(matches)

        try:
            tvdb_id = scrapertools.find_single_match(str(item), "'tvdb_id': '(.*?)'")
            if not tvdb_id: tvdb_id = scrapertools.find_single_match(str(item), "'tmdb_id': '(.*?)'")
        except: tvdb_id = ''

        if config.get_setting('channels_charges', default=True):
            item.perpage = sum_parts
            if sum_parts >= 100:
                platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando ' + str(sum_parts) + ' elementos[/COLOR]')
        elif tvdb_id:
            if sum_parts > 50:
                platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando Todos los elementos[/COLOR]')
                item.perpage = sum_parts
        else:
            item.perpage = sum_parts

            if sum_parts >= 1000:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]500[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando 500 elementos[/COLOR]')
                    item.perpage = 500

            elif sum_parts >= 500:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]250[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando 250 elementos[/COLOR]')
                    item.perpage = 250

            elif sum_parts >= 250:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]125[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando 125 elementos[/COLOR]')
                    item.perpage = 125

            elif sum_parts >= 125:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]75[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando 75 elementos[/COLOR]')
                    item.perpage = 75

            elif sum_parts > 50:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos [COLOR cyan][B]Todos[/B][/COLOR] de una sola vez ?'):
                    platformtools.dialog_notification('Kindor', '[COLOR cyan]Cargando ' + str(sum_parts) + ' elementos[/COLOR]')
                    item.perpage = sum_parts
                else: item.perpage = 50

    for epis, info in matches:
        ord_epis = str(epis)

        if len(str(ord_epis)) == 1: ord_epis = '0000' + ord_epis
        elif len(str(ord_epis)) == 2: ord_epis = '000' + ord_epis
        elif len(str(ord_epis)) == 3: ord_epis = '00' + ord_epis
        else:
            if num_matches > 50: ord_epis = '0' + ord_epis

        titulo = '%sx%s %s' % (str(season), str(epis), info['name'])

        thumb = info['img']
        if thumb: thumb = 'https:' + thumb

        jdata = info['all']

        url = item.url + 'temporada/' + str(epis) + '/'

        if num_matches > 50:
            tab_epis.append([ord_epis, url, titulo, thumb, jdata, epis])
        else:
            itemlist.append(item.clone( action = 'findvideos', url=url, title=titulo, thumbnail=thumb, jdata=jdata,
                                        orden = ord_epis,
                                        contentType='episode', contentSeason=item.contentSeason, contentEpisodeNumber=epis ))

    if num_matches > 50:
        tab_epis = sorted(tab_epis, key=lambda x: x[0])

        for orden, url, tit, cov, jdat, epi in tab_epis[item.page * item.perpage:]:
            itemlist.append(item.clone( action = 'findvideos', url = url, title = tit, thumbnail=cov, jdata=jdat,
                                        orden = orden,
                                        contentType='episode', contentSeason=item.contentSeason, contentEpisodeNumber=epi ))

            if len(itemlist) >= item.perpage:
                break

        if itemlist:
            if num_matches > ((item.page + 1) * item.perpage):
                itemlist.append(item.clone( title = "Siguientes ...", action = "episodios", depi = item.depi, orden = '10000',
                                            page = item.page + 1, perpage = item.perpage, text_color = 'coral' ))

        return itemlist

    else:
        return sorted(itemlist, key=lambda i: i.orden)


def findvideos(item):
    logger.info()
    itemlist = []

    ses = 0

    if item.jdata:
        blk = str(item.jdata)
        blk = blk.replace("'", '"')
    else:
        data = do_downloadpage(item.url)
        data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

        blk = scrapertools.find_single_match(str(data), "fom:(.*?)</script>")

    if config.get_setting('finds_plslinks', default=True):
        plslinks = serverpls.findpls(item)

        if plslinks:
            for plslink in plslinks:
                plslink = str(plslink).replace("['", 'url="').replace("']", '"')

                _url = scrapertools.find_single_match(str(plslink), 'url="(.*?)"')

                _lng = scrapertools.find_single_match(str(plslink), ".*?'(.*?)',")

                if not _url: continue

                ses += 1

                servidor = servertools.get_server_from_url(_url)

                other = ''
                if servidor == 'various': other = servertools.corregir_other(_url)
                elif servidor == 'zures': other = servertools.corregir_zures(_url)

                itemlist.append(Item( channel = item.channel, action = 'play', title = '', server=servidor, url=_url,
                                      language=_lng, other = other, age = 'pls'))

    blk = blk.replace('"}}', '","')
    blk = blk.replace('"},"', '"},"{"')

    matches = re.compile('{"(.*?)".*?{"(.*?)".*?"(.*?)"').findall(blk)

    for match in matches:
        ses += 1

        lang = scrapertools.find_single_match(str(match), "'(.*?)'")

        if lang == '0': lang = 'Lat'
        elif lang == '1': lang = 'Esp'
        elif lang == '2': lang = 'Vose'
        else: lang = '?'

        _url = scrapertools.find_single_match(str(match), ",.*?,.*?'(.*?)'")

        if not _url: continue

        url = base64.b64decode(_url).decode("utf-8")

        servidor = servertools.get_server_from_url(url)

        url = url.replace("b'", "").replace("'", "")

        itemlist.append(Item( channel = item.channel, action = 'play', title = '', server=servidor, url=url,
                              language=lang, force_input=True ))

    if not itemlist:
        if not ses == 0:
            platformtools.dialog_notification(config.__addon_name, '[COLOR tan][B]Sin enlaces Soportados[/B][/COLOR]')
            return

    return itemlist


def _news(item):
    logger.info()

    item.url = host + 'peliculas/estrenos/'
    item.search_type = 'movie'

    return list_all(item)


def search(item, texto):
    logger.info()
    try:
        item.url = host + 'buscar/' + texto.replace(" ", "+")
        return list_all(item)
    except:
        import sys
        for line in sys.exc_info():
            logger.error("%s" % line)
        return []

