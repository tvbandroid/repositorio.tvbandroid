# -*- coding: utf-8 -*-
# --------------------------------------------------------
# Conector filemoon (plataforma "Byse")
#
# MEDIDO el 2026-10-12. La web ya NO es el filemoon de antes: es el panel "Byse", y su
# reproductor no entrega el video sin pasar antes un captcha. Ese captcha NO es una imagen:
# es un PROOF-OF-WORK que se puede calcular desde el addon (no hace falta "pulsar" nada).
#
#   GET  /api/videos/<id>/details              -> 200 / 404 (para test_video_exists)
#   GET  /api/videos/<id>/settings             -> dice si el video pide captcha
#   POST /api/videos/<id>/embed/captcha        -> {"pow_nonce","pow_difficulty","pow_token"}
#   POST /api/videos/<id>/embed/captcha/verify -> {"status":"ok","token":..}  (el token dura 1800 s)
#   POST /api/videos/<id>/playback             -> playback cifrado. Exige LAS DOS COSAS:
#                                                 cabecera "X-Captcha-Token" Y cuerpo {"fingerprint": {...}}
#                                                 (sin el token: 428 captcha_required;
#                                                  sin "fingerprint": 405 method not allowed)
#
# El proof-of-work: hallar el menor entero `s` tal que  hash(nonce + ":" + s)  tenga
# `pow_difficulty` bits a cero por delante. OJO: ese hash NO es SHA-256, es un hash propio del
# reproductor (portado abajo en `_hash_pow`); con SHA-256 el servidor contesta "pow_failed".
# La dificultad medida es 16-17 bits, o sea 65.536-131.072 intentos: entre 1 y 7 minutos en Python
# (1,8 ms por intento). Por eso el token se guarda en el directorio de datos del addon: dura 30
# minutos, sirve para OTROS videos y OTROS dominios, y aguanta incluso un cambio de IP (todo medido),
# con lo que la espera se paga una sola vez por sesion.
#
# El playback va cifrado (AES-256-GCM) y `key_parts` trae 30 trozos: solo DOS son la clave, los
# que dice `version` ([version, 31-version], indices 1-based). Los otros 28 (24 bytes) son senuelos.
#
# OJO, y no es culpa del conector: el CDN de los .m3u8 (edgeN-*-sprintcdn.*, rango 185.248.171.x)
# esta BLOQUEADO por la operadora del usuario. Medido el 2026-11-30: el bloqueo es POR SNI, no por
# IP. El TCP al 185.248.171.170 abre en 0,05 s y el handshake TLS solo se corta cuando el
# ClientHello lleva el nombre "edgeN-*-sprintcdn.r66nv9ed.com"; con cualquier otro SNI (o con la
# IP a secas) ese mismo servidor contesta 200 #EXTM3U, la variante y los segmentos (video/MP2T,
# 0x47).
#
# Por eso, cuando el SNI esta cortado (`_sni_cortado`), el video NO se le da a Kodi con la IP:
# el certificado del CDN es de *.r66nv9ed.com y no vale para una IP, y esta version de
# inputstream.adaptive se salta "ssl_verify_peer" (probado con un .strm: sigue dando el error 60).
# Lo que se hace es servir el video por el proxy local de lib/fmproxy.py: Kodi habla HTTP normal
# con 127.0.0.1 (sin TLS ni certificado) y el proxy habla con el CDN por TLS poniendo la IP, que
# es lo unico que la operadora no filtra. El proxy reescribe las listas para que master, variante
# y segmentos pasen todos por el.
#
# Con VPN/WARP (comprobado el 2026-10-13) el SNI no se corta y el conector usa la url normal.
# En ambos casos el CDN NO pide cabeceras: master, variante y segmento dan 200 hasta con el
# User-Agent de Kodi, y el token sobrevive al cambio de IP.
#
# DOMINIOS. Medido el 2026-12-07. Todo se pide al MISMO host del enlace (<host>/api/...), asi que el
# dominio del enlace es lo unico que importa. El .json normalizaba todo a filemooon.link (tres oes),
# y ese dominio ya NO existe: NXDOMAIN en el DNS publico, y en Kodi "getaddrinfo failed" -> el video
# salia como "no existe" sin llegar a pedir nada. Ahora el .json normaliza a filemoon.sx, que
# responde la cadena entera (details, settings, captcha 16 bits, verify y playback AES-256-GCM).
#   - filemoon.sx y filemoon.to: sirven la API (200 y 404 "video record missing" con un id real).
#   - bysewihe.com: tambien, pero su portada da 403 y es un dominio que rota.
#   - byse.sx: la API contesta 403 {"error":"access blocked on this domain"}; NO sirve.
#   - filemoon.in, moonembed.sx, abyssplayer.to, x08.online: NXDOMAIN.
# Aun asi, `_bases` no se fia de un solo dominio: si el del enlace no contesta (o esta bloqueado),
# prueba los conocidos por orden. Eso rescata los enlaces ya guardados con filemooon.link.
# --------------------------------------------------------

