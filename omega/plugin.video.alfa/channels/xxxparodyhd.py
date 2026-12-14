# -*- coding: utf-8 -*-
#------------------------------------------------------------
from core import urlparse as alfa_urlparse
import re

from platformcode import config, logger, unify
from core import httptools, scrapertools
from core import servertools
from core import urlparse
from core.item import Item
from modules import autoplay
from bs4 import BeautifulSoup
from core import jsontools as json

UNIFY_PRESET = config.get_setting("preset_style", default="Inicial")
color = unify.colors_file[UNIFY_PRESET]

list_quality = []
list_servers = ['mangovideo']

#  https://pandamovies.pw  'https://watchpornfree.info'   'https://xxxparodyhd.net'  
#  https://www.netflixporno.net  https://xxxscenes.net  playpornx
canonical = {
             'channel': 'xxxparodyhd', 
             'host': config.get_setting("current_host", 'xxxparodyhd', default=''), 
             'host_alt': ["https://xxxparodyhd.net/"], 
             'host_black_list': [], 
             'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 1, 'cf_assistant': False, 
             'CF': False, 'CF_test': False, 'alfa_s': True
            }
host = canonical['host'] or canonical['host_alt'][0]


def mainlist(item):
    logger.info()
    itemlist = []
    
    autoplay.init(item.channel, list_servers, list_quality)
    
    itemlist.append(Item(channel=item.channel, title="Ultimas", action="lista", url=alfa_urlparse.build_url(host, 'page/1', query='filter=latest')))
    itemlist.append(Item(channel=item.channel, title="Mas Vistas", action="lista", url=alfa_urlparse.build_url(host, 'page/1', query='filter=most-viewed')))
    itemlist.append(Item(channel=item.channel, title="Mejor Valorada", action="lista", url=alfa_urlparse.build_url(host, 'page/1', query='filter=popular')))
    itemlist.append(Item(channel=item.channel, title="Mas Larga", action="lista", url=alfa_urlparse.build_url(host, 'page/1', query='filter=longest')))
    
    itemlist.append(Item(channel=item.channel, title="Year", action="catalogo", url=alfa_urlparse.build_url(host, 'parody-years')))
    itemlist.append(Item(channel=item.channel, title="Canal", action="catalogo", url=alfa_urlparse.build_url(host, 'parody-studios', query='sort=pop')))
    itemlist.append(Item(channel=item.channel, title="Pornstar", action="catalogo", url=alfa_urlparse.build_url(host, 'parody-pornstars', query='sort=pop')))
    itemlist.append(Item(channel=item.channel, title="Categorias", action="categorias", url=alfa_urlparse.build_url(host, 'parody-genres')))
    itemlist.append(Item(channel=item.channel, title="Buscar", action="search", url=host))
    
    autoplay.show_option(item.channel, itemlist)
    
    return itemlist


def search(item, texto):
    logger.info()
    _url_query_texto = texto
    texto = texto.replace(" ", "+")
    item.url = alfa_urlparse.build_url(item.url, query=[('s', u'{}'.format(_url_query_texto)), ('filter', 'latest')])
    try:
        return lista(item)
    except Exception:
        import sys
        for line in sys.exc_info():
            logger.error("%s" % line)
        return []


def categorias(item):
    logger.info()
    itemlist = []
    
    soup = create_soup(item.url)
    matches = soup.find('div', class_='chips').find_all('a')
    
    for elem in matches:
        url = elem['href']
        
        title = elem.text.strip()
        if elem.small:
            cantidad = elem.small.text.strip()
            title = title.replace(cantidad, '')
            title = "%s (%s)" %(title, cantidad)
        
        plot = ""
        thumbnail = ""
        if elem.img:
            thumbnail = elem.img.get('src', '')
        if not url.startswith("https"):
            url = "https:%s" % url
        if "#" not in url:
            itemlist.append(Item(channel=item.channel, action="lista", title=title, url=url,
                                 thumbnail=thumbnail, plot=plot))
    next_page = soup.find('a', class_='next')
    if next_page:
        next_page = next_page['href']
        next_page = urlparse.urljoin(item.url, next_page)
        itemlist.append(Item(channel=item.channel, action="categorias", title="[COLOR blue]Página Siguiente >>[/COLOR]", url=next_page) )
    
    return itemlist


