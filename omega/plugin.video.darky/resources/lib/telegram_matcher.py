# -*- coding: utf-8 -*-
"""Matcher inspirado en DARKY TelegramSearchMatcher, adaptado a Python/Kodi.
Acepta separadores variables, títulos pegados y formatos S01E03 / S1E3 / 1x03 / 1x3.
"""
import re, unicodedata

VIDEO_EXT=re.compile(r"\.(?:mkv|mp4|avi|mov|wmv|m4v|ts|m2ts|webm|mpg|mpeg|flv|3gp)(?=$|[\s?#])", re.I)
YEAR_RE=re.compile(r"\b(19|20)\d{2}\b")
# Los límites de palabra (\b) no reconocen bien los nombres habituales
# con guiones bajos: "Serie_2x05_1080p" o "Serie_S02E05_Castellano".
# Usamos límites alfanuméricos para admitir punto, guion y guion bajo como
# separadores, sin confundir resoluciones como 1920x1080 con episodios.
SE_RE=re.compile(
    r"(?<![A-Za-z0-9])(?:s|season)[\s._-]*0*(\d{1,2})"
    r"[\s._-]*(?:e|ep|episode)[\s._-]*0*(\d{1,4})(?!\d)", re.I)
X_RE=re.compile(
    r"(?<![A-Za-z0-9])0*(\d{1,2})[\s._-]*x[\s._-]*0*(\d{1,4})(?!\d)", re.I)


def norm(s):
    s=unicodedata.normalize("NFKD", s or "")
    s="".join(c for c in s if not unicodedata.combining(c))
    s=VIDEO_EXT.sub("",s)
    s=s.lower()
    s=re.sub(r"[._\-\[\](){}'!,?:+&]", " ", s)
    s=re.sub(r"\s+", " ", s).strip()
    return s


def compact(s):
    return re.sub(r"[^a-z0-9]+", "", norm(s))


def extract_se(text):
    raw=text or ""
    m=SE_RE.search(raw) or X_RE.search(raw)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def title_match(text, candidates):
    """Match the complete normalized title as a sequence of whole words.

    Dots, spaces, underscores and hyphens are equivalent separators, so
    Big.Bang.Theory and Big Bang Theory match identically.  Episode markers
    and release tags may appear before or after the title, but a partial word
    or a merely concatenated substring must not satisfy the title check.
    """
    n=norm(text)
    padded=" " + n + " "
    for t in candidates:
        if not t:
            continue
        nt=norm(t)
        if nt and (" " + nt + " ") in padded:
            return True
    return False


def _episode_tokens(text):
    """Return unique explicit season/episode tokens found in text."""
    raw=text or ""
    out=[]
    for m in SE_RE.finditer(raw):
        out.append((int(m.group(1)), int(m.group(2))))
    for m in X_RE.finditer(raw):
        out.append((int(m.group(1)), int(m.group(2))))
    # A filename may repeat the same marker in its title and release tag.
    # A duplicate is not a multi-episode pack; two different markers sí lo son.
    return list(dict.fromkeys(out))


def _has_whole_season_marker(text, season):
    """Detect season-only names such as S01, Season 1 or Temporada 1."""
    raw=text or ""
    n=int(season)
    episode_follows = r"(?![\s._-]*(?:e|ep|episode|cap[ií]tulo))"
    patterns=(
        r"(?<![A-Za-z0-9])s[\s._-]*0*%d(?!\d)" % n + episode_follows,
        r"(?<![A-Za-z0-9])season[\s._-]*0*%d(?!\d)" % n + episode_follows,
        r"(?<![A-Za-z0-9])temporada[\s._-]*0*%d(?!\d)" % n + episode_follows,
    )
    return any(re.search(p, raw, re.I) for p in patterns)


def _episode_is_exact(text, season, episode):
    """Require the requested episode in SxxEyy or xxxyy (2x05) form."""
    raw=text or ""
    wanted=(int(season), int(episode))
    tokens=_episode_tokens(raw)
    if not tokens or wanted not in tokens:
        return False
    # Rechazar packs/rangos: S02E05-E06, 2x05-06 y 2x05-2x06.
    if len(tokens) > 1:
        return False
    s,e=wanted
    range_patterns=(
        r"(?<![A-Za-z0-9])s[\s._-]*0*%d[\s._-]*e[\s._-]*0*%d\s*[-–—]\s*(?:e[\s._-]*)?0*\d+" % (s,e),
        r"(?<![A-Za-z0-9])0*%d[\s._-]*x[\s._-]*0*%d\s*[-–—]\s*(?:(?:0*%d[\s._-]*x[\s._-]*)|(?:x[\s._-]*))?0*\d+" % (s,e,s),
    )
    return not any(re.search(p, raw, re.I) for p in range_patterns)


