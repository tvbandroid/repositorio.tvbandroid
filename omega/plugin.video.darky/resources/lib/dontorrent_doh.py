# -*- coding: utf-8 -*-
"""Resolvedor DNS-over-HTTPS reforzado para el proveedor DonTorrent de DARKY.

Mantiene la API resolve(host) -> IPv4/None utilizada por dontorrent.py.
Usa varios resolvers públicos por IP (Cloudflare, Quad9 y Google), con SNI TLS
explícito, siguiendo el transporte de red de MejorWolf. No incluye interfaz,
proxies ni lógica externa de reproducción.
"""
import ipaddress
import json
import time
import urllib.parse

try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:
    urllib3 = None

_CACHE = {}
_TTL = 300
# (IP del resolver, puerto, ruta DoH, nombre TLS/Host)
_ENDPOINTS = (
    ('1.1.1.1', 443, '/dns-query', 'cloudflare-dns.com'),
    ('1.0.0.1', 443, '/dns-query', 'cloudflare-dns.com'),
    ('9.9.9.9', 5053, '/dns-query', 'dns.quad9.net'),
    ('8.8.8.8', 443, '/resolve', 'dns.google'),
    ('8.8.4.4', 443, '/resolve', 'dns.google'),
)
_HEADERS = {
    'accept': 'application/dns-json',
    'user-agent': 'Mozilla/5.0 (compatible; DARKY/4.1.7)',
}


def _query_endpoint(ip, port, path, sni, host, timeout=4):
    if urllib3 is None:
        return []
    pool = None
    try:
        pool = urllib3.HTTPSConnectionPool(
            ip, port=port, cert_reqs='CERT_NONE', assert_hostname=False,
            server_hostname=sni,
        )
        query = urllib.parse.urlencode({'name': host, 'type': 'A'})
        response = pool.request(
            'GET', '%s?%s' % (path, query),
            headers={'Host': sni, **_HEADERS}, timeout=timeout,
            retries=False,
        )
        if response.status != 200:
            return []
        data = json.loads(response.data.decode('utf-8', 'replace'))
        values = []
        for answer in (data.get('Answer') or []):
            if answer.get('type') != 1 or not answer.get('data'):
                continue
            candidate = str(answer.get('data')).strip()
            try:
                if ipaddress.ip_address(candidate).version == 4:
                    values.append(candidate)
            except ValueError:
                continue
        return values
    except Exception:
        return []
    finally:
        if pool is not None:
            try:
                pool.close()
            except Exception:
                pass


def resolve(host):
    """Devuelve una IPv4 resuelta por DoH, o None cuando no está disponible."""
    host = str(host or '').strip().lower().rstrip('.')
    if not host:
        return None
    now = time.time()
    cached = _CACHE.get(host)
    if cached and cached[0] > now:
        return cached[1]
    for ip, port, path, sni in _ENDPOINTS:
        values = _query_endpoint(ip, port, path, sni, host)
        if values:
            _CACHE[host] = (now + _TTL, values[0])
            return values[0]
    return None