import base64
import json
import os
import re
import socket
import ssl
import time
import sys

PY3 = sys.version_info[0] >= 3

from core import httptools
from core import urlparse
if PY3:
    from core import proxytools_py3 as proxytools
else:
    from core import proxytools
from platformcode import config, logger
import patch

# retries_cloudflare a 0: la API responde a la primera y el solucionador de Cloudflare de Alfa
# solo añadiria esperas.
kwargs = {"set_tls": True, "set_tls_min": True, "retries_cloudflare": 0,
          "ignore_response_code": True, "cf_assistant": False, "timeout": 20}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36")

patch.unfix_path()
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    _have_cryptography = True
except Exception:
    _have_cryptography = False
    AESGCM = None
try:
    from Cryptodome.Cipher import AES as PyCryptoAES
    _have_pycrypto = True
except Exception:
    try:
        from Crypto.Cipher import AES as PyCryptoAES
        _have_pycrypto = True
    except Exception:
        _have_pycrypto = False
        PyCryptoAES = None
patch.fix_path()


# ---------------------------------------------------------------------------
# utilidades
# ---------------------------------------------------------------------------
def _partir(page_url):
    """Separa la url de su sufijo |cabeceras=.. (Alfa se lo pega al enlace)."""
    if '|' not in page_url:
        return page_url, {}
    url, resto = page_url.split('|', 1)
    return url, dict(urlparse.parse_qsl(resto))


def _base(url):
    """https://filemoon.sx/e/xxxx -> https://filemoon.sx"""
    trozo = urlparse.urlparse(url)
    if not trozo.scheme or not trozo.netloc:
        return ''
    return '%s://%s' % (trozo.scheme, trozo.netloc)


# Dominios conocidos que sirven la misma API (medido el 2026-12-07, ver la cabecera). El del enlace
# se prueba primero; detras van estos, por si el enlace viene de un dominio que ya caduco (el caso de
# filemooon.link). byse.sx NO esta: su API contesta 403 "access blocked on this domain".
BASES_CONOCIDAS = ('https://filemoon.sx', 'https://filemoon.to', 'https://bysewihe.com')


def _bases(base):
    """El dominio del enlace y, detras, los conocidos que sirven la misma API."""
    lista = [base] if base else []
    for conocido in BASES_CONOCIDAS:
        if conocido not in lista:
            lista.append(conocido)
    return lista


def _sirve(codigo_http, datos):
    """¿Ese dominio ha contestado de verdad? Ni error de red (0) ni "access blocked on this domain"."""
    if not codigo_http:
        return False
    return 'blocked' not in str((datos or {}).get('error', '')).lower()


def _codigo(url):
    """El id del video (12 caracteres en los casos vistos)."""
    match = re.search(r'/(?:e|d)/([A-Za-z0-9]+)', url)
    return match.group(1) if match else ''


def _cabeceras(pagina, extra=None):
    cab = {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*',
           'Referer': pagina, 'Origin': _base(pagina)}
    if extra:
        cab.update(extra)
    return cab


