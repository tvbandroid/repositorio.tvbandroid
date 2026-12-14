# -*- coding: utf-8 -*-
from core import urlparse as alfa_urlparse
import re
from core import httptools
from core import scrapertools
from core import urlparse
from platformcode import logger
import base64

kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 0, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)
    global data, server, response
    server = scrapertools.get_domain_from_url(page_url).split(".")[-2]
    # server = scrapertools.find_single_match(page_url, 'www.([A-z0-9-]+).com')
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    if "<h2>WE ARE SORRY</h2>" in data or 'Video Not found' in data:
        return False, "[%s] El fichero no existe o ha sido borrado" % server
    return True, ""


def get_video_url(page_url, video_password):
    logger.info("(page_url='%s')" % page_url)
    global response
    video_urls = []
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    data = re.sub(r"\n|\r|\t|&nbsp;|<br>|<br/>", "", data)
    encode = scrapertools.find_single_match(data,"window.INITIALSTATE =\s+'([^']+)'")
    decode = base64.b64decode(encode).decode('utf-8')
    decode = urlparse.unquote(decode)
    label = scrapertools.find_multiple_matches(decode, '"label":"p(\d+)"')
    label = label[::-1]
    label = '+'.join(label)
    id = scrapertools.find_single_match(decode,'"mediaId":(\d+),')
    post = {}
    headers = {"origin":alfa_urlparse.urlunsplit(('https', u'www.{}.com'.format(server), "", "", ""))}
    post_url = alfa_urlparse.build_url(alfa_urlparse.urlunsplit(('https', u'token.{}.com'.format(server), "", "", "")), u'/{}/embeds/{}'.format(id, label))
    response = httptools.downloadpage(post_url, post = post, headers=headers, add_referer=True, **kwargs)
    data = response.data
    patron = '"(\d+)":.*?'
    patron += ',"token":"([^"]+)"'
    matches = scrapertools.find_multiple_matches(data, patron)
    for quality,url in matches:
        video_urls.append(["[%s] %sp" % (server,quality), url])
    return video_urls