def catalogo(item):
    logger.info()
    itemlist = []
    
    soup = create_soup(item.url)
    matches = soup.find('div', class_='tgrid').find_all('a')
    
    for elem in matches:
        url = elem['href']
        
        title = elem.b.text.strip()
        if elem.small:
            cantidad = elem.small.text.strip()
            title = "%s (%s)" %(title, cantidad)
        
        plot = ""
        thumbnail = ""
        if elem.img:
            thumbnail = elem.img.get('src', '')
        if not url.startswith("https"):
            url = "https:%s" % url
        if "#" not in url:
            itemlist.append(Item(channel=item.channel, action="lista", title=title, url=url,
                                 thumbnail=thumbnail, plot=plot))
    next_page = soup.find('a', class_='next')
    if next_page:
        next_page = next_page['href']
        next_page = urlparse.urljoin(item.url, next_page)
        itemlist.append(Item(channel=item.channel, action="catalogo", title="[COLOR blue]Página Siguiente >>[/COLOR]", url=next_page) )
    
    return itemlist


def create_soup(url, referer=None, unescape=False):
    logger.info()
    if referer:
        data = httptools.downloadpage(url, headers={'Referer': referer}, canonical=canonical).data
    else:
        data = httptools.downloadpage(url, canonical=canonical).data
    if unescape:
        data = scrapertools.unescape(data)
    soup = BeautifulSoup(data, "html5lib", from_encoding="utf-8")
    return soup


def lista(item):
    logger.info()
    itemlist = []
    soup = create_soup(item.url)
    matches = soup.find_all('article', class_='card')
    for elem in matches:
        year = ""
        url = elem.a['href']
        title = elem.h2.text.strip()
        thumbnail = elem.img['src']
        if "svg" in thumbnail:
            thumbnail = elem.img['data-lazy-src']
        if "xxxscenes" not in item.url:
            year = elem.find('span', class_='card__q')
            if year:
                year = year.text.strip()
        itemlist.append(Item(channel=item.channel, action="findvideos", title=title, url=url, thumbnail=thumbnail,
                             fanart=thumbnail, contentTitle=title, infoLabels={"year": year} ))
    next_page = soup.find('a', rel='next')
    if next_page:
        next_page = next_page['href']
        next_page = urlparse.urljoin(item.url, next_page)
        itemlist.append(Item(channel=item.channel, action="lista", title="[COLOR blue]Página Siguiente >>[/COLOR]", url=next_page) )
    return itemlist


def findvideos(item):
    logger.info()
    itemlist = []
    video_urls = []
    soup = create_soup(item.url)
    pornstars = soup.find_all('a', href=re.compile("/pornstar/"))
    for x , value in enumerate(pornstars):
        pornstars[x] = value.text.strip()
    pornstar = ' & '.join(pornstars)
    if "N/A" not in pornstar:
        pornstar = "[COLOR %s]%s[/COLOR]" % (color.get('rating_3',''), pornstar)
    else:
        pornstar = ""
    plot = pornstar
    # lista = item.contentTitle.split()
    # lista.insert (0, pornstar)
    # item.contentTitle = ' '.join(lista)
    
    data = soup.section['data-servers']
    JSONData = json.load(data)
    
    for elem in JSONData:
        url = elem['u']
        itemlist.append(Item(channel=item.channel, title='%s', url=url, action='play', plot=plot, language='VO',contentTitle = item.contentTitle))
    itemlist = servertools.get_servers_itemlist(itemlist, lambda x: x.title % x.server)
    
    # Requerido para AutoPlay
    autoplay.start(itemlist, item)
    
    return itemlist