def _peticion(url, datos=None, cabeceras=None):
    """Devuelve (codigo, dict). Nunca lanza: si la respuesta no es JSON, el dict va vacio."""
    global response
    opt = dict(kwargs)
    opt['headers'] = dict(cabeceras or {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*'})
    if datos is not None:
        opt['post'] = json.dumps(datos)
        opt['headers']['Content-Type'] = 'application/json'

    try:
        response = httptools.downloadpage(url, **opt)
        codigo = response.code
    except Exception as e:
        logger.error('[filemoon] fallo la peticion %s: %s' % (url, e))
        return 0, {}

    salida = getattr(response, 'json', None)
    if not isinstance(salida, dict) or not salida:
        salida = {}
        crudo = getattr(response, 'data', '') or ''
        if isinstance(crudo, bytes):
            crudo = crudo.decode('utf-8', 'replace')
        try:
            salida = json.loads(crudo)
        except Exception:
            salida = {}

    return codigo, salida


# ---------------------------------------------------------------------------
# proof-of-work (port literal del reproductor: /assets/pow-*.js)
# ---------------------------------------------------------------------------
_M = 0xFFFFFFFF
_BE = 512
_LT = _BE - 1
_LR = 2654435761
_HR = 2246822519


def _hash_pow(datos, palabras=8):
    """Hash propio del reproductor Byse (NO es SHA-256).

    Devuelve los `palabras` primeros enteros de 32 bits del resumen. Se puede pedir menos de 8
    porque las palabras se calculan EN ORDEN y no dependen de las siguientes; para una dificultad
    de 16 bits basta la primera, y eso ahorra un 22% del trabajo (ver `_cumple_pow`).
    """
    e0, e1, e2, e3 = 1779033703, 3144134277, 1013904242, 2773480762
    for byte in datos:
        e0 = (e0 + byte) & _M
        e0 = ((e0 << 7) | (e0 >> 25)) & _M
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 16) | (t >> 16)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 12) | (t >> 20)) & _M
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 8) | (t >> 24)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 7) | (t >> 25)) & _M

    # 8 rondas de mezcla
    for _ in range(8):
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 16) | (t >> 16)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 12) | (t >> 20)) & _M
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 8) | (t >> 24)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 7) | (t >> 25)) & _M

    # estado interno de 512 palabras
    r = [0] * _BE
    for i in range(_BE):
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 16) | (t >> 16)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 12) | (t >> 20)) & _M
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 8) | (t >> 24)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 7) | (t >> 25)) & _M
        r[i] = e0 ^ e2

    for _ in range(2):
        for s in range(_BE):
            c = (r[s] + r[r[s] & _LT]) & _M
            c = ((c << 13) | (c >> 19)) & _M
            c = (c ^ ((r[(s + 1) & _LT] * _LR) & _M)) & _M
            r[s] = c
            e0 = e0 ^ c
            e0 = (e0 + e1) & _M
            t = e3 ^ e0
            e3 = ((t << 16) | (t >> 16)) & _M
            e2 = (e2 + e3) & _M
            t = e1 ^ e2
            e1 = ((t << 12) | (t >> 20)) & _M
            e0 = (e0 + e1) & _M
            t = e3 ^ e0
            e3 = ((t << 8) | (t >> 24)) & _M
            e2 = (e2 + e3) & _M
            t = e1 ^ e2
            e1 = ((t << 7) | (t >> 25)) & _M

    salida = [0] * palabras
    porcion = _BE // 8
    for i in range(palabras):
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 16) | (t >> 16)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 12) | (t >> 20)) & _M
        e0 = (e0 + e1) & _M
        t = e3 ^ e0
        e3 = ((t << 8) | (t >> 24)) & _M
        e2 = (e2 + e3) & _M
        t = e1 ^ e2
        e1 = ((t << 7) | (t >> 25)) & _M
        v = e0
        arranque = i * porcion
        for c in range(porcion):
            d = r[arranque + c]
            v = (v + d) & _M
            v = ((v << 5) | (v >> 27)) & _M
            v = (v ^ ((d * _HR) & _M)) & _M
        salida[i] = (v ^ e2) & _M
    return salida


def _ceros_delante(palabras):
    """Bits a cero por delante del resumen (la misma cuenta que hace el reproductor)."""
    total = 0
    for x in palabras:
        if x == 0:
            total += 32
            continue
        return total + (32 - x.bit_length())
    return total


def _cumple_pow(datos, dificultad):
    """¿El hash de `datos` tiene `dificultad` bits a cero por delante? Solo calcula lo necesario.

    Con `dificultad` bits hacen falta `dificultad//32 + 1` palabras: si todas salen a cero, la
    cuenta parcial (32 por palabra) ya supera la dificultad, y si alguna no lo es, el numero de
    ceros se cuenta exacto desde el principio.
    """
    if dificultad <= 0:
        return True

    necesarias = int(dificultad) // 32 + 1
    if necesarias > 8:
        necesarias = 8

    return _ceros_delante(_hash_pow(datos, necesarias)) >= dificultad


