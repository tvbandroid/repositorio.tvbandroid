# -*- coding: utf-8 -*-

import re

from platformcode import config, logger, platformtools
from core.item import Item
from core import httptools, scrapertools, tmdb, servertools

from lib import serverpls


host = 'https://repelishd.hair/'


per_page = '20'


rut_movies = host + 'api/titoli?quale=discover&t=movie&sort=reciente&per=' + per_page + '&page=1'
rut_series = host + 'api/titoli?quale=discover&t=tv&sort=reciente&per=' + per_page + '&page=1'

nov_movies = host + 'explorar?t=movie&nov=nuovo&sort=reciente&per=' + per_page + '&page=1'
nov_series = host + 'explorar?t=tv&nov=nuovo&sort=reciente&per=' + per_page + '&page=1'

top_movies = host + 'explorar?t=movie&v=7&sort=reciente&per=' + per_page + '&page=1'
top_series = host + 'explorar?t=tv&v=7&sort=reciente&per=' + per_page + '&page=1'


# ~ por si viene de enlaces guardados
ant_hosts = ['https://repelishd.cam/', 'https://repelishd.city/', 'https://repelishd.run/',
            'https://repelishd.ceo/', 'https://repelishd.fit/', 'https://repelishd.bid/',
            'https://repelishd.courses/', 'https://repelishd.pics/', 'https://repelishd.blog/',
            'https://repelishd.surf/']


domain = config.get_setting('dominio', 'repelishd', default='')

if domain:
    if domain == host: config.set_setting('dominio', '', 'repelishd')
    elif domain in str(ant_hosts): config.set_setting('dominio', '', 'repelishd')
    else: host = domain


def item_configurar_proxies(item):
    color_list_proxies = config.get_setting('channels_list_proxies_color', default='red')

    color_avis = config.get_setting('notification_avis_color', default='yellow')
    color_exec = config.get_setting('notification_exec_color', default='cyan')

    context = []

    tit = '[COLOR %s]Información proxies[/COLOR]' % color_avis
    context.append({'title': tit, 'channel': 'helper', 'action': 'show_help_proxies'})

    if config.get_setting('channel_repelishd_proxies', default=''):
        tit = '[COLOR %s][B]Quitar los proxies del canal[/B][/COLOR]' % color_list_proxies
        context.append({'title': tit, 'channel': item.channel, 'action': 'quitar_proxies'})

    tit = '[COLOR %s]Ajustes categoría proxies[/COLOR]' % color_exec
    context.append({'title': tit, 'channel': 'actions', 'action': 'open_settings'})

    plot = 'Es posible que para poder utilizar este canal necesites configurar algún proxy, ya que no es accesible desde algunos países/operadoras.'
    plot += '[CR]Si desde un navegador web no te funciona el sitio ' + host + ' necesitarás un proxy.'
    return item.clone( title = '[B]Configurar proxies a usar ...[/B]', action = 'configurar_proxies', folder=False, context=context, plot=plot, text_color='red' )

def quitar_proxies(item):
    from modules import submnuctext
    submnuctext._quitar_proxies(item)
    return True

def configurar_proxies(item):
    from core import proxytools
    return proxytools.configurar_proxies_canal(item.channel, host)


def do_downloadpage(url, post=None, headers=None):
    for ant in ant_hosts:
        url = url.replace(ant, host)

    if not headers: headers = {'Referer': host}

    hay_proxies = False
    if config.get_setting('channel_repelishd_proxies', default=''): hay_proxies = True

    timeout = None
    if host in url:
        if hay_proxies: timeout = config.get_setting('channels_repeat', default=30)

    if not url.startswith(host):
        data = httptools.downloadpage(url, post=post, headers=headers, timeout=timeout).data
    else:
        if hay_proxies:
            data = httptools.downloadpage_proxy('repelishd', url, post=post, headers=headers, timeout=timeout).data
        else:
            data = httptools.downloadpage(url, post=post, headers=headers, timeout=timeout).data

    if not data:
        if not '/?story=' in url:
            if config.get_setting('channels_re_charges', default=True): platformtools.dialog_notification('RepelisHd', '[COLOR cyan]Re-Intentando acceso[/COLOR]')

            timeout = config.get_setting('channels_repeat', default=30)

            if hay_proxies:
                data = httptools.downloadpage_proxy('repelishd', url, post=post, headers=headers, timeout=timeout).data
            else:
                data = httptools.downloadpage(url, post=post, headers=headers, timeout=timeout).data

    return data


