# -*- coding: utf-8 -*-
# -*- Server BurstCloud -*-
# -*- Created for Alfa-addon -*-
# -*- By the Alfa Develop Group -*-

from core import urlparse as alfa_urlparse
from core import httptools
from core import scrapertools
from core import urlparse
from platformcode import logger


kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 1, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}


def test_video_exists(page_url):
    global data, response
    logger.info("(page_url='%s')" % page_url)
    
    page_url = urlparse.unquote(page_url)
    
    response = httptools.downloadpage(page_url, **kwargs)
    # data = httptools.downloadpage(page_url)
    if response.code == 404:
        return False, "[burstcloud] El fichero no existe o ha sido borrado"
    data = response.data
    return True, ""


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("url=" + page_url)
    video_urls = []
    global response
    base_url = "https://www.burstcloud.co/file/play-request/"
    fileId = scrapertools.find_single_match(data, 'data-file-id="([^"]+)"')
    
    post = {"fileId": fileId}
    kwargs['headers']={"referer": page_url}
    response = httptools.downloadpage(base_url, post=post, **kwargs)
    v_data = response.json
    url = alfa_urlparse.add_url_headers(httptools.downloadpage(v_data["purchase"]["cdnUrl"]).url, {'referer': 'https://www.burstcloud.co/'})
    video_urls.append(['[burstcloud] MP4', url])
    
    return video_urls

