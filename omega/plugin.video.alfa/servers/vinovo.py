# -*- coding: utf-8 -*-

from core import urlparse as alfa_urlparse
import sys
PY3 = False
if sys.version_info[0] >= 3: PY3 = True; unicode = str; unichr = chr; long = int

if not PY3: from lib import alfaresolver
else: from lib import alfaresolver_py3 as alfaresolver
# from lib import alfaresolver_source as alfaresolver

import base64
from core import httptools
from core import scrapertools
from platformcode import logger


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)

    data = httptools.downloadpage(page_url, referer=page_url).data

    if 'Video not found' in data or 'name="token"' not in data:
        return False, "[vinovo] El fichero no existe o ha sido borrado"
    return True, ""


def sufijo_kodi(url, page_url, ua):
    """Cabeceras que Kodi tiene que mandar al CDN (van en la propia URL con |).

    Van EN CRUDO a proposito: el CDN compara el User-Agent exacto y no todos los
    reproductores desescapan el sufijo; con valores ya codificados (%20) el UA
    llegaria distinto y el CDN responderia 403.
    """
    pares = [('Referer', page_url), ('User-Agent', ua)]
    return url + '|' + '&'.join('%s=%s' % (clave, valor) for clave, valor in pares)


def get_video_url(page_url, video_password):
    logger.info("(page_url='%s')" % page_url)
    video_urls = []

    partes = page_url.split("/e/")
    if len(partes) < 2:
        logger.info("url no reconocida: %s" % page_url)
        return video_urls
    host = partes[0]
    codigo = partes[1].split("/")[0].split("?")[0]

    # El CDN ata el token al User-Agent con el que se pidio: hay que usar el
    # mismo en la ficha, en la API y en la reproduccion, o devuelve 403.
    ua = httptools.get_user_agent()
    cabeceras = {'User-Agent': ua}

    data = httptools.downloadpage(page_url, referer=page_url, headers=cabeceras).data
    tok = scrapertools.find_single_match(data, 'name="token" content="([^"]+)"')
    base = scrapertools.find_single_match(data, '<video.*?data-base="([^"]+)"')
    if not tok or not base:
        logger.info("la ficha no trae token o data-base: %s" % page_url)
        return video_urls

    # La API exige ademas la cabecera Origin y la cookie de sesion (PHPSESSID)
    # que deja la ficha; sin ellas responde {"status": "fail",
    # "message": "Invalid csrf"} / "Invalid origin".
    api = alfa_urlparse.build_url(host, u'/api/file/url/{}'.format(codigo))
    cab_api = {'Origin': host,
               'X-Requested-With': 'XMLHttpRequest',
               'Accept': 'application/json, text/javascript, */*; q=0.01'}

    def pide_api(recaptcha=''):
        post = {'token': tok}
        if recaptcha:
            post['recaptcha'] = recaptcha
        try:
            return httptools.downloadpage(api, post=post, headers=dict(cab_api, **cabeceras),
                                          referer=page_url).json or {}
        except Exception as e:
            logger.info("fallo en la API de vinovo: %s" % str(e))
            return {}

    res = pide_api()
    if not res.get('token'):
        co = base64.b64encode((host + ':443').encode('utf-8')).decode('utf-8').replace('=', '')
        res = pide_api(alfaresolver.rcap(data, base, co))

    token = res.get('token')
    if not token:
        logger.info("la API no devolvio token (%s): %s" % (page_url, str(res)[:200]))
        return video_urls

    url = "%s/stream/%s" % (base, token)
    url = sufijo_kodi(url, page_url, ua)
    video_urls.append(["[vinovo]", url])
    return video_urls
