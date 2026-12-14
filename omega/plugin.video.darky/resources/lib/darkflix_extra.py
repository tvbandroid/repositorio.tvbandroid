# -*- coding: utf-8 -*-
"""Fuentes adicionales DARKFLIX adaptadas desde plugin.video.darkflix.

Integra PelisflixHD, SeriesFlix, Dondever y PelisGO. Cada servidor conserva
una identidad independiente: resolver uno no invalida los restantes.
"""
import base64
import difflib
import html
import json
import re
import unicodedata
import urllib.parse
import time

from resources.lib import darkflix_network as network

PELISFLIX = 'https://pelisflixhd.win'
SERIESFLIX = 'https://seriesflixhd.lol'
DONDEVER = 'https://dondever.net'
PELISGO = 'https://pelisgo.online'


def _headers(referer):
    return {
        'User-Agent': network.UA,
        'Referer': referer,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
    }


def _get(url, referer=None, timeout=4, data=None, api=False, extra_headers=None):
    ref = referer or url
    headers = _headers(ref)
    if api:
        headers.update({'Accept': 'application/json, text/plain, */*',
                        'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
                        'Sec-Fetch-Site': 'same-origin',
                        'X-Requested-With': 'XMLHttpRequest'})
    if extra_headers:
        headers.update(extra_headers)
    page, _ = network.fetch_html(url, referer=ref, timeout=timeout,
                                 data=data, headers_dict=headers)
    if not page:
        raise network.ServidorNoDisponible('La fuente no respondió: ' +
                                           (urllib.parse.urlsplit(url).hostname or 'desconocida'))
    return page


def _text(value):
    return html.unescape(re.sub(r'<[^>]+>', ' ', value or '')).strip()


def _norm(value):
    value = unicodedata.normalize('NFKD', str(value or '').casefold())
    return ''.join(ch for ch in value if not unicodedata.combining(ch))


def _is_castellano(value):
    """Acepta solo etiquetas inequívocas de castellano de España."""
    raw = _norm(_text(str(value or ''))).replace('_', '-').replace(' ', '-')
    if any(mark in raw for mark in ('latino', 'latam', 'latinoamerica', 'subtit', 'sub-es', 'original')):
        return False
    if any(mark in raw for mark in ('castellano', 'castilian', 'españa', 'espana', 'spain',
                                    'spanish-spain', 'espanol-de-espana', 'es-es')):
        return True
    # Algunos de estos reproductores usan ESP como etiqueta independiente.
    return bool(re.search(r'(^|[-\[\]()])esp($|[-\[\]()])', raw))


def _slug(value):
    value = re.sub(r'https?://[^/]+', '', str(value or ''))
    value = re.sub(r'^(?:serie|series|pelicula|movies|ver-pelicula|ver-serie|capitulo)/', '', value.strip('/'))
    value = _norm(value)
    return re.sub(r'[^a-z0-9]+', '-', value).strip('-')


