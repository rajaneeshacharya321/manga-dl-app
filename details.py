"""
details.py -- best-effort, site-agnostic "about this manga" scraper: description, genres/tags, author, status, rating.

Used by /api/manga/details. Every field is optional; a site that doesn't expose one simply leaves it out. Order of
trust: JSON-LD, then schema.org microdata / Madara / MadTheme selectors, then og:/meta description.
"""
import json
import re

import common

_CACHE = {}
_MAX_GENRES = 24
_BAD_TAGS = {"", "all", "home", "genre", "genres", "tags", "tag", "more", "read", "read now", "manga", "manhwa", "manhua"}


def _clean(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def _jsonld(soup):
    out = []
    for s in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                out.append(d)
                for v in d.values():
                    if isinstance(v, (dict, list)):
                        stack.extend(v if isinstance(v, list) else [v])
            elif isinstance(d, list):
                stack.extend(d)
    return out


def _names(value):
    if isinstance(value, str):
        return [_clean(value)]
    if isinstance(value, dict):
        return [_clean(value.get("name", ""))]
    if isinstance(value, list):
        res = []
        for v in value:
            res.extend(_names(v))
        return res
    return []


def _text_of(soup, selectors):
    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            t = _clean(el.get_text(" "))
            if t:
                return t
    return ""


def _info_value(soup, label_re):
    """Madara-style rows: <div class="post-content_item"><div class="summary-heading">Status</div><div class="summary-content">Ongoing</div>"""
    for item in soup.select(".post-content_item, .imptdt, .tsinfo .imptdt, .flex-wrap .flex, .info-item"):
        head = item.select_one(".summary-heading, h5, h4, b, .label, span")
        if head and re.search(label_re, head.get_text(" "), re.I):
            val = item.select_one(".summary-content, i, a, .value, span:nth-of-type(2)")
            text = _clean(val.get_text(" ")) if val else _clean(item.get_text(" "))
            text = re.sub(label_re, "", text, flags=re.I).strip(" :")
            if text:
                return text
    return ""


def extract(html, url=""):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    res = {"description": "", "genres": [], "author": "", "status": "", "rating": None}

    for d in _jsonld(soup):
        types = d.get("@type")
        types = types if isinstance(types, list) else [types]
        if any(t in ("Book", "ComicSeries", "CreativeWorkSeries", "Series", "Article", "WebPage") for t in types if t):
            if not res["description"] and isinstance(d.get("description"), str):
                res["description"] = _clean(d["description"])
            if not res["author"] and d.get("author"):
                res["author"] = ", ".join(n for n in _names(d["author"]) if n)
            if d.get("genre"):
                res["genres"] += [n for n in _names(d["genre"]) if n]
        agg = d.get("aggregateRating")
        if isinstance(agg, dict) and res["rating"] is None:
            try:
                res["rating"] = float(agg.get("ratingValue"))
                best = float(agg.get("bestRating") or 5)
                res["rating"] = round(res["rating"] / best * 5, 1)
            except (TypeError, ValueError):
                pass

    if not res["description"]:
        res["description"] = _text_of(soup, [
            ".summary__content", ".description-summary .summary__content", '[itemprop="description"]',
            ".entry-content[itemprop=description]", ".manga-excerpt", ".summary", "#synopsis", ".synopsis",
            ".series-synops", ".wd-full .entry-content", ".description",
        ])
    if not res["description"]:
        for sel in ('meta[property="og:description"]', 'meta[name="description"]'):
            m = soup.select_one(sel)
            if m and m.get("content"):
                res["description"] = _clean(m["content"])
                break
    res["description"] = re.sub(r"^(summary|synopsis|description)\s*[:\-]\s*", "", res["description"], flags=re.I)

    if not res["genres"]:
        for sel in ("a[itemprop=genre]", "[itemprop=genre]", ".genres-content a", ".mgen a", ".seriestugenre a", ".genres a", 'a[rel="tag"]',
                    'a[href*="/genre/"]', 'a[href*="/genres/"]', 'a[href*="/manga-genre/"]', 'a[href*="/tag/"]'):
            tags = [_clean(a.get_text(" ")) for a in soup.select(sel)]
            tags = [t for t in tags if t and t.lower() not in _BAD_TAGS and len(t) <= 28]
            if tags:
                res["genres"] = tags
                break
    seen, uniq = set(), []
    for g in res["genres"]:
        if g.lower() not in seen:
            seen.add(g.lower())
            uniq.append(g)
    res["genres"] = uniq[:_MAX_GENRES]

    if res["author"].strip().lower() in ("admin", "administrator", "admin1"):
        res["author"] = ""
    if not res["author"]:
        res["author"] = _text_of(soup, [".author-content a", ".author-content", '[itemprop="author"]', 'a[href*="/author/"]',
                                        'a[href*="/manga-author/"]', 'a[href*="/artist/"]']) or _info_value(soup, r"author")
    res["author"] = re.sub(r"^(author|authors)\s*[:\-]?\s*", "", res["author"], flags=re.I)[:80]

    status = _info_value(soup, r"status") or _text_of(soup, [".post-status .summary-content", ".status", ".imptdt i"])
    m = re.search(r"(ongoing|completed|complete|hiatus|dropped|cancelled|canceled|publishing|finished)", status, re.I)
    res["status"] = m.group(1).capitalize() if m else ""
    if res["status"].lower() in ("complete", "finished"):
        res["status"] = "Completed"
    if res["status"].lower() == "publishing":
        res["status"] = "Ongoing"

    if res["rating"] is None:
        raw = _text_of(soup, ['[itemprop="ratingValue"]', "#averagerating", ".score", ".num", ".rating .numscore", ".post-total-rating .score"])
        try:
            val = float(re.search(r"\d+(?:\.\d+)?", raw).group(0))
            res["rating"] = round(val / 2, 1) if val > 5 else round(val, 1)    # 10-point sites -> 5 stars
        except (AttributeError, ValueError):
            pass
    return res


def fetch(url):
    if url in _CACHE:
        return _CACHE[url]
    from bs4 import BeautifulSoup  # noqa: F401  (fail early if bs4 is missing)
    resp = common.get_soup(url, referer=url)
    html = str(resp)
    data = extract(html, url)
    if data["description"] or data["genres"] or data["author"]:
        _CACHE[url] = data
    return data