def acciones(item):
    logger.info()
    itemlist = []

    domain_memo = config.get_setting('dominio', 'repelishd', default='')

    if domain_memo: url = domain_memo
    else: url = host

    itemlist.append(item.clone( channel='actions', action='show_latest_domains', title='[COLOR moccasin][B]Últimos Cambios de Dominios[/B][/COLOR]', thumbnail=config.get_thumb('pencil') ))

    itemlist.append(item.clone( channel='helper', action='show_help_domains', title='[B]Información Dominios[/B]', thumbnail=config.get_thumb('help'), text_color='green' ))

    itemlist.append(item.clone( channel='domains', action='test_domain_repelishd', title='Test Web del canal [COLOR yellow][B] ' + url + '[/B][/COLOR]',
                                from_channel='repelishd', folder=False, text_color='chartreuse' ))

    if domain_memo: title = '[B]Modificar/Eliminar el dominio memorizado[/B]'
    else: title = '[B]Informar Nuevo Dominio manualmente[/B]'

    itemlist.append(item.clone( channel='domains', action='manto_domain_repelishd', title=title, desde_el_canal = True, folder=False, text_color='darkorange' ))

    itemlist.append(item_configurar_proxies(item))

    itemlist.append(item.clone( channel='actions', action='show_old_domains', title='[COLOR coral][B]Historial Dominios[/B][/COLOR]', channel_id = 'repelishd' ))

    platformtools.itemlist_refresh()

    return itemlist


def mainlist(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( action='acciones', title= '[B]Acciones[/B] [COLOR plum](si no hay resultados)[/COLOR]', text_color='goldenrod' ))

    itemlist.append(item.clone( title = 'Buscar ...', action = 'search', search_type = 'all', text_color = 'yellow' ))

    itemlist.append(item.clone( title = 'Películas', action = 'mainlist_pelis', text_color = 'deepskyblue' ))
    itemlist.append(item.clone( title = 'Series', action = 'mainlist_series', text_color = 'hotpink' ))

    return itemlist