# ---------------------------------------------------------------------------
# el mismo hash, en JS: se resuelve en el WebView de Alfa Assistant (V8)
#
# Medido el 2026-10-16: 54,73 us por intento contra 1,72 ms en Python (31x), y da exactamente los
# mismos enteros que `_hash_pow` (si no, el servidor contesta "pow_failed"). Solo se calcula la
# PRIMERA palabra, que es lo que necesita una dificultad de 16-17 bits (`_cumple_pow`).
# Se mete en el guion con marcas para no repetir el nonce ni la dificultad a mano:
#   __BASE__  -> json.dumps(nonce + ':')   __DIF__ -> bits   __TOPE__ -> 4 veces lo esperado
# Devuelve 'solucion=<n>' (o 'solucion=-1'), que es lo que busca `_resuelve_pow_js`.
# ---------------------------------------------------------------------------
_JS_HASH = r"""
function rotl(x, k) { return (((x << k) | (x >>> (32 - k))) >>> 0); }

function primerPalabra(bytes) {
  var e0 = 1779033703, e1 = 3144134277, e2 = 1013904242, e3 = 2773480762, t, i;
  for (i = 0; i < bytes.length; i++) {
    e0 = (e0 + bytes[i]) >>> 0; e0 = rotl(e0, 7); e0 = (e0 + e1) >>> 0;
    t = (e3 ^ e0) >>> 0; e3 = rotl(t, 16);
    e2 = (e2 + e3) >>> 0;
    t = (e1 ^ e2) >>> 0; e1 = rotl(t, 12);
    e0 = (e0 + e1) >>> 0;
    t = (e3 ^ e0) >>> 0; e3 = rotl(t, 8);
    e2 = (e2 + e3) >>> 0;
    t = (e1 ^ e2) >>> 0; e1 = rotl(t, 7);
  }
  for (var k = 0; k < 8; k++) {
    e0 = (e0 + e1) >>> 0;
    t = (e3 ^ e0) >>> 0; e3 = rotl(t, 16);
    e2 = (e2 + e3) >>> 0;
    t = (e1 ^ e2) >>> 0; e1 = rotl(t, 12);
    e0 = (e0 + e1) >>> 0;
    t = (e3 ^ e0) >>> 0; e3 = rotl(t, 8);
    e2 = (e2 + e3) >>> 0;
    t = (e1 ^ e2) >>> 0; e1 = rotl(t, 7);
  }
  var r = new Uint32Array(512);
  for (var i2 = 0; i2 < 512; i2++) {
    e0 = (e0 + e1) >>> 0;
    t = (e3 ^ e0) >>> 0; e3 = rotl(t, 16);
    e2 = (e2 + e3) >>> 0;
    t = (e1 ^ e2) >>> 0; e1 = rotl(t, 12);
    e0 = (e0 + e1) >>> 0;
    t = (e3 ^ e0) >>> 0; e3 = rotl(t, 8);
    e2 = (e2 + e3) >>> 0;
    t = (e1 ^ e2) >>> 0; e1 = rotl(t, 7);
    r[i2] = (e0 ^ e2) >>> 0;
  }
  for (var p = 0; p < 2; p++) {
    for (var s = 0; s < 512; s++) {
      var c = (r[s] + r[r[s] & 511]) >>> 0;
      c = rotl(c, 13);
      c = (c ^ Math.imul(r[(s + 1) & 511], 2654435761)) >>> 0;
      r[s] = c;
      e0 = (e0 ^ c) >>> 0;
      e0 = (e0 + e1) >>> 0;
      t = (e3 ^ e0) >>> 0; e3 = rotl(t, 16);
      e2 = (e2 + e3) >>> 0;
      t = (e1 ^ e2) >>> 0; e1 = rotl(t, 12);
      e0 = (e0 + e1) >>> 0;
      t = (e3 ^ e0) >>> 0; e3 = rotl(t, 8);
      e2 = (e2 + e3) >>> 0;
      t = (e1 ^ e2) >>> 0; e1 = rotl(t, 7);
    }
  }
  e0 = (e0 + e1) >>> 0;
  t = (e3 ^ e0) >>> 0; e3 = rotl(t, 16);
  e2 = (e2 + e3) >>> 0;
  t = (e1 ^ e2) >>> 0; e1 = rotl(t, 12);
  e0 = (e0 + e1) >>> 0;
  t = (e3 ^ e0) >>> 0; e3 = rotl(t, 8);
  e2 = (e2 + e3) >>> 0;
  t = (e1 ^ e2) >>> 0; e1 = rotl(t, 7);
  var v = e0;
  for (var c2 = 0; c2 < 64; c2++) {
    var d = r[c2];
    v = (v + d) >>> 0; v = rotl(v, 5); v = (v ^ Math.imul(d, 2246822519)) >>> 0;
  }
  return (v ^ e2) >>> 0;
}

function aBytes(texto) {
  var b = new Uint8Array(texto.length);
  for (var i = 0; i < texto.length; i++) b[i] = texto.charCodeAt(i);
  return b;
}

var base = __BASE__;
var dif = __DIF__;
var tope = __TOPE__;
var solucion = -1;
for (var n = 0; n <= tope; n++) {
  if (Math.clz32(primerPalabra(aBytes(base + n))) >= dif) { solucion = n; break; }
}
return 'solucion=' + solucion;
"""


def _cierra(dialogo):
    try:
        dialogo.close()
    except Exception:
        pass


