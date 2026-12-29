"""
=============================================================================
FILE: web_research.py
PURPOSE: Live Multi-Source Online Web Research Engine for Kivora
=============================================================================
Searches and retrieves real educational content from MULTIPLE independent
online sources in parallel before Gemini synthesizes GCE/BAC study notes:
  1. Bing Web Search RSS (educational sites: BBC Bitesize, Britannica,
     SaveMyExams, EconomicsHelp, LibreTexts, Alloprof, Kartable, etc.) +
     live HTML paragraph extraction from the top distinct websites.
  2. Wikipedia API (full article plain-text extract in EN or FR).
  3. Wikibooks API (open textbook chapters in EN or FR).
  4. Wikiversity API (open courseware lecture notes in EN or FR).

Every retrieved source carries its exact title, domain/publisher, clickable
URL, and real extracted text so Gemini synthesizes strictly from real online
sources with inline citations [Source 1], [Source 2], etc.
=============================================================================
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
import logging
import re
from typing import Any, Optional
from urllib.parse import quote, quote_plus, urlparse
import xml.etree.ElementTree as ET

import httpx

logger = logging.getLogger(__name__)

_CACHE: dict[str, tuple[str, list[dict[str, str]]]] = {}

_WIKI_HEADERS = {
    "User-Agent": "KivoraStudyApp/3.0 (https://study-progress-five.vercel.app; support@kivora.edu) python-httpx/0.27",
    "Accept": "application/json",
}

_WEB_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; KivoraStudyBot/3.0; +https://study-progress-five.vercel.app)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,fr;q=0.8",
}

_SKIP_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "pinterest.",
    "reddit.com",
    "quora.com",
    "amazon.",
    "ebay.",
    "scribd.com",
    "coursehero.com",
    "chegg.com",
    "studocu.com",
    "slideshare.net",
)


def clean_topic_for_search(raw: str) -> str:
    """Remove Cameroon syllabus numbering codes like 'TU 36:Lesson 94)' and duplicate phrases."""
    s = re.sub(
        r"\b(?:TU|UA|UE|WK|Week|Semaine|Module|Unit|Chap(?:ter|itre)?|Lesson|Le[cç]on|S[eé]quence)\s*\d*\s*[:\.\)\-–—]*\s*",
        " ",
        raw or "",
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\([^)]*\b(?:TU|Lesson|Wk|ID)\b[^)]*\)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:meaning of|definition of|introduction to|d[eé]finition de|introduction [aà]|notion de)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[—–\-:|()]+", " ", s)
    # Deduplicate repeated words while preserving order
    words: list[str] = []
    seen: set[str] = set()
    for w in s.split():
        wl = w.lower()
        if wl not in seen:
            seen.add(wl)
            words.append(w)
    cleaned = " ".join(words).strip()
    return cleaned or (raw or "").strip()


_STOP_WORDS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "what", "how",
    "meaning", "definition", "introduction", "overview", "general", "study", "notes",
    "cameroon", "cameroun", "gce", "level", "bepc", "bac", "probatoire", "les", "des",
    "une", "dans", "pour", "sur", "avec", "sans", "par", "aux",
}


def _topic_keywords(topic: str, subject: str) -> set[str]:
    kws = {
        w.lower()
        for w in re.findall(r"[a-zA-ZÀ-ÿ]{3,}", topic or "")
        if w.lower() not in _STOP_WORDS
    }
    if not kws:
        kws = {
            w.lower()
            for w in re.findall(r"[a-zA-ZÀ-ÿ]{3,}", subject or "")
            if w.lower() not in _STOP_WORDS
        }
    return kws


def _is_relevant(title: str, snippet: str, keywords: set[str]) -> bool:
    if not keywords:
        return True
    hay = f"{title} {snippet[:600]}".lower()
    hits = sum(1 for kw in keywords if re.search(rf"\b{re.escape(kw)}", hay))
    if len(keywords) == 1:
        return hits >= 1
    if len(keywords) == 2:
        return hits == 2
    return hits >= 2


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _strip_html_to_text(raw_html: str) -> str:
    # Remove scripts, styles, nav, header, footer, aside
    cleaned = re.sub(
        r"<(script|style|noscript|svg|nav|header|footer|aside|form)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    # Extract paragraph and heading text for highest signal
    blocks = re.findall(
        r"<(?:p|li|h1|h2|h3|td|th)[^>]*>(.*?)</(?:p|li|h1|h2|h3|td|th)>",
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )
    parts: list[str] = []
    for b in blocks:
        txt = re.sub(r"<[^>]+>", " ", b)
        txt = re.sub(r"\s+", " ", unescape(txt)).strip()
        if len(txt) >= 35 and not any(
            junk in txt.lower()
            for junk in ("cookie", "privacy policy", "subscribe", "sign up", "all rights reserved", "javascript")
        ):
            parts.append(txt)
        if sum(len(p) for p in parts) >= 2600:
            break
    if parts:
        return "\n".join(parts)[:2600]
    fallback = re.sub(r"<[^>]+>", " ", cleaned)
    return re.sub(r"\s+", " ", unescape(fallback)).strip()[:1800]


def _fetch_mediawiki_full(
    lang: str,
    project: str,
    source_label: str,
    query: str,
    max_chars: int = 3200,
) -> list[dict[str, str]]:
    """Search Wikipedia / Wikibooks / Wikiversity and fetch full plain-text extracts."""
    host = f"{lang}.{project}.org"
    api_url = f"https://{host}/w/api.php"
    out: list[dict[str, str]] = []
    try:
        with httpx.Client(timeout=httpx.Timeout(7.0, connect=3.5), headers=_WIKI_HEADERS, follow_redirects=True) as client:
            sr = client.get(
                api_url,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "srlimit": "2",
                    "format": "json",
                },
            )
            if sr.status_code != 200:
                return []
            hits = (sr.json().get("query") or {}).get("search") or []
            titles = [h.get("title") for h in hits if h.get("title") and "(disambiguation)" not in str(h.get("title")).lower()]
            if not titles:
                return []

            # Fetch full plain-text extract of the top hit (no 1200-char generator limit!)
            top_title = str(titles[0])
            pr = client.get(
                api_url,
                params={
                    "action": "query",
                    "titles": top_title,
                    "prop": "extracts|info",
                    "explaintext": "1",
                    "exintro": "0",
                    "inprop": "url",
                    "format": "json",
                },
            )
            if pr.status_code != 200:
                return []
            pages = (pr.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                title = str(page.get("title") or top_title).strip()
                extract = re.sub(r"\n{3,}", "\n\n", str(page.get("extract") or "")).strip()
                if len(extract) < 120:
                    continue
                url = str(page.get("fullurl") or f"https://{host}/wiki/{quote(title.replace(' ', '_'))}")
                out.append(
                    {
                        "title": f"{title} · {source_label}",
                        "source": source_label,
                        "url": url,
                        "snippet": extract[:max_chars],
                    }
                )
    except Exception as exc:
        logger.debug("MediaWiki %s fetch skipped: %s", source_label, exc)
    return out


def _fetch_bing_rss_results(query: str, max_items: int = 8) -> list[dict[str, str]]:
    """Search the open web via Bing's official RSS search feed."""
    results: list[dict[str, str]] = []
    try:
        r = httpx.get(
            "https://www.bing.com/search",
            params={"q": query, "format": "rss"},
            headers=_WEB_HEADERS,
            timeout=httpx.Timeout(6.5, connect=3.0),
            follow_redirects=True,
        )
        if r.status_code != 200 or "<rss" not in r.text[:400].lower():
            return []
        root = ET.fromstring(r.text)
        seen_domains: set[str] = set()
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = (item.findtext("description") or "").strip()
            if not link.startswith("http") or not title:
                continue
            dom = _domain_of(link)
            if not dom or any(skip in dom for skip in _SKIP_DOMAINS):
                continue
            if dom in seen_domains:
                continue
            seen_domains.add(dom)
            results.append(
                {
                    "title": title[:140],
                    "source": dom,
                    "url": link,
                    "snippet": unescape(re.sub(r"<[^>]+>", " ", desc)).strip()[:600],
                }
            )
            if len(results) >= max_items:
                break
    except Exception as exc:
        logger.debug("Bing RSS search skipped: %s", exc)
    return results


