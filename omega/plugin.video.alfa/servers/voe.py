# -*- coding: utf-8 -*-
# -*- Server Voe -*-
# -*- Created for Alfa-addon -*-
# -*- By the Alfa Develop Group -*-
# Thanks to ResolveURL for the logic
# --------------------------------------------------------
#
# 2026-11-24: repuesta la PUERTA ALTCHA que se llevo la actualizacion del addon (3.12.4, 13/11).
# voe encadena DOS pasos y la puerta esta en el SEGUNDO:
#     voe.sx/e/<id>                 -> ~755 chars (aviso con `permanentToken` y window.location)
#     <dominio final>/e/<id>        -> ~3.150 chars (la puerta ALTCHA)
#     POST del formulario           -> ~136.000 chars (la ficha del reproductor)
# y `httptools` de Kodi NO sigue redirecciones: el salto se da a mano y la puerta se mira DESPUES
# (mirarla antes fue el fallo del 2026-10-16 en Kodi: AttributeError 'NoneType' has no attribute 'group').
#
# ALTCHA es proof-of-work, no imagenes: password = nonce + contador uint32 BIG-ENDIAN y vale cuando
# PBKDF2-HMAC-SHA256(password, salt, iterations=cost, dklen=keyLength).hex() empieza por keyPrefix.
# En Python son ~0,14 s (PBKDF2 va en C).

import base64
import hashlib
import json as _json
import re
import struct
import sys
import time

from core import httptools
from core import scrapertools
from core.jsontools import json
from platformcode import logger
from core import urlparse

PY3 = False
if sys.version_info[0] >= 3: PY3 = True; unicode = str; unichr = chr; long = int

# `data` es lo que carga `test_video_exists` y lo que lee `get_video_url` (asi estaba). `pagina_final`
# es la url del dominio al que se salto, que es contra la que hay que resolver el `loader.js`.
data = ''
pagina_final = ''
kwargs = {'set_tls': True, 'set_tls_min': True, 'retries_cloudflare': 1, 'ignore_response_code': True, 
          'timeout': 5, 'cf_assistant': False}


# https://voe.sx/e/q1hvet1drcpe  ESTE NO RESUELVE es de PORNEZ
# https://voe.sx/e/s6kw3qgchq62

def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)
    global data, pagina_final, response
    
    response = httptools.downloadpage(page_url, **kwargs)
    data = response.data
    pagina_final = page_url
    if response.code == 404 or "Not found" in data or "File is no longer available" in data or "Error 404" in data:
        return False, "[Voe] El fichero no existe o ha sido borrado"
    
    if "permanentToken" in data:
        match = scrapertools.find_single_match(data, r"(?i)window\.location\.href\s*=\s*'([^']+)'")
        if match:
            pagina_final = match
            response = httptools.downloadpage(match, **kwargs)
            data = response.data

    # la puerta ALTCHA, ya sobre el dominio final
    if 'altcha-widget' in (data or ''):
        data, pagina_final = _pasa_altcha(pagina_final, data)
    return True, ""


def _pasa_altcha(url_puerta, data):
    """Resuelve el proof-of-work de la puerta y devuelve (ficha del reproductor, url final)."""
    token = scrapertools.find_single_match(data, r'name="_token"\s+value="([^"]+)"')
    reto_url = scrapertools.find_single_match(data, r'<altcha-widget[^>]*challenge="([^"]+)"')
    if not token or not reto_url:
        logger.error("[voe] la puerta ALTCHA no trae _token o challenge")
        return data, url_puerta

    respuesta = httptools.downloadpage(reto_url, headers={'Referer': url_puerta,
                                                          'Accept': 'application/json, text/plain, */*'}, **kwargs)
    reto = _como_dict(respuesta)
    params = (reto or {}).get('parameters') or {}
    if not params:
        logger.error("[voe] el reto ALTCHA no llego: %s" % str(reto)[:120])
        return data, url_puerta

    logger.info("[voe] puerta ALTCHA: %s cost=%s keyPrefix=%r"
                % (params.get('algorithm'), params.get('cost'), params.get('keyPrefix')))
    inicio = time.time()
    solucion, derivada = _resuelve_altcha(params)
    if solucion is None:
        logger.error("[voe] el ALTCHA no salio")
        return data, url_puerta

    # el sobre que manda el widget cuando el reto NO trae `_version` (el caso de voe)
    sobre = base64.b64encode(_json.dumps({
        'challenge': {'parameters': params, 'signature': reto.get('signature')},
        'solution': {'counter': solucion, 'derivedKey': derivada,
                     'time': int((time.time() - inicio) * 1000)}}).encode('utf-8')).decode('utf-8')

    respuesta = httptools.downloadpage(url_puerta, post={'_token': token, 'access': '0', 'altcha': sobre},
                                       headers={'Referer': url_puerta}, **kwargs)
    nuevo = respuesta.data or ''
    logger.info("[voe] ALTCHA resuelto (counter=%s en %.2f s); la puerta devuelve %s chars"
                % (solucion, time.time() - inicio, len(nuevo)))

    # la ficha del reproductor son ~136.000 chars y la puerta ~3.150
    if len(nuevo) > max(10000, len(data) * 2):
        match = scrapertools.find_single_match(nuevo, r"(?i)window\.location\.href\s*=\s*'([^']+)'")
        if match:
            return httptools.downloadpage(match, **kwargs).data, match
        return nuevo, url_puerta

    return data, url_puerta