def _resuelve_pow(nonce, dificultad, dialogo=None):
    """Busca la solucion del reto. Devuelve str, o None si el usuario cancela o se agota."""
    if dificultad <= 0:
        return '0'

    prefijo = (nonce + ':').encode('ascii')
    esperados = 1.0 * (2 ** int(dificultad))
    # tope de seguridad: 4 veces lo esperado. Si con eso no ha salido, algo va mal (la
    # probabilidad de no encontrarlo en 4 veces la media es ~2%): mejor decirlo que colgarse.
    tope = int(esperados * 4)
    s = 0
    while True:
        for _ in range(1024):
            if _cumple_pow(prefijo + str(s).encode('ascii'), dificultad):
                _cierra(dialogo)
                return str(s)
            s += 1
            if s > tope:
                logger.error('[filemoon] el captcha no salio en %s intentos (se abandona)' % s)
                _cierra(dialogo)
                return None
        if dialogo:
            # probabilidad de haber dado YA con la solucion: 1 - 2^(-s/esperados). Se mueve desde
            # el primer momento (la cuenta de intentos empieza en 0, no al 100% de la media).
            porcentaje = int(100 * (1.0 - (2.0 ** (-1.0 * s / esperados))))
            if porcentaje > 99:
                porcentaje = 99
            try:
                dialogo.update(porcentaje, 'Resolviendo el captcha del reproductor... '
                               '%s intentos (%s%%). Se hace una vez cada 30 minutos.' % (s, porcentaje))
                if dialogo.iscanceled():
                    logger.info('[filemoon] captcha cancelado por el usuario')
                    return None
            except Exception:
                dialogo = None

def _resuelve_pow_js(nonce, dificultad):
    """Resuelve el PoW en el WebView de Alfa Assistant. Devuelve str, o None si no se puede.

    Es la via rapida (54,73 us por intento medidos el 2026-10-16, contra 1,72 ms en Python). Si el
    asistente no esta, falla o devuelve una solucion que no pasa el hash, se devuelve None y quien
    llama cae al PoW de Python: el video se resuelve igual, solo que lento.
    """
    if dificultad <= 0:
        return '0'

    # OJO: no se llama a `is_alfa_installed()`, porque si el asistente esta cerrado intenta
    # INSTALARLO en mitad del captcha. Aqui solo se pregunta: si no contesta, se devuelve None.
    try:
        from lib import alfa_assistant
    except Exception as e:
        logger.info('[filemoon] Alfa Assistant no disponible: %s' % e)
        return None

    guion = (_JS_HASH.replace('__BASE__', json.dumps(nonce + ':'))
                     .replace('__DIF__', str(int(dificultad)))
                     .replace('__TOPE__', str(int((2 ** int(dificultad)) * 4))))

    # `timeout` son segundos y es el tope de espera. Medido: con 2 s, 3,7 s de punta a punta y el
    # servidor acepta la solucion. El segundo intento (8 s) es por si el WebView arranca en frio.
    texto = ''
    inicio = time.time()
    for espera in (2, 8):
        inicio = time.time()
        try:
            texto = alfa_assistant.get_urls_by_page_finished(
                url='https://example.com/', timeout=espera, jsCode=guion, formatJSdata=True,
                getCookies=True, removeAllCookies=True, useAdvancedWebView=True, mute=True,
                retry=False)
        except Exception as e:
            logger.error('[filemoon] el asistente fallo resolviendo el PoW: %s' % e)
            texto = ''
        if isinstance(texto, bytes):
            texto = texto.decode('utf-8', 'replace')
        if texto and isinstance(texto, str):
            break
        texto = ''

    match = re.search(r'solucion\s*=\s*(-?\d+)', texto or '')
    if not match or int(match.group(1)) < 0:
        logger.error('[filemoon] el asistente no devolvio solucion: %s' % (texto or '')[:160])
        return None

    solucion = match.group(1)
    if not _cumple_pow((nonce + ':' + solucion).encode('ascii'), dificultad):
        logger.error('[filemoon] la solucion del asistente no pasa el hash (%s)' % solucion)
        return None

    logger.info('[filemoon] PoW en el asistente: solucion %s, dificultad %s, %.1f s'
                % (solucion, dificultad, time.time() - inicio))
    return solucion


# ---------------------------------------------------------------------------
# token del captcha (cache en el directorio de datos del addon)
# ---------------------------------------------------------------------------
def _ficha():
    return os.path.join(config.get_data_path(), 'filemoon_token.json')


def _token_guardado():
    """El token vale para CUALQUIER dominio de filemoon (medido el 2026-10-12): va por IP, no por host."""
    try:
        fichero = open(_ficha(), 'r')
        datos = json.load(fichero)
        fichero.close()
    except Exception:
        return ''

    if datos.get('token') and datos.get('caduca', 0) > time.time():
        logger.info('[filemoon] token del captcha reutilizado de %s (caduca en %d s)'
                    % (datos.get('host', '?'), int(datos['caduca'] - time.time())))
        return datos['token']
    return ''


def _guarda_token(host, token, segundos):
    # 60 s de margen para no usarlo justo cuando caduca
    datos = {'token': token, 'host': host, 'caduca': time.time() + max(60, segundos - 60)}
    try:
        fichero = open(_ficha(), 'w')
        json.dump(datos, fichero)
        fichero.close()
    except Exception as e:
        logger.error('[filemoon] no se pudo guardar el token: %s' % e)


