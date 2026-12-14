# -*- coding: utf-8 -*-
from core import urlparse as alfa_urlparse
import re
from core import httptools
from core import scrapertools
from platformcode import logger

kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 1, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}

def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)
    global data, response
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    if "<h2>WE ARE SORRY</h2>" in data or '<title>404 Not Found</title>' in data:
        return False, "[definebabe] El fichero no existe o ha sido borrado"
    return True, ""


def get_video_url(page_url, video_password):
    logger.info("(page_url='%s')" % page_url)
    global response
    video_urls = []
    res = ['480', '720']
    for quality in res:
        url = alfa_urlparse.build_url('https://www.definebabe.com', '/player/get_video.php', query=[('q', u'{}p'.format(u'{}'.format(quality)))])
        response = httptools.downloadpage(url, follow_redirects=False, referer=page_url, **kwargs)
        redir = response.headers.get("location", '')
        video_urls.append(["[definebabe] %s" %quality, redir])
    return video_urls

