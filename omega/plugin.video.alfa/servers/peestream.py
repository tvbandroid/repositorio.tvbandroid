# -*- coding: utf-8 -*-
# --------------------------------------------------------
# Conector PeeStream (peestream.com / peeplayer.com) para Alfa
# --------------------------------------------------------
#
# Flujo comprobado el 2026-11-25 con https://peestream.com/e/DJ6gnyoY0bRS:
#
#   GET peestream.com/e/<codigo>   -> 302 a peeplayer.com/e/<codigo>
#   GET peeplayer.com/e/<codigo>   -> ficha del reproductor (~110-130 KB) con
#        var STOK   = "1795629308.xxxx.yyyy"   (token de reproduccion)
#        var MSG_ID = 150768                   (id interno del video)
#   master.m3u8 = <player>/m/<MSG_ID>/master.m3u8?t=<STOK>
#      -> variante <player>/b/<MSG_ID>/index.m3u8  (HLS AES-128)
#      -> clave   https://pee.xtremestream.xyz/k/<MSG_ID>  (16 bytes)
#      -> segmentos <player>/b/<MSG_ID>/segNNNNN.ts
#
# Ni la clave ni los segmentos piden token (responden 200 con cualquier
# User-Agent; sin User-Agent dan 403, pero Kodi siempre manda uno).
#
# Lo unico delicado es la ficha: el origen tarda ~35-70 s en servirla y a veces
# contesta una pagina "Just a moment" (meta refresh de 12 s) mientras reconecta
# el video. Por eso se usa un timeout largo, se reintenta y el resultado se
# guarda en `data` (mismo proceso) y en una propiedad de ventana de Kodi (para
# que un segundo intento del usuario no vuelva a esperar).

import json
import time

from core import httptools
from core import scrapertools
from platformcode import logger

TIMEOUT = 90          # la ficha tarda ~40-55 s
INTENTOS = 2          # el origen contesta "Just a moment" casi la mitad de las veces
ESPERA = 12           # el propio aviso pide recargar cada 12 s
PLAYER = 'https://peeplayer.com'

CACHE_PROPIEDAD = 'alfa_peestream_url'
CACHE_TTL = 600       # 10 minutos: el token de la ficha dura bastante mas

# Estado que comparte test_video_exists con get_video_url (mismo proceso)
data = ''
base_player = PLAYER


def _codigo(page_url):
    return page_url.rstrip('/').split('/')[-1].split('?')[0]


def _datos_ficha(texto):
    """Devuelve (STOK, MSG_ID) de la ficha, o ('', '') si no es la buena."""
    stok = scrapertools.find_single_match(texto, r'var STOK\s*=\s*"([^"]+)"')
    msg = scrapertools.find_single_match(texto, r'var MSG_ID\s*=\s*(\d+)')
    if not stok or not msg:
        return '', ''
    return stok, msg


def _cache_lee(codigo):
    """URL ya resuelta para ese codigo en los ultimos minutos (evita otra espera)."""
    try:
        import xbmcgui
        crudo = xbmcgui.Window(10000).getProperty(CACHE_PROPIEDAD)
        datos = json.loads(crudo) if crudo else {}
        if datos.get('codigo') == codigo and (time.time() - float(datos.get('ts', 0))) < CACHE_TTL:
            return datos.get('url', '')
    except Exception:
        pass
    return ''


def _cache_guarda(codigo, url):
    try:
        import xbmcgui
        xbmcgui.Window(10000).setProperty(CACHE_PROPIEDAD, json.dumps(
            {'codigo': codigo, 'url': url, 'ts': time.time()}))
    except Exception:
        pass


def _descarga_ficha(page_url):
    """Descarga la ficha reintentando cuando el origen aun no tiene el video listo."""
    global data, base_player

    cabeceras = {'Referer': 'https://peestream.com/',
                 'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8'}
    data = ''
    base_player = PLAYER

    for intento in range(INTENTOS):
        final = page_url
        codigo_http = '?'
        try:
            respuesta = httptools.downloadpage(page_url, headers=cabeceras, timeout=TIMEOUT,
                                               hide_infobox=True, ignore_response_code=True)
            # peestream.com contesta 302 hacia el dominio del reproductor: el salto
            # se da a mano por si este httptools no sigue redirecciones.
            if respuesta.code in (301, 302):
                destino = (respuesta.headers or {}).get('location', '')
                if destino:
                    logger.info("[peestream] la ficha salta a %s" % destino)
                    final = destino
                    respuesta = httptools.downloadpage(destino, headers=cabeceras, timeout=TIMEOUT,
                                                       hide_infobox=True, ignore_response_code=True)
            data = respuesta.data or ''
            codigo_http = respuesta.code
            final = getattr(respuesta, 'url', '') or final
            if 'peeplayer' in final:
                base_player = 'https://' + final.split('//')[-1].split('/')[0]
        except Exception as e:
            logger.error("[peestream] fallo descargando la ficha: %s" % str(e))
            data = ''

        stok = _datos_ficha(data)[0]
        logger.info("[peestream] ficha: HTTP %s, %s chars, just_a_moment=%s, stok=%s"
                    % (codigo_http, len(data), 'Just a moment' in data, bool(stok)))

        if stok:
            break
        if 'Video not found' in data or 'File not found' in data:
            break
        if intento + 1 < INTENTOS:
            logger.info("[peestream] la ficha aun no trae STOK; reintento en %s s" % ESPERA)
            time.sleep(ESPERA)
            continue
        break

    return data


def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)

    if _cache_lee(_codigo(page_url)):
        return True, ""

    texto = _descarga_ficha(page_url)

    if 'Video not found' in texto or 'File not found' in texto:
        return False, "[PeeStream] El fichero no existe o ha sido borrado"
    if 'Just a moment' in texto:
        return False, "[PeeStream] El servidor esta reconectando el video; intentalo en unos minutos"
    if not _datos_ficha(texto):
        logger.error("[peestream] la ficha no trae STOK/MSG_ID (%s chars)" % len(texto))
        return False, "[PeeStream] No se ha podido leer el reproductor"
    return True, ""


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("(page_url='%s')" % page_url)
    video_urls = []

    codigo = _codigo(page_url)
    url = _cache_lee(codigo)

    if not url:
        stok, msg = _datos_ficha(data)
        if not stok:
            stok, msg = _datos_ficha(_descarga_ficha(page_url))
        if not stok:
            logger.error("[peestream] sin STOK/MSG_ID no hay master.m3u8")
            return video_urls
        url = "%s/m/%s/master.m3u8?t=%s" % (base_player, msg, stok)
        _cache_guarda(codigo, url)

    video_urls.append(["[PeeStream]", url])
    return video_urls