def _borra_token():
    try:
        os.remove(_ficha())
    except Exception:
        pass


# ---------------------------------------------------------------------------
# la cadena
# ---------------------------------------------------------------------------
def _pide_token(base, codigo, pagina, dialogo):
    """Pasa el captcha: pide el reto, resuelve el proof-of-work y lo verifica."""
    codigo_http, reto = _peticion('%s/api/videos/%s/embed/captcha' % (base, codigo),
                                  datos={}, cabeceras=_cabeceras(pagina))
    nonce = reto.get('pow_nonce')
    if codigo_http != 200 or not nonce:
        logger.error('[filemoon] el reto del captcha no llego (%s): %s' % (codigo_http, reto))
        return ''

    try:
        dificultad = int(reto.get('pow_difficulty') or 0)
    except Exception:
        dificultad = 0

    logger.info('[filemoon] reto captcha: dificultad=%s nonce=%s' % (dificultad, nonce))
    # primero la via rapida (el hash en JS dentro del asistente); si no, el PoW de Python
    inicio_pow = time.time()
    solucion = _resuelve_pow_js(nonce, dificultad)
    if solucion is None:
        logger.info('[filemoon] el PoW se resuelve en Python: puede tardar minutos')
        solucion = _resuelve_pow(nonce, dificultad, dialogo)
    if solucion is None:
        return ''
    logger.info('[filemoon] PoW resuelto en %.1f s (dificultad %s)'
                % (time.time() - inicio_pow, dificultad))

    codigo_http, respuesta = _peticion('%s/api/videos/%s/embed/captcha/verify' % (base, codigo),
                                       datos={'pow_token': reto.get('pow_token'),
                                              'solution': solucion},
                                       cabeceras=_cabeceras(pagina))
    if respuesta.get('status') != 'ok' or not respuesta.get('token'):
        logger.error('[filemoon] captcha sin resolver (%s): %s' % (codigo_http, respuesta))
        return ''

    segundos = respuesta.get('expires_in') or 1800
    _guarda_token(base, respuesta['token'], segundos)
    logger.info('[filemoon] captcha resuelto con la solucion %s; token valido %s s'
                % (solucion, segundos))
    return respuesta['token']


def _playback(base, codigo, pagina, token):
    """POST del playback. Devuelve el dict 'playback', o None si el token ya no vale."""
    # el servidor exige un cuerpo con "fingerprint": sin el responde 405 aunque el token sea bueno
    huella = {'token': (token or '')[:32], 'viewer_id': 'alfa', 'device_id': 'kodi',
              'confidence': 1.0}
    codigo_http, respuesta = _peticion('%s/api/videos/%s/playback' % (base, codigo),
                                       datos={'fingerprint': huella},
                                       cabeceras=_cabeceras(pagina, {'X-Captcha-Token': token}))

    if codigo_http == 428:
        logger.info('[filemoon] el token del captcha ya no vale (428)')
        return None
    if codigo_http != 200:
        logger.error('[filemoon] playback respondio %s: %s' % (codigo_http, respuesta))
        return None

    return respuesta.get('playback')


def _b64u(texto):
    texto = (texto or '').replace('-', '+').replace('_', '/')
    return base64.b64decode(texto + '=' * (-len(texto) % 4))


def _partes_de_la_clave(playback):
    """Solo dos de las key_parts son la clave: las que indica 'version' ([n, 31-n], 1-based)."""
    partes = playback.get('key_parts') or []
    try:
        version = int(str(playback.get('version')).strip())
    except Exception:
        version = 0

    if 1 <= version <= 20:
        primera, segunda = version, 31 - version
        if 1 <= primera <= len(partes) and 1 <= segunda <= len(partes):
            elegidas = [partes[primera - 1], partes[segunda - 1]]
            elegidas = [p for p in elegidas if isinstance(p, str) and p]
            if elegidas:
                return elegidas

    logger.info('[filemoon] sin "version" utilizable; se usan todas las key_parts')
    return partes


