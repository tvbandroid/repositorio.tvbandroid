# -*- coding: utf-8 -*-
# -*- Channel YTS -*-
# -*- Created for Alfa-addon -*-
# -*- By the Alfa Develop Group -*-

from core import urlparse as alfa_urlparse
import sys
PY3 = False
if sys.version_info[0] >= 3: PY3 = True; unicode = str; unichr = chr; long = int; _dict = dict

from lib import AlfaChannelHelper
if not PY3: _dict = dict; from AlfaChannelHelper import dict
from AlfaChannelHelper import DictionaryAllChannel
from AlfaChannelHelper import re, traceback, time, base64, xbmcgui
from AlfaChannelHelper import Item, servertools, scrapertools, jsontools, get_thumb, config, logger, filtertools, autoplay, renumbertools

import ast

IDIOMAS = AlfaChannelHelper.IDIOMAS_T
list_language = list(set(IDIOMAS.values()))
list_quality_movies = AlfaChannelHelper.LIST_QUALITY_MOVIES_T
list_quality_tvshow = AlfaChannelHelper.LIST_QUALITY_TVSHOW
list_quality = list_quality_movies + list_quality_tvshow
list_servers = AlfaChannelHelper.LIST_SERVERS_T
forced_proxy_opt = 'ProxySSL'

canonical = {
             'channel': 'yts', 
             'host': config.get_setting("current_host", 'yts', default=''), 
             'host_alt': ["https://down2seed.org/", "https://1moreseed.org/"], 
             'host_black_list': ['https://en.yts-official.com', "https://en.yts.lu/",
                                 "https://ytstv.me/", "https://ytstvmovies.co/", "https://yts.mx/"], 
             'pattern': '<ul\s*class="nav-links">\s*<li>\s*<a\s*href="([^"]+)"', 
             'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 1, 'forced_proxy_ifnot_assistant': forced_proxy_opt, 
             'CF': False, 'CF_test': False, 'alfa_s': True, 'renumbertools': False, 'host_alt_findb': [1, 2, 9]
            }
host = canonical['host'] or canonical['host_alt'][0]
host_torrent = host
channel = canonical['channel']
categoria = channel.capitalize()

timeout = 5
kwargs = {}
debug = config.get_setting('debug_report', default=False)
movie_path = "movies"
tv_path = 'series'
language = ['VOS']
url_replace = []

finds = {'find': {'find_all': [{'tag': ['div'], 'class': ['card group']}]}, 
         'sub_menu': {}, 
         'categories': {},
         'search': {},
         'get_language': {}, 
         'get_language_rgx': '', 
         'get_quality': {}, 
         'get_quality_rgx': [], 
         'next_page': {}, 
         'next_page_rgx': [['\&page\=\d+', '&page=%s'], ['\?page\=\d+', '?page=%s']], 
         'last_page': dict([('find', [{'tag': ['nav'], 'aria-label': ['Pagination']}]), 
                            ('find_all', [{'tag': ['a'], '@POS': [-2]}]), 
                            ('get_text', [{'tag': '', '@STRIP': True, '@TEXT': r'(\d+)'}])]), 
         'year': {}, 
         'season_episode': {}, 
         'seasons': dict([('find', [{'tag': ['div'], 'role': ["tablist"], 'style': True}]), 
                          ('find_all', [{'tag': ['button']}])]), 
         'season_num': {},
         'seasons_search_num_rgx': [], 
         'seasons_search_qty_rgx': [], 
         'episode_url': '', 
         'episodes': {'find_all': [{'tag': ['li'], 'x-show': True}]}, 
         'episode_num': [], 
         'episode_clean': [], 
         'plot': {}, 
         'findvideos': {'find_all': [{'tag': ['section'], 'class': ['panel']}]},
         'title_clean': [['(?i)TV|Online|(4k-hdr)|(fullbluray)|4k| - 4k|(3d)|miniserie|\s*imax|\s*Series?\s*\d{4}?|\s*Shows?\s*\d{4}?', ''],
                         ['(?i)[\[|\(]?\d{3,4}p[\]|\)]?|[\[|\(]?(?:4k|3d|uhd|hdr)[\]|\)]?', ''], 
                         ['(?i)[-|\(]?\s*HDRip\)?|microHD|\(?BR-LINE\)?|\(?HDTS-SCREENER\)?', ''], 
                         ['(?i)\(?BDRip\)?|\(?BR-Screener\)?|\(?DVDScreener\)?|\(?TS-Screener\)?|[\(|\[]\S*\.*$', ''],
                         ['(?i)Castellano-*|Ingl.s|Trailer|Audio|\(*SBS\)*|\[*\(*dvd\s*r\d*\w*\]*\)*|[\[|\(]*dv\S*[\)|\]]*', ''], 
                         ['(?i)Dual|Subt\w*|\(?Reparado\)?|\(?Proper\)?|\(?Latino\)?|saga(?:\s*del)?', ''], 
                         ['(?i)(?:\s*&#8211;)?\s*temp.*?\d+.*', ''], ['\d?\d?&#.*', ''], ['\d+[x|×]\d+.*', ''], 
                         ['[\(|\[]\s*[\)|\]]', ''], ['(?i)(?:libro|volumen)?\s+\d{1,2}$', ''], ['(?i)season\s*\d+\s*comp\w*\s*', ''], 
                         ['(?i)season\s*\d+\s*full\w*\s*epi\w*\s*', ''], ['(?i)\s*season\s*\d{1,2}\s*epi\w*\s*\d*', '']],
         'quality_clean': [['(?i)proper|unrated|directors|cut|repack|internal|real|extended|masted|docu|super|duper|amzn|uncensored|hulu', '']],
         'language_clean': [], 
         'url_replace': [], 
         'controls': {'url_base64': True, 'add_video_to_videolibrary': True, 'cnt_tot': 20, 
                      'get_lang': False, 'reverse': False, 'videolab_status': True, 'tmdb_extended_info': True, 
                      'host_torrent': host_torrent, 'duplicates': []},
         'timeout': timeout}

