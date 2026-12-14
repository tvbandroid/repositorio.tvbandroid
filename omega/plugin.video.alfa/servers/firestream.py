# -*- coding: utf-8 -*-
# --------------------------------------------------------
# Conector firestream By Alfa development Group
# --------------------------------------------------------
import sys

from core import httptools
from core import scrapertools
from core import urlparse
from core.jsontools import json
from platformcode import logger

PY3 = False
if sys.version_info[0] >= 3: PY3 = True; unicode = str; unichr = chr; long = int


# https://firestream.to/e/4-cCG_Ab   (redirige a https://frstream.life/e/4-cCG_Ab)
# La pagina sirve un token de un solo uso (<script id="token-blob">...) que hay que
# canjear con un POST a /api/videos/{slug}/resolve para obtener la url firmada del m3u8.
# El token no esta ligado ni a la IP ni a las cookies ni al User-Agent, pero solo
# se puede usar una vez (la segunda vez devuelve 403 "Token expired or invalid").

kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 5, 'ignore_response_code': True,
          'timeout': 45, 'cf_assistant': False}

host = "https://firestream.to"

data = ""
base_url = ""


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)

    global data, base_url

    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    base_url = get_base_url(page_url, response)

    if response.code == 404 or "Video Not Found" in data or "File Not Found" in data \
            or "File is no longer available" in data:
        return False, "[firestream] El fichero no existe o ha sido borrado"

    # Los videos que llevan mucho tiempo sin verse se archivan y la pagina devuelve
    # un aviso de ~9 KB (cold-restore) en lugar del player
    if "cold-restore" in data and 'id="token-blob"' not in data:
        ok, msg = cold_restore(page_url)
        if not ok:
            return False, msg

        response = httptools.downloadpage(with_param(page_url, "t", "2"), **kwargs)
        data = response.data
        base_url = get_base_url(page_url, response)

    if 'id="token-blob"' not in data and '"signedVideoUrl"' not in data:
        return False, "[firestream] No se ha podido obtener el token del vídeo"

    return True, ""


def with_param(url, key, value):
    return "%s%s%s=%s" % (url, "&" if "?" in url else "?", key, value)


def cold_restore(page_url):
    """Devuelve (True, '') si el video ya esta listo, o (False, mensaje) si no se puede restaurar"""
    slug = get_slug(page_url)
    api = urlparse.urljoin(base_url, "/api/videos/%s/cold-restore" % slug)
    headers = {'Accept': 'application/json, text/plain, */*',
               'Content-Type': 'application/json',
               'Origin': base_url,
               'Referer': page_url}

    est = httptools.downloadpage(api, headers=headers, **kwargs)
    status = est.json if isinstance(est.json, dict) else {}

    if status.get('ready'):
        return True, ""
    if est.code != 200 or not status:
        logger.info("cold-restore no disponible: %s %s" % (est.code, status))
        return False, "[firestream] El vídeo está archivado y el servicio de restauración no responde"

    if status.get('state') in ('error', 'failed'):
        return False, "[firestream] El vídeo está archivado y no se ha podido restaurar"

    if status.get('state') == 'cold':
        # Lanza la restauracion (tarda ~60 s), el usuario solo tiene que reintentar
        httptools.downloadpage(api, post=json.dumps({}), headers=headers, **kwargs)
        return False, "[firestream] Vídeo archivado: restauración iniciada, reintenta en un minuto"

    return False, "[firestream] El vídeo se está restaurando, reintenta en un minuto"


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("(page_url='%s')" % page_url)

    global data, base_url

    video_urls = []

    # El token es de un solo uso: si el primer intento falla se pide la pagina de nuevo
    for intento in range(2):
        if intento == 1 or not data or not base_url:
            response = httptools.downloadpage(page_url, **kwargs)
            data = response.data
            base_url = get_base_url(page_url, response)

        video_urls = resolver(page_url)
        if video_urls:
            break

    return video_urls


def get_base_url(page_url, response):
    """Dominio final tras la redireccion firestream.to -> frstream.life"""
    url = getattr(response, "url", "") or page_url
    parsed = urlparse.urlparse(url)
    if parsed.netloc:
        return "%s://%s" % (parsed.scheme, parsed.netloc)
    return host


def get_slug(page_url):
    slug = scrapertools.find_single_match(page_url, r'/(?:e|d|v|embed)/([A-Za-z0-9_-]+)')
    if not slug:
        slug = page_url.split('?')[0].rstrip('/').split('/')[-1]
    return slug


def get_urls_from_json():
    """Algunos videos ya llevan la url firmada dentro del json de la pagina"""
    video_urls = []

    for key, label in [('signedVideoUrl', 'HD'), ('signedVideoSdUrl', 'SD'),
                       ('signedVideoMp4Url', 'mp4'), ('signedVideoSdMp4Url', 'mp4 SD')]:
        url = scrapertools.find_single_match(data, r'"%s"\s*:\s*"([^"]+)"' % key)
        if url:
            video_urls.append(["[firestream] %s" % label, url])

    return video_urls


def resolver(page_url):
    video_urls = get_urls_from_json()

    blob = scrapertools.find_single_match(data, r'id="token-blob"[^>]*>\s*([^<]+?)\s*<')
    slug = get_slug(page_url)

    if not blob or not slug:
        return video_urls

    post_url = urlparse.urljoin(base_url, "/api/videos/%s/resolve" % slug)
    post = json.dumps({'blob': blob})
    headers = {'Content-Type': 'application/json',
               'Accept': 'application/json, text/plain, */*',
               'Origin': base_url,
               'Referer': page_url}

    json_data = httptools.downloadpage(post_url, post=post, headers=headers, **kwargs).json

    if not json_data:
        return video_urls

    for key, label in [('signedVideoUrl', 'HD'), ('signedVideoSdUrl', 'SD'),
                       ('signedVideoMp4Url', 'mp4'), ('signedVideoSdMp4Url', 'mp4 SD')]:
        url = json_data.get(key, '')
        if url and not any(url == v[1] for v in video_urls):
            video_urls.append(["[firestream] %s" % label, url])

    return video_urls
