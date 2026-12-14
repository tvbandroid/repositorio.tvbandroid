# -*- coding: utf-8 -*-

from core import httptools
from core import scrapertools
from platformcode import logger, config
import requests

kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 0, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)
    global data, response
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    if not data.sucess or "Not Found" in data.data or "File was deleted" in data.data or "is no longer available" in data.data:
        return False, "[Userscloud] El fichero no existe o ha sido borrado"
    return True, ""


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("url=" + page_url)
    video_urls = []
    id_ = page_url.rsplit("/", 1)[1]
    fname = scrapertools.find_single_match(data.text, '<h2><b>([^<]+)')
    post = "op=download1&usr_login=&id=%s&fname=%s&referer=&method_free=Descarga Gratis" % (id_, fname)
    data1 = requests.post(page_url, data=post).text
    media_url = scrapertools.find_single_match(data1, '<source src="([^"]+)"')
    ext = scrapertools.get_filename_from_url(media_url)[-4:]
    #config.set_setting("player_mode", 3)
    video_urls.append(["%s [userscloud]" % ext, media_url])
    return video_urls