AlfaChannel = DictionaryAllChannel(host, movie_path=movie_path, tv_path=tv_path, canonical=canonical, finds=finds, 
                                   idiomas=IDIOMAS, language=language, list_language=list_language, list_servers=list_servers, 
                                   list_quality_movies=list_quality_movies, list_quality_tvshow=list_quality_tvshow, 
                                   channel=canonical['channel'], actualizar_titulos=True, url_replace=url_replace, debug=debug)


def mainlist(item):
    logger.info()

    itemlist = []
    plot = ''

    autoplay.init(item.channel, list_servers, list_quality)

    itemlist.append(Item(channel=item.channel, title="Películas", action="sub_menu", 
                         url=alfa_urlparse.build_url(host, movie_path), 
                         thumbnail=get_thumb("channels_movie.png"), c_type="peliculas", c_path=movie_path, contentPlot=plot))

    itemlist.append(Item(channel=item.channel, title="Series", action="sub_menu", 
                         url=alfa_urlparse.build_url(host, tv_path),
                         thumbnail=get_thumb("channels_tvshow_hd.png"), c_type="series", c_path=tv_path, contentPlot=plot))

    itemlist.append(Item(channel=item.channel, title="[B]Buscar...[/B]", action="search", 
                         url=host, thumbnail=get_thumb("search.png"), c_type="search", contentPlot=plot))

    itemlist.append(Item(channel=item.channel, url=host, title="[COLOR yellow]Configuración:[/COLOR]", 
                         folder=False, thumbnail=get_thumb("next.png")))
    itemlist.append(Item(channel=item.channel, action="configuracion", title="Configurar canal", 
                         thumbnail=get_thumb("setting_0.png")))

    itemlist = renumbertools.show_option(item.channel, itemlist, status=canonical.get('renumbertools', False))

    itemlist = filtertools.show_option(itemlist, item.channel, list_language, list_quality_tvshow, list_quality_movies)

    autoplay.show_option(item.channel, itemlist)

    return itemlist


def configuracion(item):
    from platformcode import platformtools

    ret = platformtools.show_channel_settings()

    return platformtools.itemlist_refresh()