def _descifra(playback):
    """AES-256-GCM con la clave montada con las key_parts. Devuelve el dict con sources/tracks."""
    if playback.get('algorithm') != 'AES-256-GCM':
        logger.error('[filemoon] algoritmo no soportado: %s' % playback.get('algorithm'))
        return {}

    partes = _partes_de_la_clave(playback)
    clave = b''.join(_b64u(p) for p in partes)
    iv = _b64u(playback.get('iv'))
    payload = _b64u(playback.get('payload'))

    # el reproductor no hashea la clave: son los trozos pegados tal cual
    if len(clave) not in (16, 24, 32):
        candidatas = b''.join(_b64u(p) for p in partes if len(_b64u(p)) == 16)
        if len(candidatas) in (16, 24, 32):
            logger.info('[filemoon] la clave de %d bytes no vale; se usan los trozos de 16 bytes'
                        % len(clave))
            clave = candidatas
        else:
            logger.error('[filemoon] la clave no tiene un tamaño AES valido (%d bytes)' % len(clave))
            return {}

    claro = None
    if _have_cryptography and AESGCM is not None:
        try:
            claro = AESGCM(clave).decrypt(iv, payload, None)
        except Exception as e:
            logger.error('[filemoon] AESGCM (cryptography) fallo: %s' % e)
    if not claro and _have_pycrypto and PyCryptoAES is not None:
        try:
            cipher = PyCryptoAES.new(clave, PyCryptoAES.MODE_GCM, nonce=iv)
            claro = cipher.decrypt_and_verify(payload[:-16], payload[-16:])
        except Exception as e:
            logger.error('[filemoon] AES-GCM (pycryptodome) fallo: %s' % e)
    if not claro:
        logger.error('[filemoon] no hay forma de descifrar el playback (¿cryptography/pycryptodome?)')
        return {}

    try:
        return json.loads(claro.decode('utf-8', 'replace'))
    except Exception as e:
        logger.error('[filemoon] el playback descifrado no es JSON: %s' % e)
        return {}


# ---------------------------------------------------------------------------
# CDN cortado por SNI: se pide a la IP y el propio CDN escribe la IP en sus listas
#
# El master y la variante se piden con la IP en la url (SNI = IP, que la operadora no filtra).
# El CDN devuelve las url de dentro con el MISMO host que se le pidio, asi que la variante y
# los segmentos salen ya con la IP y no hay que reescribir ni servir nada en local.
# inputstream.adaptive va con ssl_verify_peer=false (lo pone Alfa), asi que el certificado
# (que es de *.r66nv9ed.com) no estorba.
# ---------------------------------------------------------------------------
_CACHE_SNI = {}
_CACHE_IP = {}


def _host_de(url):
    return (urlparse.urlparse(url).netloc or '').split(':')[0]


def _es_cdn(url):
    host = _host_de(url)
    return '-sprintcdn.' in host or host.startswith('sprintcdn.')


def _sni_cortado(host):
    """¿La operadora corta el TLS cuando el SNI es ese nombre? Se pregunta una vez por host."""
    if host in _CACHE_SNI:
        return _CACHE_SNI[host]
    cortado = False
    try:
        contexto = ssl.create_default_context()
        contexto.check_hostname = False
        contexto.verify_mode = ssl.CERT_NONE
        conexion = socket.create_connection((host, 443), timeout=4)
        try:
            contexto.wrap_socket(conexion, server_hostname=host).close()
        finally:
            try:
                conexion.close()
            except Exception:
                pass
    except ssl.SSLError:
        cortado = True
    except OSError as e:
        # 10054 = el DPI corta la conexion al ver el nombre; timeouts y DNS no cuentan
        cortado = getattr(e, 'winerror', None) == 10054
    except Exception:
        cortado = False
    _CACHE_SNI[host] = cortado
    return cortado


def _ip_de(host):
    """Primera IP del host que acepta TCP en el 443 (el CDN tiene varias y no todas van igual)."""
    if host in _CACHE_IP:
        return _CACHE_IP[host]
    ip = ''
    try:
        destinos = socket.getaddrinfo(host, 443, socket.AF_INET)
    except Exception:
        destinos = []
    for destino in destinos:
        candidata = destino[4][0]
        try:
            socket.create_connection((candidata, 443), timeout=4).close()
            ip = candidata
            break
        except Exception:
            continue
    _CACHE_IP[host] = ip
    return ip


def _a_ip(url):
    """https://edge2-waw-sprintcdn.x/path -> https://185.248.171.170/path"""
    host = _host_de(url)
    if not host or '://%s' % host not in url:
        return url
    ip = _ip_de(host)
    return url.replace('://%s' % host, '://%s' % ip, 1) if ip else url

# ---------------------------------------------------------------------------
# interfaz de Alfa
# ---------------------------------------------------------------------------
def test_video_exists(page_url):
    logger.info("(page_url='%s')" % page_url)

    url, _ = _partir(page_url)
    base, codigo = _base(url), _codigo(url)
    if not base or not codigo:
        return False, "[filemoon] El enlace no es correcto"

    codigo_http = 0
    for candidata in _bases(base):
        codigo_http, respuesta = _peticion('%s/api/videos/%s/details' % (candidata, codigo),
                                           cabeceras=_cabeceras(url))
        if _sirve(codigo_http, respuesta):
            break
        codigo_http = 0

    if codigo_http == 404:
        return False, "[filemoon] El video no existe o ha sido borrado"
    if codigo_http != 200:
        return False, "[filemoon] El servidor respondio %s" % codigo_http

    return True, ""