def _resuelve_altcha(params, tope=2000000):
    """Busca el contador que satisface el reto. Devuelve (counter, derivedKey_hex) o (None, None)."""
    nonce = bytes.fromhex(params['nonce'])
    sal = bytes.fromhex(params['salt'])
    coste = int(params['cost'])
    largo = int(params.get('keyLength', 32))
    prefijo = str(params.get('keyPrefix', ''))
    for n in range(tope):
        hexa = hashlib.pbkdf2_hmac('sha256', nonce + struct.pack('>I', n), sal, coste, largo).hex()
        if hexa.startswith(prefijo):
            return n, hexa
    return None, None


def _como_dict(respuesta):
    salida = getattr(respuesta, 'json', None)
    if isinstance(salida, dict) and salida:
        return salida
    try:
        return _json.loads(respuesta.data)
    except Exception:
        return {}


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("(page_url='%s')" % page_url)
    global response
    video_urls = []
    
    r = re.search(r'json">\["([^"]+)"]</script>\s*<script\s*src="([^"]+)', data)
    if r and r.group(2):
        # contra el dominio FINAL: si la puerta salto de voe.sx al dominio rotatorio, el `loader.js`
        # es relativo a ese dominio y no al de la url que llego.
        url = urlparse.urljoin(pagina_final or page_url, r.group(2))
        response = httptools.downloadpage(url, **kwargs)
        datos = response.data

        if sys.version_info[0] >= 3 and isinstance(datos, bytes):
            datos = "".join(chr(x) for x in bytes(datos))
        repl = re.search(r"(\[(?:'\W{2}'[,\]]){1,9})", datos)

        if repl:
            s = voe_decode(r.group(1), repl.group(1))
            if s.get('source', ''):
                url = s['source']
            elif s.get('direct_access_url', ''):
                url = s['direct_access_url']
            video_urls.append(["[Voe]", url])

    video_srcs = scrapertools.find_multiple_matches(data, r"(?:mp4|hls)': '([^']+)'")
    if not video_srcs:
        bloque = scrapertools.find_single_match(data, r"sources.*?\}")
        video_srcs = scrapertools.find_multiple_matches(bloque, ": '([^']+)")
        
    if video_srcs:
        for url in video_srcs:
            if url.startswith("aHR0"):
                url = base64.b64decode(url).decode("utf-8")
            video_urls.append([" [Voe]", url])
    else:
        try:
            match = scrapertools.find_single_match(data, r"(?i)let\s[0-9a-f]+\s=\s'(.*?)'")
            dec_string = base64.b64decode(match).decode("utf-8")
            data_json = json.loads(dec_string[::-1])
            video_urls.append([" [Voe]", data_json['file']])
        except Exception as error:
            logger.error("Exception: {}".format(error))

    return video_urls


def voe_decode(ct, luts):
    lut = [''.join([('\\' + x) if x in '.*+?^${}()|[]\\' else x for x in i]) for i in luts.split("','")]
    txt = ''
    for i in ct:
        x = ord(i)
        if 64 < x < 91:
            x = (x - 52) % 26 + 65
        elif 96 < x < 123:
            x = (x - 84) % 26 + 97
        txt += chr(x)
    for i in lut:
        txt = re.sub(i, '_', txt)
    txt = "".join(txt.split("_"))
    ct = base64.b64decode(txt)
    txt = ''.join([chr(i - 3) for i in ct])
    txt = base64.b64decode(txt[::-1])
    return json.loads(txt)
