# -*- coding: utf-8 -*-

import re

from platformcode import config, logger, platformtools
from core.item import Item
from core import httptools, scrapertools, servertools, tmdb

from lib import serverpls

# ~ 1/12/26  Las series no se tratan pq solo hay 24

host = 'https://www.tubeonline.net/'


def do_downloadpage(url, post=None, headers=None):
    data = httptools.downloadpage(url, post=post, headers=headers).data

    return data


def mainlist(item):
    return mainlist_pelis(item)


def mainlist_pelis(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( title = 'Buscar película ...', action = 'search', search_type = 'movie', text_color = 'deepskyblue' ))

    itemlist.append(item.clone( title = 'Catálogo', action = 'list_all', url = host + 'pelicula/', search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Por género', action = 'generos', search_type = 'movie' ))
    itemlist.append(item.clone( title = 'Por año', action = 'anios', search_type = 'movie' ))

    if config.get_setting('mnu_adultos', default=True):
        itemlist.append(item.clone( title = 'Adultos', action = 'list_all', url = host + 'categoria/adultos-18/', group = '+18', search_type = 'movie', text_color = 'orange' ))

    return itemlist


def generos(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(host)

    bloque = scrapertools.find_single_match(data, '>Géneros<(.*?)</ul>')

    matches = scrapertools.find_multiple_matches(bloque, 'href="(.*?)">(.*?)</a>')

    for url, title in matches:
        if not config.get_setting('mnu_adultos', default=True):
            if title == 'Peliculas Porno +18': continue

        if title == 'News': continue

        group = ''

        if title == 'Peliculas Porno +18': group = '+18'

        title = title.replace('&amp;', '&')

        title = title.capitalize()

        itemlist.append(item.clone( action = 'list_all', title = title, url = url, group = group, text_color = 'deepskyblue' ))

    return itemlist


def anios(item):
    logger.info()
    itemlist = []

    from datetime import datetime
    current_year = int(datetime.today().year)

    for x in range(current_year, 1954, -1):
        url = host + 'fecha-estreno/' + str(x) + '/'

        itemlist.append(item.clone( title = str(x), url = url, action = 'list_all', text_color='deepskyblue' ))

    return itemlist


def list_all(item):
    logger.info()
    itemlist = []

    if item.group == '+18':
        if not config.get_setting('ses_pin'):
            if config.get_setting('adults_password'):
                from modules import actions
                if actions.adults_password(item) == False: return

            config.set_setting('ses_pin', True)

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    bloque = scrapertools.find_single_match(data, '>Añadido recientemente<(.*?)<div class="copy"')

    matches = scrapertools.find_multiple_matches(bloque, '<article(.*?)</article>')

    for match in matches:
        url = scrapertools.find_single_match(match, '<a href="(.*?)"')

        title = scrapertools.find_single_match(match, 'alt="(.*?)"')

        if not url or not title: continue

        if '/serie/' in url: continue

        title = title.replace('&#8217;s', "'s").replace('&#8211;', '')

        title = title.replace('Ver ', '').replace(' online', '')

        thumb = scrapertools.find_single_match(match, '<img src="(.*?)"')

        contentExtra = ''
        if item.group == '+18': contentExtra = 'adults'

        itemlist.append(item.clone( action = 'findvideos', url = url, title = title, thumbnail = thumb,
                                    contentType = 'movie', contentTitle = title,
                                    contentExtra = contentExtra, infoLabels={'year': '-'} ))

    tmdb.set_infoLabels(itemlist)

    if itemlist:
        if '<div class="pagination">' in data:
            next_page = scrapertools.find_single_match(data, '<div class="pagination">.*?<span class="current">.*?href="(.*?)".*?<div class="copy"')

            if next_page:
                if '/page/' in next_page:
                    itemlist.append(item.clone( title = 'Siguientes ...', url = next_page, action = 'list_all', text_color='coral' ))

    return itemlist


def findvideos(item):
    logger.info()
    itemlist = []

    if item.group == '+18':
        if not config.get_setting('ses_pin'):
            if config.get_setting('adults_password'):
                from modules import actions
                if actions.adults_password(item) == False: return

            config.set_setting('ses_pin', True)

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    ses = 0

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

    matches = scrapertools.find_multiple_matches(data, 'id="player-option-(.*?)</li>')
    if not matches: matches = scrapertools.find_multiple_matches(data, "id='player-option-(.*?)</li>")

    for match in matches:
        # ~ dtype, dpost, dnume
        dtype = scrapertools.find_single_match(match, ' data-type="(.*?)"')
        if not dtype: dtype = scrapertools.find_single_match(match, " data-type='(.*?)'")

        dpost = scrapertools.find_single_match(match, ' data-post="(.*?)"')
        if not dpost: dpost = scrapertools.find_single_match(match, " data-post='(.*?)'")

        dnume = scrapertools.find_single_match(match, ' data-nume="(.*?)"')
        if not dnume: dnume = scrapertools.find_single_match(match, " data-nume='(.*?)'")

        if dtype and dpost and dnume:
            headers = {'Referer': item.url}

            post = {'action': 'doo_player_ajax', 'post': dpost, 'type': dtype, 'nume': dnume}

            data1 = do_downloadpage(host + 'wp-admin/admin-ajax.php', post = post)

            embed = scrapertools.find_single_match(str(data1), '"embed_url":.*?"(.*?)"')

            url = embed.replace('\\/', '/')

            if '.youtube.' in url: continue

            ses += 1

            if '/firestream.' in url: continue

            elif '/powvideo.' in url: continue
            elif '/streamplay.' in url: continue
            elif 'streamsb' in url or 'playersb' in url: continue
            elif 'openload' in url or 'streamango' in url or 'vidlox' in url or 'jetload' in url or 'verystream' in url or 'streamcherry' in url or 'gounlimited' in url or 'streamix' in url or 'viewsb' in url or 'flix555' in url or '.stormo.' in url or '.spruto.' in url or '/biter.' in url or '/streamin.' in url or '/filebebo.' in url or '/streamcloud.' in url or '/videofiles.' in url or '/kingvid.' in url or '/allvid.' in url or '/goo.' in url: continue

            elif '.fembed.' in url: continue
            elif '/ups2up.' in url: continue
            elif '/goo.' in url: continue
            elif '/strmbolt.' in url: continue

            elif '/flashservice.' in url: continue
            elif '/xhamster.' in url: continue
            elif '/www.xvideos.' in url: continue

            servidor = servertools.get_server_from_url(url)

            if '/mx.png' in match: lang = 'Lat'
            elif '/es.png' in match: lang = 'Esp'
            elif '/vo.png' in match: lang = 'Vose'
            else: lang = '?'

            other = ''
            if servidor == 'various': other = servertools.corregir_other(url)
            elif servidor == 'zures': other = servertools.corregir_zures(url)

            force_input = ''
            if other == 'Lulustream': force_input = True

            itemlist.append(Item( channel = item.channel, action = 'play', title = '', server=servidor, url=url,
                                  language=lang, other=other, force_input=force_input ))

    if not itemlist:
        if not ses == 0:
            platformtools.dialog_notification(config.__addon_name, '[COLOR tan][B]Sin enlaces Soportados[/B][/COLOR]')
            return

    return itemlist


def list_search(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    bloque = scrapertools.find_single_match(data, '>Resultados encontrados(.*?)<div class="copy"')

    matches = scrapertools.find_multiple_matches(bloque, '<article(.*?)</article>')

    for match in matches:
        url = scrapertools.find_single_match(match, '<a href="(.*?)"')

        title = scrapertools.find_single_match(match, 'alt="(.*?)"')

        if not url or not title: continue

        if '/serie/' in url: continue

        title = title.replace('&#8217;s', "'s").replace('&#8211;', '')

        title = title.replace('Ver ', '').replace(' online', '')

        thumb = scrapertools.find_single_match(match, '<img src="(.*?)"')

        year = scrapertools.find_single_match(match, '<span class="year">(.*?)</span>')

        if not year: year = '-'
        else:
           title = title.replace('(' + year + ')', '').strip()

        itemlist.append(item.clone( action = 'findvideos', url = url, title = title, thumbnail = thumb,
                                    contentType = 'movie', contentTitle = title, infoLabels={'year': year} ))

    tmdb.set_infoLabels(itemlist)

    if itemlist:
        if '<div class="pagination">' in data:
            next_page = scrapertools.find_single_match(data, '<div class="pagination">.*?.<span class="current">*?' + "href='(.*?)'.*?" + '<div class="copy"')

            if next_page:
                if '/page/' in next_page:
                    itemlist.append(item.clone( title = 'Siguientes ...', url = next_page, action = 'list_search', text_color='coral' ))

    return itemlist


def search(item, texto):
    logger.info()
    try:
       item.url = host + '?s=' + texto.replace(" ", "+")
       return list_search(item)
    except:
        import sys
        for line in sys.exc_info():
            logger.error("%s" % line)
        return []