def sub_menu(item):
    logger.info()

    itemlist = []

    if item.c_type == 'peliculas':
        
        itemlist.append(Item(channel=item.channel, title="Explorar Películas", 
                             action="list_all", url=alfa_urlparse.build_url(item.url, query=[('order_by', 'released'), ('page', '1')]),
                             thumbnail=get_thumb('channels_movie.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

        itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Tendencia[/COLOR]" % item.c_type.title(), 
                             action="list_all", url=alfa_urlparse.build_url(host, 'trending/movies', query='page=1'),
                             thumbnail=get_thumb('channels_frequents.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

        itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s Populares[/COLOR]" % item.c_type.title(), 
                             action="list_all", url=alfa_urlparse.build_url(item.url, query=[('order_by', 'downloads'), ('page', '1')]),
                             thumbnail=get_thumb('popular.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

        itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s en Proyección[/COLOR]" % item.c_type.title(), 
                         action="list_all", 
                         url=alfa_urlparse.build_url(item.url, query=[('show', 'theaters'), ('order_by', 'released'), ('page', '1')]),
                         thumbnail=get_thumb('now_playing.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    if item.c_type == 'series':

        itemlist.append(Item(channel=item.channel, title="Explorar Series", 
                             action="list_all", url=alfa_urlparse.build_url(item.url, query='page=1'),
                             thumbnail=get_thumb('channels_tvshow_hd.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))
                             
        itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Plataformas[/COLOR]" % item.c_type.title(), 
                             action="section", url=item.url, extra='Network', 
                             thumbnail=get_thumb('nofolder.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Rating[/COLOR]" % item.c_type.title(), 
                         action="list_all", url=alfa_urlparse.build_url(item.url, query=[('order_by', 'rating'), ('page', '1')]), 
                         thumbnail=get_thumb('top_rated.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Género[/COLOR]" % item.c_type.title(), 
                         action="section", url=item.url, extra='Genre', 
                         thumbnail=get_thumb('genres.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Calidades[/COLOR]" % item.c_type.title(), 
                         action="section", url=item.url, extra='Quality', 
                         thumbnail=get_thumb('channels_movie_4k.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Año[/COLOR]" % item.c_type.title(), 
                         action="section", url=alfa_urlparse.build_url(item.url, query=[('page', '1'), ('year', '')]),
                         extra='Año', thumbnail=get_thumb('years.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Idiomas[/COLOR]" % item.c_type.title(), 
                         action="section", url=item.url, extra='Language', 
                         thumbnail=get_thumb('channels_vos.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    itemlist.append(Item(channel=item.channel, title=" - [COLOR paleturquoise]%s por Paises[/COLOR]" % item.c_type.title(), 
                         action="section", url=item.url, extra='Country', 
                         thumbnail=get_thumb('channels_latino.png'), c_type=item.c_type, c_path=item.c_path, contentPlot=item.plot))

    return itemlist


def section(item):
    logger.info()

    findS = finds.copy()

    matches = {}

    if item.extra == 'Año':
        from platformcode.platformtools import dialog_numeric

        year = dialog_numeric(0, "Introduzca el Año de búsqueda", default="")
        item.url += year

        return list_all(item)

    else:
        soup = AlfaChannel.create_soup(item.url)

        data = soup.find_all('label', class_='grid gap-1')
        for elem_tot in data:

            if elem_tot.find('span', class_='mono').get_text(strip=True) == item.extra:
                elem_json = {}

                for elem in elem_tot.find_all('option'):
                    if 'any' in elem.get_text(strip=True).lower() or 'all' in elem.get_text(strip=True).lower(): continue
                    
                    matches[elem.get_text(strip=True)] = alfa_urlparse.build_url(item.url, query=[(item.extra.lower(), elem.get('value', '')),
                                                                                                  ('page', '1')])

    return AlfaChannel.section(item, finds=findS, section_list=matches,**kwargs)


def list_all(item):
    logger.info()
                
    return AlfaChannel.list_all(item, matches_post=list_all_matches, **kwargs)


def list_all_matches(item, matches_int, **AHkwargs):
    logger.info()

    matches = []
    findS = AHkwargs.get('finds', finds)

    for elem in matches_int:
        elem_json = {}
        #logger.error(elem)

        try: 
            elem_json['url'] = elem.a.get('href', '')
            elem_json['title'] = elem.find('h3').get_text(strip=True)
            elem_json['language'] =  '*%s' % elem.get("data-lang", "en")
            elem_json['thumbnail'] = elem.find('img').get('src', '')
            elem_json['quality'] = '*%s' % elem.find('span', class_='flex').get_text('|', strip=True)
            elem_json['info'] = elem.get("data-id", "")
            elem_json['year'] = elem.find('p', class_='mt-0.5').get_text('|', strip=True).split('|')[0]
            if not elem_json['year']: elem_json['year'] = "-"
            elem_json['mediatype'] = 'movie' if movie_path in elem_json['url'] else 'tvshow'
            if elem_json['mediatype'] == 'tvshow' and elem_json['quality']:
                elem_json['quality'] = elem_json['quality'].split('|')[0]

        except Exception:
            logger.error(elem)
            logger.error(traceback.format_exc())
            continue

        if not elem_json.get('url'): continue

        matches.append(elem_json.copy())

    return matches


def seasons(item):
    logger.info()

    findS = finds.copy()

    url_base = 'ajax/series/%s/season/' % item.info
    finds['season_url'] = url_base + '%d'

    return AlfaChannel.seasons(item, finds=finds, **kwargs)


def episodios(item):
    logger.info()

    itemlist = []

    templist = seasons(item)

    for tempitem in templist:
        itemlist += episodesxseason(tempitem)

    return itemlist


def episodesxseason(item, data=[]):
    logger.info()

    kwargs['matches_post_get_video_options'] = findvideos_matches

    return AlfaChannel.episodes(item, matches_post=episodesxseason_matches, generictools=True, finds=finds, **kwargs)


def episodesxseason_matches(item, matches_int, **AHkwargs):
    logger.info()

    findS = finds.copy()
    soup = AHkwargs.get('soup', {})

    matches = []
    elem_json_list = {}

    if soup.get('data-season') and int(soup.get('data-season')) != item.contentSeason:
        return matches

    for elem in matches_int:
        elem_json = {}
        #logger.error(elem)

        try:
            info = ast.literal_eval(elem.get('x-show', '').replace('vis', '').replace('true', 'True').replace('false', 'False'))
            if not info[2]: continue

            elem_json['title'] = info[1].title()
            elem_json['season'] = item.contentSeason
            elem_json['episode'] = info[0]

            elem_json['url'] = elem.find('div', class_="mb-3").a.get('href', '')
            elem_json['quality'] = item.quality
            elem_json['language'] = item.language
            elem_json['mediatype'] = 'episode'
            elem_json['server'] = 'torrent'

            elem_json['matches'] = []
            for elem_magnet in elem.find_all('section', class_="panel"):
                elem_json['matches'] = findvideos_magnets(elem_magnet, item, elem_json['matches'])

            elem_json_list[elem_json['episode']] = True

        except Exception:
            logger.error(elem)
            logger.error(traceback.format_exc())
            continue

        matches.append(elem_json.copy())

    try:
        last_episode_to_air = item.infoLabels.get('last_episode_to_air', 0)
        if not last_episode_to_air:
            last_series_episode_to_air = item.infoLabels.get('last_series_episode_to_air', '').split('x')
            if len(last_series_episode_to_air) == 2:
                if int(last_series_episode_to_air[0]) == item.contentSeason:
                    last_episode_to_air = int(last_series_episode_to_air[1])
        if not last_episode_to_air:
            last_episode_to_air = item.infoLabels.get('temporada_num_episodios', 0)

        if last_episode_to_air:
            for x in range(1, last_episode_to_air+1):
                if x not in elem_json_list:
                    elem_json = {}

                    elem_json['title'] = item.contentSerieName
                    elem_json['season'] = item.contentSeason
                    elem_json['episode'] = x
                    elem_json['url'] = 'magnet:VOID'
                    elem_json['quality'] = ''
                    elem_json['language'] = item.language
                    elem_json['mediatype'] = 'episode'
                    #elem_json['server'] = 'torrent'

                    matches.append(elem_json.copy())

    except Exception:
        logger.error(traceback.format_exc())

    return matches


def findvideos(item):
    logger.info()

    return AlfaChannel.get_video_options(item, item.url, matches_post=findvideos_matches, 
                                         verify_links=False, generictools=True, findvideos_proc=True, **kwargs)


def findvideos_matches(item, matches_int, langs, response, **AHkwargs):
    logger.info()

    findS = AHkwargs.get('finds', finds)

    matches = []

    for elem in matches_int:
        elem_json = {}
        #logger.error(elem)

        matches = findvideos_magnets(elem, item, matches or item.matches or [])

        if not elem_json.get('url', ''): 
            continue

    return matches, langs


def findvideos_magnets(soup, item, matches_magnets=[]):

    try:
        quality = '*%s' % soup.find('h3').get_text(strip=True)

        for elem_magnet in soup.find_all('li', class_="px-4 py-3"):
            elem_json_magnet = {}
            #logger.error(elem_magnet)

            try:
                elem_json_magnet['url'] = elem_magnet.find('a').get('href', '').replace('%20', '+')
                elem_json_magnet['quality'] = quality
                elem_json_magnet['size'] = elem_json_magnet['torrent_info'] = elem_magnet.find('span', class_='rsize').get_text(strip=True)
                elem_json_magnet['seeds'] = elem_magnet.find('b', class_='num text-fg').get_text(strip=True)
                if elem_json_magnet.get('seeds'): elem_json_magnet['torrent_info'] += ', Seeds: %s' % elem_json_magnet['seeds']
                elem_json_magnet['server'] = 'torrent'
                elem_json_magnet['mediatype'] = 'movie' if item.contentType == 'movie' else 'episode'
                elem_json_magnet['language'] = item.language

                matches_magnets.append(elem_json_magnet.copy())

            except Exception:
                logger.error(elem_magnet)
                logger.error(traceback.format_exc())

    except Exception:
        logger.error(traceback.format_exc())

    return matches_magnets[:]


def actualizar_titulos(item):
    logger.info()
    #Llamamos al método que actualiza el título con tmdb.find_and_set_infoLabels

    return AlfaChannel.do_actualizar_titulos(item)


def search(item, texto, **AHkwargs):
    logger.info()
    kwargs.update(AHkwargs)
    
    texto = texto.replace(" ", "%20")

    try:
        if texto:
            #item.url += '/search?q=%s' + texto
            item.url = alfa_urlparse.build_url(item.url, 'search', query='q=%s') % texto
            item.c_type = 'search'
            item.texto = texto
            itemlist = list_all(item)

            return itemlist
        else:
            return []

    except Exception:
        import sys
        for line in sys.exc_info():
            logger.error("%s" % line)
        return []