def get_video_url(page_url, premium=False, user="", password="", video_password=""):
    logger.info("url=" + page_url)
    global response

    video_urls = []
    url, _ = _partir(page_url)
    base, codigo = _base(url), _codigo(url)
    if not base or not codigo:
        return video_urls

    if not (_have_cryptography or _have_pycrypto):
        logger.error('[filemoon] no hay libreria AES disponible')
        return video_urls

    # ¿este video pide captcha? (si no lo pide, nos ahorramos el proof-of-work). De paso se busca un
    # dominio que conteste: el del enlace puede haber caducado (filemooon.link ya no existe).
    for candidata in _bases(base):
        codigo_http, ajustes = _peticion('%s/api/videos/%s/settings' % (candidata, codigo),
                                         cabeceras=_cabeceras(url))
        if _sirve(codigo_http, ajustes):
            if candidata != base:
                logger.info('[filemoon] %s no contesta; se usa %s' % (base, candidata))
            base = candidata
            break
    else:
        logger.error('[filemoon] ningun dominio de Byse contesta (%s)' % page_url)
        return video_urls

    pide_captcha = ajustes.get('captcha_required', True) is not False

    token = _token_guardado() if pide_captcha else ''

    if pide_captcha and not token:
        logger.info('[filemoon] hay que resolver el captcha (proof-of-work)')
        dialogo = None
        try:
            from platformcode import platformtools
            dialogo = platformtools.dialog_progress(
                'Filemoon', 'Resolviendo el captcha del reproductor...\n'
                            'Puede tardar varios minutos. Se hace UNA vez cada 30 minutos.')
        except Exception:
            pass
        token = _pide_token(base, codigo, url, dialogo)
        _cierra(dialogo)
        if not token:
            return video_urls

    playback = _playback(base, codigo, url, token)
    if playback is None and pide_captcha:
        # token caducado o rechazado: se pide otro y se reintenta una sola vez
        _borra_token()
        dialogo = None
        try:
            from platformcode import platformtools
            dialogo = platformtools.dialog_progress(
                'Filemoon', 'El captcha caduco; se resuelve otra vez...\n'
                            'Puede tardar varios minutos. Se hace UNA vez cada 30 minutos.')
        except Exception:
            pass
        token = _pide_token(base, codigo, url, dialogo)
        _cierra(dialogo)
        if not token:
            return video_urls
        playback = _playback(base, codigo, url, token)

    if not playback:
        logger.error('[filemoon] sin playback para %s' % page_url)
        return video_urls

    datos = _descifra(playback)
    fuentes = datos.get('sources') or []
    logger.info('[filemoon] fuentes descifradas: %d' % len(fuentes))

    # MEDIDO el 2026-10-13 (con WARP): el CDN sirve el master, las variantes y los segmentos
    # (200, #EXTM3U y video/MP2T) con el User-Agent de Kodi y SIN ninguna cabecera. Por eso el
    # enlace va pelado: menos piezas que puedan fallar. Alfa ya usa inputstream.adaptive porque
    # el json de este conector trae force_inputstream: adaptive y la url acaba en .m3u8.
    vistas = []
    for fuente in fuentes:
        enlace = (fuente.get('url') or '').strip()
        if not enlace or enlace in vistas:
            continue
        vistas.append(enlace)
        etiqueta = (fuente.get('label') or fuente.get('quality') or '').strip()
        titulo = '[filemoon] %s' % etiqueta if etiqueta else '[filemoon]'

        # Operadora que corta el handshake por SNI: el video se pide al proxy local, que habla
        # con el CDN por TLS usando la IP y le sirve a Kodi todo por http://127.0.0.1 (sin
        # certificado de por medio). Sin proxy, se intenta al menos la IP.
        if _es_cdn(enlace) and _sni_cortado(_host_de(enlace)):
            proxytools.DIRECT_IP_SNI_HOST_PATTERNS = ('-sprintcdn.', 'sprintcdn.')
            proxy__ = response.proxy__.rstrip('|').replace('|retry', '').rstrip('|').split('|')[-1]
            if proxy__: proxy__ = ('|%s' % proxy__) if 'socks5' in proxy__ else ''
            por_proxy = proxytools.loop_up_proxy(enlace, 'DirectIP%s' % proxy__)
            if por_proxy != enlace:
                if response.proxy__:
                    response.proxy__ = ''
                logger.info('[filemoon] SNI bloqueado: el video se sirve por el proxy local')
                video_urls.append([titulo, por_proxy])
                continue
            logger.error('[filemoon] SNI bloqueado y sin proxy local (¿servicio de Alfa parado?)')

        video_urls.append([titulo, enlace])

    return video_urls