def _fetch_openalex_sources(query: str, max_items: int = 2) -> list[dict[str, str]]:
    """Fetch verified textbook & academic abstracts from the open OpenAlex API."""
    results: list[dict[str, str]] = []
    try:
        r = httpx.get(
            "https://api.openalex.org/works",
            params={
                "search": query,
                "per-page": str(max_items + 2),
                "filter": "has_abstract:true",
            },
            headers=_WIKI_HEADERS,
            timeout=httpx.Timeout(5.0, connect=2.5),
            follow_redirects=True,
        )
        if r.status_code != 200:
            return []
        for work in (r.json().get("results") or []):
            title = str(work.get("title") or "").strip()
            inv = work.get("abstract_inverted_index") or {}
            if not title or not isinstance(inv, dict) or not inv:
                continue
            words = sorted((pos, wd) for wd, poss in inv.items() for pos in poss)
            abstract = " ".join(wd for _, wd in words).strip()
            if len(abstract) < 80:
                continue
            prim = work.get("primary_location") or {}
            src_name = str(((prim.get("source") or {}).get("display_name")) or "OpenAlex Academic").strip()
            url = str(prim.get("landing_page_url") or work.get("doi") or work.get("id") or "").strip()
            if not url.startswith("http"):
                continue
            results.append(
                {
                    "title": f"{title[:110]} · {src_name[:40]}",
                    "source": src_name[:40],
                    "url": url,
                    "snippet": abstract[:1800],
                }
            )
            if len(results) >= max_items:
                break
    except Exception as exc:
        logger.debug("OpenAlex fetch skipped: %s", exc)
    return results


