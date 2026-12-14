# Conector xpornium By Alfa development Group
# --------------------------------------------------------
from core import httptools
from core import scrapertools
from core import urlparse
from platformcode import logger

kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 0, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)
    
    global data, response
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    # data = httptools.downloadpage(page_url)
    if response.code == 404:
        return False, "[xpornium] El archivo no existe o  ha sido borrado"
    return True, ""

# XPSYS('Ly9kbC1hLTEueHAtY2RuLm5ldC92aWRlby9iZjgxNmVlZDQwYWM5NjI2NjZjYzAwMDZmMzBlYzk4Zi9Mb1JRdXp4X0FOTmIwMy1SQ1BxWUdRLzE2NzI4NTQ4ODE=')

def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("url=" + page_url)
    video_urls = []
    global data, response
    # data = httptools.downloadpage(page_url).data
    url = scrapertools.find_single_match(data, "XPSYS\('([^']+)'")
    import base64
    url = base64.b64decode(url).decode('utf-8')
    url = urlparse.unquote(url)
    if not url.startswith("https"):
        url = "https:%s" % url
    video_urls.append(['[xpornium] mp4' , url])
    return video_urls