def mainlist_pelis(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( action='acciones', title= '[B]Acciones[/B] [COLOR plum](si no hay resultados)[/COLOR]', text_color='goldenrod' ))

    itemlist.append(item.clone( title = 'Buscar película ...', action = 'search', search_type = 'movie', text_color = 'deepskyblue' ))

    itemlist.append(item.clone( title = 'Catálogo', action = 'list_all', url = rut_movies, search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Novedades', action = 'list_all', url = nov_movies, search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Más valoradas', action = 'list_all', url = top_movies, search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Por idioma', action = 'idiomas', search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Por género', action = 'generos', search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Por país', action = 'paises', search_type = 'movie' ))

    itemlist.append(item.clone( title = 'Por año', action = 'anios', search_type = 'movie' ))

    return itemlist


def mainlist_series(item):
    logger.info()
    itemlist = []

    itemlist.append(item.clone( action='acciones', title= '[B]Acciones[/B] [COLOR plum](si no hay resultados)[/COLOR]', text_color='goldenrod' ))

    itemlist.append(item.clone( title = 'Buscar serie ...', action = 'search', search_type = 'tvshow', text_color = 'hotpink' ))

    itemlist.append(item.clone( title = 'Catálogo', action = 'list_all', url = rut_series, search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Novedades', action = 'list_all', url = nov_series, search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Más vistas', action = 'list_all', url = top_series, search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Por idioma', action = 'idiomas', search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Por género', action = 'generos', search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Por país', action = 'paises', search_type = 'tvshow' ))

    itemlist.append(item.clone( title = 'Por año', action = 'anios', search_type = 'tvshow' ))

    return itemlist


def idiomas(item):
    logger.info()
    itemlist = []

    if item.search_type == 'movie':
        text_color = 'deepskyblue'
        url_idio = host + 'explorar?t=movie'
    else:
        text_color = 'hotpink'
        url_idio = host + 'explorar?t=tv'

    url_cas = url_idio + '&ver=castellano&sort=reciente&per=' + per_page + '&page=1'

    itemlist.append(item.clone( title = 'Castellano', action = 'list_all', url = url_cas, text_color = text_color ))

    url_lat = url_idio + '&ver=latino&sort=reciente&per=' + per_page + '&page=1'

    itemlist.append(item.clone( title = 'Latino', action = 'list_all', url = url_lat, text_color = text_color ))

    url_sub = url_idio + '&ver=sub&sort=reciente&per=' + per_page + '&page=1'

    itemlist.append(item.clone( title = 'Subtitulado', action = 'list_all', url = url_sub, text_color =  text_color))

    return itemlist


def generos(item):
    logger.info()
    itemlist = []

    if item.search_type == 'movie':
        text_color = 'deepskyblue'
        url_gen = host + 'explorar?t=movie'
    else:
        text_color = 'hotpink'
        url_gen = host + 'explorar?t=tv'

    data = do_downloadpage(host + 'explorar')
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    data = data.replace('=\\', '=').replace('\\"', '"')

    bloque = scrapertools.find_single_match(data, '>Género<(.*?)</select>')

    matches = scrapertools.find_multiple_matches(bloque, '<option value="(.*?)".*?>(.*?)</option>')

    for val, title in matches:
        if 'Todos ' in title: continue

        url = url_gen + '&g=' + val + '&sort=reciente&per=' + per_page + '&page=1'

        itemlist.append(item.clone( action = 'list_all', title = title, url = url, text_color = text_color ))

    return itemlist


def paises(item):
    logger.info()
    itemlist = []

    if item.search_type == 'movie':
        text_color = 'deepskyblue'
        url_pais = host + 'explorar?t=movie'
    else:
        text_color = 'hotpink'
        url_pais = host + 'explorar?t=tv'

    data = do_downloadpage(host + 'explorar')
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    data = data.replace('=\\', '=').replace('\\"', '"')

    bloque = scrapertools.find_single_match(data, '>País<(.*?)</select>')

    matches = scrapertools.find_multiple_matches(bloque, '<option value="(.*?)".*?>(.*?)</option>')

    for val, title in matches:
        if 'Todos ' in title: continue

        url = url_pais + '&l=' + val + '&sort=reciente&per=' + per_page + '&page=1'

        itemlist.append(item.clone( action = 'list_all', title = title, url = url, text_color = text_color ))

    return sorted(itemlist,key=lambda x: x.title)


def anios(item):
    logger.info()
    itemlist = []

    if item.search_type == 'movie':
        text_color = 'deepskyblue'
        url_anio = host + 'explorar?t=movie'
    else:
        text_color = 'hotpink'
        url_anio = host + 'explorar?t=tv'

    from datetime import datetime
    current_year = int(datetime.today().year)

    for x in range(current_year, 1939, -1):
        url = url_anio + '&von=' + str(x) + '&bis=' + str(x) + '&sort=reciente&per=' + per_page + '&page=1'

        itemlist.append(item.clone( title=str(x), url=url, action='list_all', text_color = text_color ))

    return itemlist


def list_all(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    data = data.replace('=\\', '=').replace('\\"', '"')

    matches = re.compile('"k":(.*?)"badge":').findall(str(data))

    for article in matches:
        url = scrapertools.find_single_match(article, '"href":"(.*?)"')

        title = scrapertools.find_single_match(article, '"title":"(.*?)"')

        if not url or not title: continue

        title = title.replace("&#8217;", "'").replace("&amp;", '&').replace("&#039;s", "'s").replace("&#x27;", "'")

        thumb = scrapertools.find_single_match(article, '"poster":"(.*?)"')

        langs = []
        if '"castellano"' in str(article): langs.append('Esp')
        if '"latino"' in str(article): langs.append('Lat')
        if '"subtitulado"' in str(article): langs.append('Vose')

        year = scrapertools.find_single_match(article, '"anno":(.*?),')
        if not year: year = '-'

        url = host[:-1] + url

        tipo = 'movie' if '-pelicula/' in url else 'tvshow'

        if tipo == 'movie':
            if item.search_type != 'all':
                if item.search_type == 'tvshow': continue

            itemlist.append(item.clone( action='findvideos', url=url, title=title, thumbnail=thumb, languages=', '.join(langs),
                                        contentType='movie', contentTitle=title, infoLabels={'year': year} ))

        if tipo == 'tvshow':
            if item.search_type != 'all':
                if item.search_type == 'movie': continue

            itemlist.append(item.clone( action='temporadas', url=url, title=title, thumbnail=thumb, languages=', '.join(langs),
                                        contentType = 'tvshow', contentSerieName = title, infoLabels={'year': year} ))

    tmdb.set_infoLabels(itemlist)

    if itemlist:
        ant_pag = scrapertools.find_single_match(item.url, '&page=(.*?)$')

        if ant_pag:
            ant_url = scrapertools.find_single_match(item.url, '(.*?)&page=')

            next_page = int(ant_pag)
            next_page = next_page + 1

            next_url = ant_url + '&page=' + str(next_page)

            itemlist.append(item.clone( title='Siguientes ...', url=next_url, action='list_all', text_color='coral' ))

    return itemlist


def temporadas(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(item.url)

    seasons = scrapertools.find_single_match(str(data), '"numberOfSeasons":(.*?),"').strip()

    if not seasons: return itemlist

    i = 1

    temporadas = int(seasons)

    only_one = False
    if temporadas == 1: only_one = True

    base_url = item.url

    while i <= temporadas:
        title = 'Temporada ' + str(i)

        url = base_url + '/temporada-' + str(i)

        if only_one:
            if config.get_setting('channels_seasons', default=True):
                platformtools.dialog_notification(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), 'solo [COLOR tan]' + title + '[/COLOR]')

                item.page = 0
                item.contentType = 'season'
                item.contentSeason = str(i)
                itemlist = episodios(item)
                return itemlist

        itemlist.append(item.clone( action = 'episodios', title = title, page = 0, url = url,
                                    contentType = 'season', contentSeason = str(i), text_color = 'tan' ))

        i += 1

    tmdb.set_infoLabels(itemlist)

    return itemlist


def episodios(item):
    logger.info()
    itemlist = []

    if not item.page: item.page = 0
    if not item.perpage: item.perpage = 50

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    bloque = scrapertools.find_single_match(str(data), '<ol class="ce-lista">(.*?)</ol>')

    matches = re.compile('<li>(.*?)</li>', re.DOTALL).findall(str(bloque))

    if item.page == 0 and item.perpage == 50:
        sum_parts = len(matches)

        try:
            tvdb_id = scrapertools.find_single_match(str(item), "'tvdb_id': '(.*?)'")
            if not tvdb_id: tvdb_id = scrapertools.find_single_match(str(item), "'tmdb_id': '(.*?)'")
        except: tvdb_id = ''

        if config.get_setting('channels_charges', default=True):
            item.perpage = sum_parts
            if sum_parts >= 100:
                platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando Temp. ' + str(item.contentSeason) + ' sobre ' + str(sum_parts) + ' elementos[/COLOR]')
        elif tvdb_id:
            if sum_parts > 50:
                platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando Todos los elementos[/COLOR]')
                item.perpage = sum_parts
        else:
            item.perpage = sum_parts

            if sum_parts >= 1000:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]500[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando 500 elementos[/COLOR]')
                    item.perpage = 500

            elif sum_parts >= 500:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]250[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando 250 elementos[/COLOR]')
                    item.perpage = 250

            elif sum_parts >= 250:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]125[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando 125 elementos[/COLOR]')
                    item.perpage = 125

            elif sum_parts >= 125:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos en bloques de [COLOR cyan][B]75[/B][/COLOR] elementos ?'):
                    platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando 75 elementos[/COLOR]')
                    item.perpage = 75

            elif sum_parts > 50:
                if platformtools.dialog_yesno(item.contentSerieName.replace('&#038;', '&').replace('&#8217;', "'"), '¿ Hay [COLOR yellow][B]' + str(sum_parts) + '[/B][/COLOR] elementos disponibles, desea cargarlos [COLOR cyan][B]Todos[/B][/COLOR] de una sola vez ?'):
                    platformtools.dialog_notification('RePelisHd', '[COLOR cyan]Cargando ' + str(sum_parts) + ' elementos[/COLOR]')
                    item.perpage = sum_parts
                else: item.perpage = 50

    for match in matches[item.page * item.perpage:]:
        url = scrapertools.find_single_match(match, '<a href="(.*?)"')

        url = host[:-1] + url

        thumb = scrapertools.find_single_match(match, '<img src="(.*?)"')

        epis = scrapertools.find_single_match(match, '<b>.*?x(.*?)<!-- -->')

        title = scrapertools.find_single_match(match, '<b>.*?<!-- --> · (.*?)</b>').strip()

        titulo = str(item.contentSeason) + 'x' + str(epis) + ' ' + title

        titulo = titulo.replace('Episode', '[COLOR goldenrod]Epis.[/COLOR]').replace('episode', '[COLOR goldenrod]Epis.[/COLOR]')
        titulo = titulo.replace('Episodio', '[COLOR goldenrod]Epis.[/COLOR]').replace('episodio', '[COLOR goldenrod]Epis.[/COLOR]')
        titulo = titulo.replace('Capítulo', '[COLOR goldenrod]Epis.[/COLOR]').replace('capítulo', '[COLOR goldenrod]Epis.[/COLOR]').replace('Capitulo', '[COLOR goldenrod]Epis.[/COLOR]').replace('capitulo', '[COLOR goldenrod]Epis.[/COLOR]')

        itemlist.append(item.clone( action='findvideos', url = url, title = titulo, thumbnail=thumb,
                                    contentType = 'episode', contentSeason = item.contentSeason, contentEpisodeNumber=epis ))

        if len(itemlist) >= item.perpage:
            break

    tmdb.set_infoLabels(itemlist)

    if itemlist:
        if len(matches) > (item.page + 1) * item.perpage:
            itemlist.append(item.clone( title="Siguientes ...", action="episodios", page = item.page + 1, perpage = item.perpage, text_color='coral' ))

    return itemlist


def findvideos(item):
    logger.info()
    itemlist = []

    IDIOMAS = {'castellano': 'Esp', 'español': 'Esp', 'latino': 'Lat', 'subtitulado': 'Vose', 'sub español': 'Vose'}

    lng = item.languages
    lang = item.languages

    if not lang: lang = '?'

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

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    data = data.replace('=\\', '=').replace('\\"', '"')

    _id = scrapertools.find_single_match(data, '"imdb":"(.*?)"')

    if not _id: return itemlist

    if item.contentType == 'movie': _url = 'https://playlatinsrc.co/movie/' + _id
    else: _url = 'https://playlatinsrc.co/serial/' + _id

    data = do_downloadpage(_url)

    _token = scrapertools.find_single_match(data, 'token: "(.*?)"')

    if not _token: return itemlist

    headers = {'Referer': _url}

    if item.contentType == 'movie': _type = 'movie'
    else:  _type = 'tv'

    post = {'type': _type, 'id': _id, 'token': _token}

    datae = do_downloadpage('https://playlatinsrc.co/api/embed-links', post = post, headers = headers)

    if item.contentType == 'episode':
        if str(item.contentSeason).startswith("0"): nro_temp = str(item.contentSeason).replace('0', '')
        else: nro_temp = str(item.contentSeason)

        if str(item.contentEpisodeNumber).startswith("0"): nro_epis = str(item.contentEpisodeNumber).replace('0', '')
        else: nro_epis = str(item.contentEpisodeNumber)

        if '"version": "latino"' in datae: lng = 'Lat'
        elif '"version": "castellano"' in datae: lng = 'Esp'
        elif '"version": "subtitulado"' in datae: lng = 'Vose'
        else: lng = '?'

        datae = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', datae)

        bloque = scrapertools.find_single_match(datae, '"season_number": ' + str(nro_temp) + ',.*?"episode_number": ' + str(nro_epis) + '.*?"sources":(.*?)]')

        datae = bloque

    sources = scrapertools.find_multiple_matches(datae, '"id":(.*?)"embed",')
    if not sources: sources = scrapertools.find_multiple_matches(datae, '"id":(.*?)"rank":')

    for source in sources:
        ses += 1

        if 'castellano' in source or 'español' in source: lang = 'Esp'
        elif 'latino' in source: lang = 'Lat'
        elif 'subtitulado' in source: lang = 'Vose'
        else:
            if lng: lang = lng
            else: lang = '?'

        url = scrapertools.find_multiple_matches(source, '"url": "(.*?)"')

        servidor = servertools.get_server_from_url(url)

        url = servertools.normalize_url(servidor, url)

        other = ''
        if servidor == 'various': other = servertools.corregir_other(url)
        elif servidor == 'zures': other = servertools.corregir_zures(url)

        itemlist.append(Item( channel = item.channel, action = 'play', url = url, server = servidor, title = '',
                              language=lang, other=other ))

    # ~ Downloads no se tratan pq tienen CAPTCHA

    if not itemlist:
        if not ses == 0:
            platformtools.dialog_notification(config.__addon_name, '[COLOR tan][B]Sin enlaces Soportados[/B][/COLOR]')
            return

    return itemlist


def play(item):
    logger.info()
    itemlist = []

    url = item.url

    if '/vimeus.' in url:
        url = url.replace('&amp;', '&').strip()

        new_url = url

        data = do_downloadpage(new_url)

        url = scrapertools.find_single_match(data, '"url":"(.*?)"')

    if url:
        servidor = servertools.get_server_from_url(url)

        if servidor == 'directo':
            new_server = servertools.corregir_other(url).lower()
            if new_server.startswith("http"):
                if not config.get_setting('developer_mode', default=False): return itemlist
            servidor = new_server

        itemlist.append(item.clone(url = url, server = servidor))

    return itemlist


def list_search(item):
    logger.info()
    itemlist = []

    data = do_downloadpage(item.url)
    data = re.sub(r'\n|\r|\t|\s{2}|&nbsp;', '', data)

    matches = re.compile('<a class="cv"(.*?)</a>').findall(str(data))

    for article in matches:
        url = scrapertools.find_single_match(article, 'href="(.*?)"')

        title = scrapertools.find_single_match(article, 'title="(.*?)"')

        if not url or not title: continue

        title = title.replace("&#8217;", "'").replace("&amp;", '&').replace("&#039;s", "'s").replace("&#x27;", "'")

        thumb = scrapertools.find_single_match(article, '<img src="(.*?)"')

        url = host[:-1] + url

        tipo = 'movie' if '-pelicula/' in url else 'tvshow'
        sufijo = '' if item.search_type != 'all' else tipo

        if tipo == 'movie':
            if item.search_type != 'all':
                if item.search_type == 'tvshow': continue

            itemlist.append(item.clone( action='findvideos', url=url, title=title, thumbnail=thumb, fmt_sufijo=sufijo,
                                        contentType='movie', contentTitle=title, infoLabels={'year': '-'} ))

        if tipo == 'tvshow':
            if item.search_type != 'all':
                if item.search_type == 'movie': continue

            itemlist.append(item.clone( action='temporadas', url=url, title=title, thumbnail=thumb, fmt_sufijo=sufijo,
                                        contentType = 'tvshow', contentSerieName = title, infoLabels={'year': '-'} ))

    tmdb.set_infoLabels(itemlist)

    return itemlist


def search(item, texto):
    logger.info()
    try:
        item.url = host + 'buscar?q=' + texto.replace(" ", "+")
        return list_search(item)
    except:
        import sys
        for line in sys.exc_info():
            logger.error("%s" % line)
        return []