def _enrich_web_page(item: dict[str, str]) -> dict[str, str]:
    """Download the real educational web page and extract its readable study text."""
    url = item.get("url", "")
    if not url or "wikipedia.org" in url or url.lower().endswith(".pdf"):
        return item
    try:
        r = httpx.get(
            url,
            headers=_WEB_HEADERS,
            timeout=httpx.Timeout(4.0, connect=2.0),
            follow_redirects=True,
        )
        ctype = (r.headers.get("content-type") or "").lower()
        if r.status_code == 200 and "html" in ctype and len(r.text) > 500:
            extracted = _strip_html_to_text(r.text[:160000])
            if len(extracted) > len(item.get("snippet", "")) + 100:
                enriched = dict(item)
                enriched["snippet"] = extracted[:2400]
                return enriched
    except Exception:
        pass
    return item


def research_topic_online(
    *,
    subject_name: str,
    topic_title: str,
    class_name: str = "",
    subtopics: Optional[str] = None,
    is_fr: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    """
    Search multiple independent online sources in parallel and return:
      1. A structured research dossier (text extracted from real online pages,
         labeled [Source 1], [Source 2], ...) to ground Gemini's synthesis.
      2. A clean list of clickable source dicts ({title, source, url}) for the UI.
    """
    clean_topic = clean_topic_for_search(topic_title)
    clean_subj = (subject_name or "").strip()
    lang = "fr" if is_fr else "en"
    cache_key = f"{lang}|{clean_subj.lower()}|{clean_topic.lower()}"
    if cache_key in _CACHE:
        return _CACHE[cache_key]

    board_short = (
        ("Baccalauréat" if any(k in class_name.lower() for k in ("tle", "terminale")) else "Probatoire" if "1" in class_name else "BEPC")
        if is_fr
        else ("GCE A-Level" if any(k in class_name.lower() for k in ("sixth", "a-level")) else "GCE O-Level")
    )

    keywords = _topic_keywords(clean_topic, clean_subj)
    wiki_query = clean_topic if len(clean_topic.split()) >= 2 else f"{clean_topic} {clean_subj}".strip()
    web_notes_query = (
        f"{clean_topic} {clean_subj} cours résumé"
        if is_fr
        else f"{clean_topic} {clean_subj} revision notes"
    )
    web_alt_query = (
        f"{clean_topic} {clean_subj} définition exemples"
        if is_fr
        else f"{clean_topic} {clean_subj} textbook explanation"
    )

    raw_sources: list[dict[str, str]] = []
    web_candidates: list[dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=7) as pool:
        f_wiki = pool.submit(_fetch_mediawiki_full, lang, "wikipedia", "Wikipédia" if is_fr else "Wikipedia", wiki_query, 3600)
        f_simple = pool.submit(_fetch_mediawiki_full, "simple", "wikipedia", "Simple Wikipedia", f"{clean_topic} {clean_subj}", 2200) if not is_fr else None
        f_books = pool.submit(_fetch_mediawiki_full, lang, "wikibooks", "Wikilivres" if is_fr else "Wikibooks", wiki_query, 2400)
        f_vers = pool.submit(_fetch_mediawiki_full, lang, "wikiversity", "Wikiversité" if is_fr else "Wikiversity", wiki_query, 2400)
        f_oa = pool.submit(_fetch_openalex_sources, f"{clean_topic} {clean_subj}".strip(), 2)
        f_web = pool.submit(_fetch_bing_rss_results, web_notes_query, 8)
        f_alt = pool.submit(_fetch_bing_rss_results, web_alt_query, 8)

        direct_futs = [f for f in (f_wiki, f_simple, f_books, f_vers, f_oa) if f is not None]
        for fut in direct_futs:
            try:
                for item in fut.result(timeout=8.5):
                    if _is_relevant(item.get("title", ""), item.get("snippet", ""), keywords):
                        raw_sources.append(item)
            except Exception:
                pass
        for fut in (f_web, f_alt):
            try:
                for item in fut.result(timeout=8.5):
                    if _is_relevant(item.get("title", ""), item.get("snippet", ""), keywords):
                        web_candidates.append(item)
            except Exception:
                pass

    # Filter distinct non-wiki web candidates and fetch their real page content in parallel
    seen_domains = {_domain_of(s["url"]) for s in raw_sources}
    to_fetch: list[dict[str, str]] = []
    for cand in web_candidates:
        dom = _domain_of(cand["url"])
        if dom and dom not in seen_domains:
            seen_domains.add(dom)
            to_fetch.append(cand)
        if len(to_fetch) >= 3:
            break

    if to_fetch:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = [pool.submit(_enrich_web_page, c) for c in to_fetch]
            for fut in as_completed(futs, timeout=6.0):
                try:
                    raw_sources.append(fut.result())
                except Exception:
                    pass

    # Keep up to 6 diverse high-signal sources with real extracted text
    final_sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for s in raw_sources:
        u = s.get("url", "").strip()
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        final_sources.append(s)
        if len(final_sources) >= 6:
            break

    # Build the grounded dossier passed to Gemini
    dossier_parts: list[str] = []
    ui_sources: list[dict[str, str]] = []
    for idx, src in enumerate(final_sources, start=1):
        title = src.get("title") or clean_topic
        publisher = src.get("source") or _domain_of(src.get("url", "")) or "Web"
        url = src.get("url", "")
        snippet = (src.get("snippet") or "").strip()
        dossier_parts.append(
            f"[Source {idx}] {title} ({publisher})\nURL: {url}\nEXTRACTED ONLINE CONTENT:\n{snippet}\n"
        )
        ui_sources.append(
            {
                "title": f"[Source {idx}] {title}",
                "source": publisher,
                "url": url,
            }
        )

    # Append direct Google Past Questions & YouTube video search links for student verification
    q_past = quote_plus(f"Cameroon {board_short} {clean_subj} {clean_topic} past questions 2020 2021 2022 2023 2024 2025")
    q_yt = quote_plus(f"{clean_subj} {clean_topic} {board_short} explanation")
    ui_sources.append(
        {
            "title": (
                f"Sujets officiels {board_short} (2020–2026) : {clean_topic} · Google"
                if is_fr
                else f"Cameroon {board_short} Past Questions (2020–2026): {clean_topic} · Google"
            ),
            "source": "Google",
            "url": f"https://www.google.com/search?q={q_past}",
        }
    )
    ui_sources.append(
        {
            "title": (
                f"Explications vidéo : {clean_topic} · YouTube"
                if is_fr
                else f"Video Explanations: {clean_topic} · YouTube"
            ),
            "source": "YouTube",
            "url": f"https://www.youtube.com/results?search_query={q_yt}",
        }
    )

    dossier = "\n---\n".join(dossier_parts)
    result = (dossier, ui_sources)
    if len(_CACHE) > 200:
        _CACHE.clear()
    _CACHE[cache_key] = result
    return result
