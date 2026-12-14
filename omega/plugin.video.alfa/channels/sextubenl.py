# -*- coding: utf-8 -*-
#------------------------------------------------------------
import re
from core import urlparse as alfa_urlparse
from platformcode import config, logger
from core import scrapertools
from core.item import Item
from core import servertools
from core import httptools
from core import urlparse
from bs4 import BeautifulSoup

##https://www.sextube.nl  https://www.12milf.com  https://www.poldertube.nl  https://www.porntube.nl  
canonical = {
             'channel': 'sextubenl', 
             'host': config.get_setting("current_host", 'sextubenl', default=''), 
             'host_alt': ["https://www.sextube.nl/"], 
             'host_black_list': [], 
             'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 1, 'cf_assistant': False, 
             'CF': False, 'CF_test': False, 'alfa_s': True
            }
host = canonical['host'] or canonical['host_alt'][0]


def mainlist(item):
    logger.info()
    itemlist = []
    itemlist.append(Item(channel=item.channel, title="Nuevos" , action="lista", url=alfa_urlparse.build_url(host, query='filter=latest')))
    itemlist.append(Item(channel=item.channel, title="Mas vistos" , action="lista", url=alfa_urlparse.build_url(host, query='filter=most-viewed')))
    itemlist.append(Item(channel=item.channel, title="Mejor valorado" , action="lista", url=alfa_urlparse.build_url(host, query='filter=popular')))
    itemlist.append(Item(channel=item.channel, title="Mas metraje" , action="lista", url=alfa_urlparse.build_url(host, query='filter=longest')))
    itemlist.append(Item(channel=item.channel, title="Categorias" , action="categorias", url=alfa_urlparse.build_url(host, 'categorieen/')))
    itemlist.append(Item(channel=item.channel, title="Buscar", action="search"))
    return itemlist


def search(item, texto):
    logger.info()
    _url_query_texto = texto
    texto = texto.replace(" ", "+")
    item.url = alfa_urlparse.build_url(host, query=[('s', u'{}'.format(_url_query_texto)), ('filter', 'latest')])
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
    itemlist.append(Item(channel=item.channel, title="Borsten" , action="lista", url=alfa_urlparse.build_url(host, '/', query='s=borsten&filter=latest'),
                                thumbnail = "https://images.sextube.nl/output/1670347e76ec08d7713496749c2a4068/poster.jpg"))
    soup = create_soup(item.url)
    matches = soup.find_all('div', class_='video-block-cat')
    for elem in matches:
        url = elem.a['href']
        title = elem.find('span', class_='title').text.strip()
        if elem.img.get("src", ""):
            thumbnail = elem.img['src']
        else:
            thumbnail = elem.img['data-src']
        cantidad = elem.find('div', class_='video-datas')
        if cantidad:
            title = "%s (%s)" %(title,cantidad.text.strip())
        url = urlparse.urljoin(item.url,url)
        thumbnail = urlparse.urljoin(item.url,thumbnail)
        plot = ""
        itemlist.append(Item(channel=item.channel, action="lista", title=title, url=url,
                             fanart=thumbnail, thumbnail=thumbnail , plot=plot) )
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
    matches = soup.find_all('div', class_='video-block')
    for elem in matches:
        url = elem.find('a', class_='infos')['href']
        title = elem.find('a', class_='infos')['title']
        thumbnail = elem.img['data-src']
        time = elem.find('span', class_='duration').text.strip() if elem.find('span', class_='duration') else ''
        quality = elem.find('span', class_='is-hd')
        if quality:
            title = "[COLOR yellow]%s[/COLOR] [COLOR red]HD[/COLOR] %s" % (time,title)
        else:
            title = "[COLOR yellow]%s[/COLOR] %s" % (time,title)
        plot = ""
        action = "play"
        if logger.info() is False:
            action = "findvideos"
        itemlist.append(Item(channel=item.channel, action=action, title=title, contentTitle=title, url=url,
                             fanart=thumbnail, thumbnail=thumbnail , plot=plot) )
    next_page = soup.find('a', class_='next')
    if next_page:
        next_page = next_page['href']
        next_page = urlparse.urljoin(item.url,next_page)
        itemlist.append(Item(channel=item.channel, action="lista", title="[COLOR blue]Página Siguiente >>[/COLOR]", url=next_page) )
    return itemlist


def findvideos(item):
    logger.info()
    itemlist = []
    soup = create_soup(item.url)
    url = soup.iframe['src']
    if "/player-x.php?q=" in url:
        import base64
        url = scrapertools.find_single_match(url, "q=([^']+)")
        url_decode = base64.b64decode(url).decode('utf-8')
        url_decode = urlparse.unquote(url_decode)
        
        patron = 'src="([^"]+)" label="(\d+p)"'
        matches = scrapertools.find_multiple_matches(url_decode, patron)
        for url, quality in matches:
            url = url.replace("%2F", "/").replace("#038;", "")
            url += "|Referer=%s/" % host
            itemlist.append(['[12milf] %s' %quality, url])
    return itemlist[::-1]


def play(item):
    logger.info()
    itemlist = []
    soup = create_soup(item.url)
    
    if soup.find_all('a', href=re.compile("/actor/[A-z0-9-]+(?:/|)")):
        pornstars = soup.find_all('a', href=re.compile("/actor/[A-z0-9-]+(?:/|)"))
        for x, value in enumerate(pornstars):
            pornstars[x] = value.get_text(strip=True)
        pornstar = ' & '.join(pornstars)
        pornstar = "[COLOR cyan] %s" %pornstar
        lista = item.contentTitle.split('[/COLOR]')
        if "[COLOR red]" in item.contentTitle:
            lista.insert (2, pornstar)
        else:
            lista.insert (1, pornstar)
        item.contentTitle = '[/COLOR]'.join(lista)
    
    url = soup.iframe['src']
    if "/player-x.php?q=" in url:
        import base64
        url = scrapertools.find_single_match(url, "q=([^']+)")
        url_decode = base64.b64decode(url).decode('utf-8')
        url_decode = urlparse.unquote(url_decode)
        
        patron = 'src="([^"]+)" label="(\d+p)"'
        matches = scrapertools.find_multiple_matches(url_decode, patron)
        for url, quality in matches:
            url = url.replace("%2F", "/").replace("#038;", "")
            url += "|Referer=%s/" % host
            itemlist.append(['[12milf] %s' %quality, url])
    return itemlist[::-1]