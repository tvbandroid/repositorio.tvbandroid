# -*- coding: utf-8 -*-
# --------------------------------------------------------
# Conector tusfiles By Alfa development Group
# --------------------------------------------------------

from core import httptools
from core import scrapertools
from platformcode import logger

kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 0, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)
    global data, response
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    if "no longer exists" in data or "to copyright issues" in data:
        return False, "[tusfiles] El video ha sido borrado"
    return True, ""


def get_video_url(page_url, user="", password="", video_password=""):
    logger.info("(page_url='%s')" % page_url)
    global response
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    video_urls = []
    videourl = scrapertools.find_single_match(data, 'source src="([^"]+)')
    video_urls.append([".MP4 [tusfiles]", videourl])

    return video_urls