def quality_label(name):
    """Human-friendly quality only, used by Darky Telegram source labels."""
    raw=(name or "").lower()
    if re.search(r"(?:2160p|4k|uhd)", raw): return "4K"
    m=re.search(r"(4320p|2160p|1440p|1080p|900p|720p|576p|540p|480p|360p)", raw)
    if m: return m.group(1)
    if re.search(r"(?:web[- .]?dl|web[- .]?rip)", raw): return "WEB"
    if re.search(r"(?:bluray|bdrip|brrip)", raw): return "BluRay"
    if re.search(r"(?:hdtv|hdrip)", raw): return "HDTV"
    return "HD"


def format_size(size):
    try: n=float(size or 0)
    except Exception: n=0
    if n<=0: return "Tamaño desconocido"
    units=("B","KB","MB","GB","TB")
    i=0
    while n>=1024 and i<len(units)-1:
        n/=1024.0; i+=1
    if i==0: return "%d %s" % (int(n),units[i])
    return "%.2f %s" % (n,units[i])

def score(file_name, caption, title, year=None, season=None, episode=None, localized=None, english=None, original=None, episode_titles=None, title_candidates=None):
    combined=(file_name or "")+" "+(caption or "")
    # Normalmente exigimos el nombre completo de la serie. Para permitir
    # archivos que solo llevan "1x07 Grey Skies", también aceptamos el título
    # completo y exacto del episodio, pero únicamente junto al marcador S/E
    # exacto que se valida más abajo.
    candidates=[title,localized,english,original]
    candidates.extend(title_candidates or [])
    series_match=title_match(combined,candidates)
    episode_match=title_match(combined,episode_titles or [])
    if not (series_match or episode_match):
        return 0
    score=60
    if year:
        ys=[int(x.group()) for x in YEAR_RE.finditer(combined)]
        if year in ys: score+=20
        elif not ys: score+=5
        elif any(abs(y-year)==1 for y in ys): score+=5
        else: score-=10
    if season is not None and episode is not None:
        # Para episodios nunca aceptamos archivos de temporada completa ni
        # archivos sin identificador de episodio: debe existir exactamente
        # el episodio solicitado.
        if _has_whole_season_marker(file_name, season) or _has_whole_season_marker(caption, season):
            return 0
        good=_episode_is_exact(file_name, season, episode) or _episode_is_exact(caption, season, episode)
        if good:
            score+=20
            if episode_match and not series_match:
                # El título de episodio debe ser una coincidencia completa;
                # no se acepta solo una palabra común como "Home" o "Pilot".
                score+=5
        else: return 0
    return max(0,min(100,score))


def episode_queries(titles, season, episode):
    """Consultas para archivos nombrados solo con episodio + título del capítulo.

    Por ejemplo: "1x07 Grey Skies" o "Grey Skies S01E07".
    """
    out=[]
    markers=("s%02de%02d" % (int(season),int(episode)),
             "%dx%02d" % (int(season),int(episode)))
    for title in titles or []:
        if not title:
            continue
        for marker in markers:
            out.append("%s %s" % (marker,title))
            out.append("%s %s" % (title,marker))
    return list(dict.fromkeys(out))


def series_queries(titles, season, episode):
    """Build title-first and episode-first searches for Telegram.

    The four common compact markers are used in both orders.  This finds
    files named either ``Big.Bang.Theory.S02E05`` or
    ``02x05.Big Bang Theory`` without adding a large number of redundant
    whitespace-only query permutations.
    """
    out=[]
    variants=[
        "s%de%d"%(season,episode), "s%02de%02d"%(season,episode),
        "s%d e%d"%(season,episode), "s%02d e%02d"%(season,episode),
        "%dx%d"%(season,episode), "%02dx%02d"%(season,episode),
        "%d x %d"%(season,episode), "%02d x %02d"%(season,episode),
    ]
    # Mantener todas las consultas anteriores con título primero.
    for t in titles:
        if not t:
            continue
        for v in variants:
            out.append("%s %s"%(t,v))
        # Añadir consultas con el marcador al principio. Las cuatro formas
        # compactas cubren los formatos de uso más extendido sin duplicar
        # innecesariamente el número de peticiones a Telegram.
        for v in (variants[0], variants[1], variants[4], variants[5]):
            out.append("%s %s"%(v,t))
    return list(dict.fromkeys(out))


def movie_queries(titles, year=None):
    out=[]
    for t in titles:
        if not t: continue
        if year: out.append("%s %s"%(t,year))
        out.append(t)
    return list(dict.fromkeys(out))