def _score(target, candidate, year=None):
    left, right = _slug(target), _slug(candidate)
    if not left or not right:
        return 0.0
    years_left = set(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', left))
    years_right = set(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', right))
    if year:
        years_left.add(str(year))
    if years_left and years_right and not years_left.intersection(years_right):
        return 0.0
    if left == right:
        return 2.0
    ltok = [x for x in left.split('-') if x and not (x.isdigit() and len(x) == 4)]
    rtok = [x for x in right.split('-') if x and not (x.isdigit() and len(x) == 4)]
    if not ltok or not rtok:
        return 0.0
    common = set(ltok).intersection(rtok)
    if not common:
        return 0.0
    extras = set(rtok) - set(ltok)
    benign = {'us', 'uk', 'online', 'latino', 'castellano', 'sub', 'hd', 'fhd', 'tv',
              'serie', 'capitulo', 'pelicula', 'esp', 'cast'}
    if extras - benign:
        return 0.0
    recall = len(common) / float(len(ltok))
    precision = len(common) / float(len(rtok))
    score = 0.7 * recall + 0.3 * precision
    if years_left.intersection(years_right):
        score = min(1.0, score + 0.2)
    return max(score, difflib.SequenceMatcher(None, left, right).ratio() * 0.85)


def _titles(info):
    values = []
    for key in ('title', 'name', 'original_title', 'original_name', 'en_title',
                'es_title', 'english_title', 'spanish_title', 'serie_title'):
        value = info.get(key) if isinstance(info, dict) else None
        if isinstance(value, str):
            value = re.sub(r'^T\d+:E\d+\s*-\s*', '', value).strip()
            value = re.sub(r'\s*\(\d{4}\)$', '', value).strip()
            if value and value not in values:
                values.append(value)
    return values[:4]


def _queries(info):
    out = []
    for title in _titles(info):
        if title not in out:
            out.append(title)
    return out[:2]


def _year(info):
    value = str((info or {}).get('year') or '').strip()
    if re.fullmatch(r'\d{4}', value):
        return value
    for title in _titles(info):
        match = re.search(r'\b(19|20)\d{2}\b', title)
        if match:
            return match.group(0)
    return None


def _best(candidates, info, min_score=0.80):
    titles = _titles(info)
    year = _year(info)
    ranked = []
    for candidate in candidates:
        title = candidate.get('title') or ''
        score = max((_score(value, title, year) for value in titles), default=0.0)
        if score >= min_score:
            ranked.append((score, candidate))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [candidate for _, candidate in ranked[:2]]


def _virtual(kind, **params):
    return 'darkflix://' + kind + '?' + urllib.parse.urlencode(params)


def _direct_virtual(url, referer):
    encoded = base64.urlsafe_b64encode(url.encode('utf-8')).decode('ascii').rstrip('=')
    return _virtual('direct', u=encoded, r=referer)


def _decode_url(value, base):
    value = html.unescape(value or '').strip()
    if value.startswith('//'):
        value = 'https:' + value
    if value.startswith(('http://', 'https://')):
        parsed = urllib.parse.urlsplit(value)
        if parsed.path.startswith('/iframe/') or 'watch/' in parsed.path:
            nested = urllib.parse.parse_qs(parsed.query).get('url', [''])[0]
            if nested.startswith(('http://', 'https://')):
                value = nested
        return value
    return urllib.parse.urljoin(base, value) if value else ''


def _language_quality(label):
    text = _text(label)
    # Los nombres de reproductor también pueden incluir la resolución.
    quality = ''
    match = re.search(r'(?i)\b(?:2160p|1440p|1080p|1080i|720p|576p|540p|480p|360p)\b', text)
    if match:
        quality = match.group(0).lower()
    return text, quality


def _scrape_lolplus(provider, info, season=None, episode=None):
    is_series = provider == 'seriesflix'
    if is_series != (season is not None and episode is not None):
        return []
    base = SERIESFLIX if is_series else PELISFLIX
    candidates = {}
    for query in _queries(info):
        path = '/?s=' + urllib.parse.quote(query)
        try:
            page = _get(base + path, base + '/', timeout=3.5)
        except Exception:
            continue
        if is_series:
            blocks = re.findall(r'<article\b[^>]*class=["\'][^"\']*TPost[^"\']*["\'].*?</article>',
                                page, re.I | re.S)
            for block in blocks:
                match = re.search(r'href=["\'](?:https?://[^/]+)?(/serie/[^/"\']+)/?', block, re.I)
                if match:
                    slug = match.group(1).rstrip('/').split('/')[-1]
                    candidates[slug] = max(candidates.get(slug, 0),
                        max((_score(t, slug, _year(info)) for t in _titles(info)), default=0))
        else:
            links = re.findall(r'<a\b[^>]*href=["\'](?:https?://[^/]+)?(/pelicula/[^/"\']+)/?', page, re.I)
            for link in links:
                slug = link.rstrip('/').split('/')[-1]
                candidates[slug] = max(candidates.get(slug, 0),
                    max((_score(t, slug, _year(info)) for t in _titles(info)), default=0))
        if candidates:
            break
    matched = [slug for slug, score in sorted(candidates.items(), key=lambda pair: pair[1], reverse=True)
               if score >= 0.80][:2]
    result = []
    for slug in matched:
        if is_series:
            detail_url = base + '/episodio/{}-{}x{}/'.format(slug, int(season), int(episode))
        else:
            detail_url = base + '/pelicula/{}/'.format(slug)
        try:
            page = _get(detail_url, base + '/', timeout=3.5)
        except Exception:
            continue
        if is_series:
            blocks = re.findall(r'<div\b(?=[^>]*\bdata-url=)(?=[^>]*\bButton\s+sgty\b)[^>]*>(.*?)</div>',
                                page, re.I | re.S)
            tokens = re.findall(r'<div\b(?=[^>]*\bdata-url=)(?=[^>]*\bButton\s+sgty\b)[^>]*\bdata-url=["\']([^"\']+)',
                                page, re.I | re.S)
            pairs = list(zip(tokens, blocks))
        else:
            pairs = re.findall(r'<li\b[^>]*\bdata-server=["\']([^"\']+)["\'][^>]*>(.*?)</li>',
                               page, re.I | re.S)
        for token, label_html in pairs:
            try:
                decoded = base64.b64decode(token + '=' * (-len(token) % 4)).decode('utf-8', 'replace')
                nested = urllib.parse.parse_qs(urllib.parse.urlsplit(decoded).query).get('url', [''])[0]
                target = _decode_url(nested or decoded, base)
                label, quality = _language_quality(label_html)
                if not target or urllib.parse.urlsplit(target).scheme not in ('http', 'https'):
                    continue
                if not _is_castellano(label):
                    continue
                host = (urllib.parse.urlsplit(target).hostname or '').lower()
                player_name = 'VOE' if 'voe' in host else ('Nupload' if 'nupload' in host or 'nuupload' in host else provider)
                result.append({'nombre': '{} {} Castellano'.format(provider.upper(), player_name),
                               'url': _direct_virtual(target, detail_url), 'source': 'vaqueri',
                               'idioma': 'Castellano', 'calidad': quality or 'Sin verificar',
                               'origin_url': target})
            except Exception:
                continue
        if result:
            break
    return result


def pelisflixhd(info, season=None, episode=None):
    return _scrape_lolplus('pelisflixhd', info, season, episode)


def seriesflix(info, season=None, episode=None):
    return _scrape_lolplus('seriesflix', info, season, episode)


def _dondever_cards(page):
    cards = re.findall(r'<article\b[^>]*\bnt-card\b[^>]*>(.*?)</article>', page, re.I | re.S)
    found = []
    for card in cards:
        link = re.search(r'href=["\'](https?://[^"\']+/(?:movies|tvshows)/[^"\']+)["\']', card, re.I)
        title_match = re.search(r'<h3\b[^>]*>\s*<a[^>]*>(.*?)</a>', card, re.I | re.S)
        if not link or not title_match:
            continue
        url = html.unescape(link.group(1))
        title = _text(title_match.group(1))
        year = re.search(r'\b(?:19|20)\d{2}\b', card)
        found.append({'url': url, 'title': title, 'year': year.group(0) if year else ''})
    return found


def _dondever_episode_url(series_url, season, episode):
    page = _get(series_url, DONDEVER + '/', timeout=3.5)
    for target, s_num, e_num in re.findall(
            r'href=["\'](https?://dondever\.net/episodes/[^"\']+?-(\d+)x(\d+)/)["\']', page, re.I):
        if int(s_num) == int(season) and int(e_num) == int(episode):
            return html.unescape(target)
    return None


def _dondever_servers(detail_url):
    page = _get(detail_url, DONDEVER + '/', timeout=3.5)
    match = re.search(r'<script\b[^>]*data-nt-sources[^>]*>(.*?)</script>', page, re.I | re.S)
    if not match:
        return []
    data = json.loads(html.unescape(match.group(1)))
    post = data.get('post')
    if not isinstance(post, int) or post <= 0:
        return []
    result = []
    for group in data.get('groups') or []:
        if not isinstance(group, dict):
            continue
        language = group.get('label') or group.get('code') or ''
        if not _is_castellano(language):
            continue
        for option in group.get('servers') or []:
            if not isinstance(option, dict) or not isinstance(option.get('index'), int):
                continue
            name = option.get('name') or 'Servidor'
            result.append({'nombre': 'Dondever ' + str(name),
                           'url': _virtual('dondever', post=post, index=option['index'],
                                           referer=detail_url),
                           'source': 'vaqueri', 'idioma': 'Castellano',
                           'calidad': 'Sin verificar', 'origin_url': detail_url})
    return result


def dondever(info, season=None, episode=None):
    result = []
    for query in _queries(info):
        try:
            page = _get(DONDEVER + '/?' + urllib.parse.urlencode({'s': query}), DONDEVER + '/', timeout=3.5)
        except Exception:
            continue
        candidates = _best(_dondever_cards(page), info)
        for card in candidates:
            detail = card['url']
            if season is not None and episode is not None:
                try:
                    detail = _dondever_episode_url(detail, season, episode)
                except Exception:
                    detail = None
                if not detail:
                    continue
            try:
                result.extend(_dondever_servers(detail))
            except Exception:
                continue
        if result:
            break
    return result


def _pelisgo_cards(page):
    found = {}
    pattern = r'<a\b[^>]*href=["\'](/(?:movies|series)/[^"\']+)["\'][^>]*>(.*?)</a>'
    for path, body in re.findall(pattern, page, re.I | re.S):
        image = re.search(r'<img\b[^>]*\balt=["\']([^"\']+)', body, re.I)
        title = _text(image.group(1)) if image else ''
        if title:
            year = re.search(r'\b(?:19|20)\d{2}\b', _text(body))
            url = urllib.parse.urljoin(PELISGO, path)
            found[url] = {'url': url, 'title': title, 'year': year.group(0) if year else ''}
    return list(found.values())


def _pelisgo_episode_id(page, season, episode):
    marker = r'\"seasons\":'
    start = page.find(marker)
    if start < 0:
        marker = '"seasons":'
        start = page.find(marker)
    if start < 0:
        return None
    raw = page[start + len(marker):].replace(r'\"', '"').replace(r'\\', '\\')
    try:
        seasons, _ = json.JSONDecoder().raw_decode(raw)
    except (ValueError, TypeError):
        return None
    for season_data in seasons if isinstance(seasons, list) else []:
        if not isinstance(season_data, dict) or season_data.get('number') != int(season):
            continue
        for entry in season_data.get('episodes') or []:
            if isinstance(entry, dict) and entry.get('number') == int(episode) and isinstance(entry.get('id'), str):
                return entry['id']
    return None


def _pelisgo_links(content_id, referer, episode=False):
    headers = {'User-Agent': network.UA, 'Accept': 'application/json, text/plain, */*',
               'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8', 'Origin': PELISGO,
               'Referer': referer, 'Content-Type': 'application/json',
               'X-Requested-With': 'XMLHttpRequest'}
    sync, _ = network.fetch_html(PELISGO + '/api/session/sync', referer=referer,
                                 timeout=3.5, data=b'', headers_dict=headers)
    try:
        sid = json.loads(sync).get('sid')
    except (TypeError, ValueError, AttributeError):
        sid = None
    if not isinstance(sid, str) or not sid:
        return []
    headers.pop('Content-Type', None)
    headers['x-session-id'] = sid
    path = '/api/series/episode/' if episode else '/api/movies/'
    payload, _ = network.fetch_html(PELISGO + path + content_id + '/stream', referer=referer,
                                    timeout=3.5, headers_dict=headers)
    try:
        data = json.loads(payload)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, dict) or not isinstance(data.get('links'), list):
        return []
    return [link for link in data['links'] if isinstance(link, dict)]


def pelisgo(info, season=None, episode=None):
    result = []
    for query in _queries(info):
        try:
            page = _get(PELISGO + '/search?' + urllib.parse.urlencode({'q': query}), PELISGO + '/', timeout=3.5)
        except Exception:
            continue
        for card in _best(_pelisgo_cards(page), info):
            referer = card['url']
            is_episode = season is not None and episode is not None
            try:
                detail_page = _get(referer, PELISGO + '/', timeout=3.5)
                if is_episode:
                    content_id = _pelisgo_episode_id(detail_page, season, episode)
                    if not content_id:
                        continue
                    is_episode = True
                else:
                    match = re.search(r'\\"contentId\\":\\"([a-z0-9]+)\\"', detail_page, re.I)
                    if not match:
                        match = re.search(r'"contentId"\s*:\s*"([a-z0-9]+)"', detail_page, re.I)
                    content_id = match.group(1) if match else None
                    if not content_id:
                        continue
                links = _pelisgo_links(content_id, referer, episode=is_episode)
            except Exception:
                continue
            for link in links:
                language = link.get('language') or ''
                link_id = link.get('id')
                target = link.get('url')
                if not _is_castellano(language) or not isinstance(link_id, str) or not link_id:
                    continue
                if not isinstance(target, str) or urllib.parse.urlsplit(target).scheme not in ('http', 'https'):
                    continue
                name = link.get('server') or link.get('name') or 'Servidor'
                result.append({'nombre': 'PelisGO ' + str(name),
                               'url': _virtual('pelisgo', ident=content_id, link=link_id,
                                               referer=referer, episode='1' if is_episode else '0'),
                               'source': 'vaqueri', 'idioma': 'Castellano',
                               'calidad': 'Sin verificar', 'origin_url': target})
        if result:
            break
    return result


def _proxy_resolved_hls(stream, fallback_headers=None):
    """Devuelve el HLS remoto con sus cabeceras; Kodi lo reproduce con Adaptive.

    Solo se conserva una URL local cuando otro resolvedor ya tuvo que transformar
    un formato especial (por ejemplo, segmentos PNG+TS). Los HLS normales no
    pasan por el proxy local, para que InputStream Adaptive pueda solicitar
    segmentos y rangos directamente al CDN al avanzar o reanudar.
    """
    if not isinstance(stream, str) or not stream:
        return stream
    raw_url, separator, options = stream.partition('|')
    if raw_url.startswith(('http://127.0.0.1:', 'https://127.0.0.1:')):
        return stream
    parsed = urllib.parse.urlsplit(raw_url)
    lower = urllib.parse.unquote(raw_url).lower()
    path = (parsed.path or '').lower()
    is_hls = (path.endswith(('.m3u8', '.m3u')) or '.m3u8' in lower or
              '/engine/hls' in path or '/hls/' in path or '/manifest' in path)
    if not is_hls:
        return stream
    headers = dict(fallback_headers or {})
    if separator:
        headers.update(dict(urllib.parse.parse_qsl(options, keep_blank_values=True)))
    if not any(str(key).lower() == 'user-agent' for key in headers):
        headers['User-Agent'] = network.UA
    return network.url_con_cabeceras(raw_url, headers)


def search_all(info, season=None, episode=None, deadline=None, on_result=None):
    """Lanza los cuatro sitios en paralelo; notifica también los resultados tardíos."""
    from concurrent.futures import ThreadPoolExecutor, wait, ALL_COMPLETED
    funcs = [pelisflixhd, seriesflix, dondever, pelisgo]
    results = []
    pool = ThreadPoolExecutor(max_workers=4)
    def run(fn):
        with network.presupuesto_sondeo(deadline, None, max_request=3.5):
            return fn(info, season, episode)
    futures = [pool.submit(run, fn) for fn in funcs]
    if callable(on_result):
        def _notify_late(future):
            try:
                partial = future.result() or []
                if partial:
                    on_result(partial)
            except Exception:
                pass
        for future in futures:
            future.add_done_callback(_notify_late)
    try:
        remaining = max(0.0, deadline - time.monotonic()) if deadline is not None else None
        done, pending = wait(futures, timeout=remaining, return_when=ALL_COMPLETED)
        for future in pending:
            future.cancel()
        for future in done:
            try:
                results.extend(future.result() or [])
            except Exception as exc:
                network.log_resolver('DARKFLIX fuente adicional: ' + type(exc).__name__)
    finally:
        pool.shutdown(wait=False)
    return results


def resolve(url):
    """Resuelve un elemento de forma aislada y refresca los enlaces dinámicos."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'darkflix':
        raise network.ServidorNoDisponible('DARKFLIX: enlace virtual inválido.')
    params = urllib.parse.parse_qs(parsed.query)
    if parsed.netloc == 'direct':
        encoded = params.get('u', [''])[0]
        target = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8')
        # _direct_virtual() guarda el referer original en el parámetro r.
        # Sin esta asignación, el retorno común de abajo lanzaba:
        # UnboundLocalError: local variable 'referer' referenced before assignment.
        referer = params.get('r', [''])[0] or target
    elif parsed.netloc == 'dondever':
        referer = params.get('referer', [''])[0]
        post, index = params.get('post', [''])[0], params.get('index', [''])[0]
        if urllib.parse.urlsplit(referer).hostname not in ('dondever.net', 'www.dondever.net') or not post.isdigit() or not index.isdigit():
            raise network.ServidorNoDisponible('Dondever: servidor inválido.')
        api = DONDEVER + '/wp-json/nt/v1/marco?' + urllib.parse.urlencode({'post': post, 'index': index})
        data = json.loads(_get(api, referer, timeout=8, api=True))
        target = data.get('iframe') if data.get('ok') else None
    elif parsed.netloc == 'pelisgo':
        referer = params.get('referer', [''])[0]
        ident = params.get('ident', [''])[0]
        link_id = params.get('link', [''])[0]
        is_episode = params.get('episode', ['0'])[0] == '1'
        host = urllib.parse.urlsplit(referer).hostname
        if host not in ('pelisgo.online', 'www.pelisgo.online') or not ident or not link_id:
            raise network.ServidorNoDisponible('PelisGO: servidor inválido.')
        links = _pelisgo_links(ident, referer, episode=is_episode)
        match = next((entry for entry in links if entry.get('id') == link_id), None)
        target = match.get('url') if match else None
        if not target:
            raise network.ServidorNoDisponible('PelisGO ya no entregó este servidor.')
        host = (urllib.parse.urlsplit(target).hostname or '').lower()
        if host.endswith('.tnmr.org') and urllib.parse.urlsplit(target).path.lower().endswith('.m3u8'):
            headers = {'User-Agent': network.UA, 'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8',
                       'Origin': PELISGO, 'Referer': PELISGO + '/'}
            from resources.lib import darkflix_resolvers as resolvers
            resolved = resolvers.seleccionar_variante_optima(
                network.url_con_cabeceras(target, headers), conservar_master=True)
            return _proxy_resolved_hls(resolved, headers)
    else:
        raise network.ServidorNoDisponible('DARKFLIX: proveedor desconocido.')
    if not isinstance(target, str) or urllib.parse.urlsplit(target).scheme not in ('http', 'https'):
        raise network.ServidorNoDisponible('DARKFLIX: el proveedor no entregó un enlace válido.')
    from resources.lib import darkflix_resolvers as resolvers
    stream = resolvers.resolver_enlace_directo(target)
    if not stream:
        raise network.ServidorNoDisponible('DARKFLIX: el reproductor no entregó un vídeo reproducible.')
    # Algunos iframes devuelven un HLS desde un CDN distinto al host del iframe.
    # Detectarlo después del resolvedor evita que ese master salga directo a Kodi.
    return _proxy_resolved_hls(stream, _headers(referer))
