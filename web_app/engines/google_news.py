"""Motor de búsqueda gratuito basado en Google News RSS particionado por mes."""

from __future__ import annotations

import base64
import json
import re
import time
from datetime import date, timedelta
from typing import Callable
from urllib.parse import parse_qs, quote, urlencode, urlparse

import feedparser
import requests
from dateutil.relativedelta import relativedelta

from config import (
    CUTOFF_DATE,
    GOOGLE_NEWS_PARAMS,
    GOOGLE_NEWS_RSS_URL,
    HTTP_TIMEOUT,
    HTTP_USER_AGENT,
)
from services.deduplicator import clean_text, normalize_record

_ARTICLE_ID_RE = re.compile(r"/(?:rss/)?articles/([^/?#]+)")
_SG_RE = re.compile(r'data-n-a-sg="([^"]+)"')
_TS_RE = re.compile(r'data-n-a-ts="([^"]+)"')
_B64_URL_RE = re.compile(rb"(https?://[^\x00-\x1f\x7f-\xff\"'<>\\s]+)")
_RESOLVED_URL_CACHE: dict[str, str] = {}


class _GoogleRateLimitError(Exception):
    """Indica que Google News devolvió HTTP 429 (límite temporal de consultas)."""


def _try_base64_decode_url(article_id: str) -> str | None:
    """Intenta decodificar localmente URLs clásicas de Google News (sin llamada HTTP)."""
    try:
        padded = article_id + "=" * (-len(article_id) % 4)
        decoded = base64.urlsafe_b64decode(padded)
        if b"AU_yqL" in decoded:
            return None
        match = _B64_URL_RE.search(decoded)
        if match:
            candidate = match.group(1).decode("utf-8", errors="ignore").strip()
            if candidate.startswith(("http://", "https://")):
                return candidate
    except Exception:
        return None
    return None


def resolve_google_news_url(
    url: str,
    session: requests.Session | None = None,
    raise_on_429: bool = False,
) -> str | None:
    """Resuelve un enlace codificado de Google News RSS a la URL real del organismo o medio.

    Retorna la URL directa del medio/organismo, o `None` si no se pudo resolver.
    Si `raise_on_429=True` y Google devuelve HTTP 429, lanza `_GoogleRateLimitError`.
    """
    if not url:
        return None
    if "news.google.com" not in url:
        return url

    match = _ARTICLE_ID_RE.search(urlparse(url).path)
    if not match:
        return None

    article_id = match.group(1)
    if article_id in _RESOLVED_URL_CACHE:
        return _RESOLVED_URL_CACHE[article_id]

    # 1. Camino rápido sin red para IDs antiguos en base64
    local_url = _try_base64_decode_url(article_id)
    if local_url:
        _RESOLVED_URL_CACHE[article_id] = local_url
        return local_url

    # 2. Resolución vía /articles/<id> + batchexecute
    http = session or requests.Session()
    headers = {"User-Agent": HTTP_USER_AGENT}

    try:
        article_page = http.get(
            f"https://news.google.com/articles/{article_id}?hl=es-419&gl=AR&ceid=AR:es-419",
            headers=headers,
            timeout=HTTP_TIMEOUT,
        )
        if article_page.status_code == 429:
            if raise_on_429:
                raise _GoogleRateLimitError("HTTP 429 al abrir /articles/")
            return None
        article_page.raise_for_status()

        sg_match = _SG_RE.search(article_page.text)
        ts_match = _TS_RE.search(article_page.text)
        if not sg_match or not ts_match:
            return None

        payload = [
            "garturlreq",
            [
                [
                    "X",
                    "X",
                    ["X", "X"],
                    None,
                    None,
                    1,
                    1,
                    "US:en",
                    None,
                    1,
                    None,
                    None,
                    None,
                    None,
                    None,
                    0,
                    1,
                ],
                "X",
                "X",
                1,
                [1, 1, 1],
                1,
                1,
                None,
                0,
                0,
                None,
                0,
            ],
            article_id,
            int(ts_match.group(1)),
            sg_match.group(1),
        ]
        body = "f.req=" + quote(
            json.dumps([[["Fbv4je", json.dumps(payload), None, "generic"]]])
        )
        rpc_resp = http.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            headers={
                **headers,
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            },
            data=body,
            timeout=HTTP_TIMEOUT,
        )
        if rpc_resp.status_code == 429:
            if raise_on_429:
                raise _GoogleRateLimitError("HTTP 429 en batchexecute")
            return None
        rpc_resp.raise_for_status()

        for line in rpc_resp.text.splitlines():
            if "garturlres" in line:
                parsed = json.loads(line)
                inner = json.loads(parsed[0][2])
                if (
                    len(inner) >= 2
                    and isinstance(inner[1], str)
                    and inner[1].startswith(("http://", "https://"))
                ):
                    real_url = inner[1]
                    _RESOLVED_URL_CACHE[article_id] = real_url
                    return real_url
    except _GoogleRateLimitError:
        raise
    except Exception:
        return None

    return None


def _fallback_resolve_via_bing(
    title: str, domain_hint: str, session: requests.Session
) -> str | None:
    """Plan B gratuito: busca el título exacto en Bing News RSS para recuperar la URL real."""
    clean_title = clean_text(title)
    if not clean_title or len(clean_title) < 12:
        return None

    host = domain_hint.split("/", 1)[0].strip().lower() if domain_hint else ""
    query = f'"{clean_title[:90]}"' + (f" site:{host}" if host else "")
    url = "https://www.bing.com/news/search?" + urlencode(
        {"q": query, "format": "rss", "mkt": "es-AR", "setlang": "es"}
    )
    try:
        resp = session.get(
            url, headers={"User-Agent": HTTP_USER_AGENT}, timeout=HTTP_TIMEOUT
        )
        if not resp.ok:
            return None
        feed = feedparser.parse(resp.content)
        if not feed.entries:
            return None
        first_link = feed.entries[0].get("link", "")
        qs = parse_qs(urlparse(first_link).query)
        real_url = qs.get("url", [first_link])[0]
        if real_url.startswith(("http://", "https://")) and "bing.com" not in real_url:
            return real_url
    except Exception:
        return None
    return None


def _resolve_results_urls(
    records: list[dict[str, str]],
    domain_hints: dict[str, str],
    progress_callback: Callable[[int, int, str], None] | None = None,
    decode_delay: float = 0.3,
    max_bing_fallbacks: int = 25,
) -> tuple[list[dict[str, str]], list[str]]:
    """Resuelve los links de Google News a URLs directas del medio/organismo.

    Nunca deja enlaces rotos de `news.google.com/rss/articles/...` en el resultado final:
    - Si Google limita temporalmente (HTTP 429), activa un circuit-breaker para no insistir
      y usa Bing News RSS como respaldo para recuperar URLs reales.
    - Los registros cuya URL real no pudo recuperarse se omiten con un aviso explícito.
    """
    unique_records_by_link: dict[str, dict[str, str]] = {}
    for rec in records:
        link = rec.get("Link", "")
        if link and link not in unique_records_by_link:
            unique_records_by_link[link] = rec

    gnews_links = [
        lnk for lnk in unique_records_by_link if "news.google.com" in lnk
    ]
    if not gnews_links:
        return records, []

    resolved_map: dict[str, str | None] = {}
    warnings: list[str] = []
    google_rate_limited = False
    bing_fallback_used = 0
    total = len(gnews_links)

    with requests.Session() as sess:
        for idx, link in enumerate(gnews_links, start=1):
            if progress_callback:
                progress_callback(
                    idx,
                    total,
                    f"Resolviendo links reales ({idx}/{total})...",
                )

            real_url: str | None = None
            if not google_rate_limited:
                try:
                    real_url = resolve_google_news_url(
                        link, session=sess, raise_on_429=True
                    )
                except _GoogleRateLimitError:
                    google_rate_limited = True
                    warnings.append(
                        "Google News activó su límite temporal (HTTP 429) al decodificar enlaces. "
                        "Se activó el respaldo automático para evitar links rotos."
                    )
                if decode_delay > 0 and not google_rate_limited and idx < total:
                    time.sleep(decode_delay)

            # Plan B: intentar recuperar la URL real por título + dominio vía Bing News RSS
            if not real_url and bing_fallback_used < max_bing_fallbacks:
                bing_fallback_used += 1
                rec_info = unique_records_by_link[link]
                real_url = _fallback_resolve_via_bing(
                    title=rec_info.get("Título", ""),
                    domain_hint=domain_hints.get(link, ""),
                    session=sess,
                )

            resolved_map[link] = real_url

    final_records: list[dict[str, str]] = []
    dropped_count = 0

    for rec in records:
        orig_link = rec.get("Link", "")
        if "news.google.com" in orig_link:
            real_link = resolved_map.get(orig_link)
            if not real_link or "news.google.com" in real_link:
                dropped_count += 1
                continue
            norm = normalize_record({**rec, "Link": real_link})
            if norm:
                final_records.append(norm)
        else:
            final_records.append(rec)

    if dropped_count > 0:
        warnings.append(
            f"Se omitieron {dropped_count} resultado(s) de Google News cuya URL directa no pudo "
            "decodificarse por límite temporal de Google (evitando enlaces rotos). "
            "Los motores Bing News RSS y GDELT devuelven siempre enlaces directos."
        )

    return final_records, warnings


def generate_monthly_ranges(
    start_date: date, end_date: date
) -> list[tuple[date, date]]:
    """Genera bloques mensuales `(inicio, fin_exclusivo)` desde `start_date` hasta `end_date`."""
    effective_start = max(start_date, CUTOFF_DATE)
    if effective_start > end_date:
        return []

    ranges: list[tuple[date, date]] = []
    cursor = effective_start

    while cursor <= end_date:
        next_month = cursor.replace(day=1) + relativedelta(months=1)
        chunk_end_exclusive = min(next_month, end_date + timedelta(days=1))
        ranges.append((cursor, chunk_end_exclusive))
        cursor = next_month

    return ranges


def _clean_google_news_title(raw_title: str, source_title: str = "") -> str:
    """Elimina el sufijo redundante ' - Medio' que Google News agrega al final del título."""
    title = clean_text(raw_title)
    if source_title:
        suffix = f" - {clean_text(source_title)}"
        if title.endswith(suffix) and len(title) > len(suffix):
            return title[: -len(suffix)].strip()
    return title


def _fetch_rss_query(
    query: str,
    session: requests.Session,
    source_name: str,
    min_date: date,
    max_date: date | None,
) -> tuple[list[dict[str, str]], str | None, bool]:
    """Ejecuta una consulta individual contra el feed RSS de Google News.

    Returns:
        `(resultados, mensaje_error, hit_429)`
    """
    params = {**GOOGLE_NEWS_PARAMS, "q": query}
    url = f"{GOOGLE_NEWS_RSS_URL}?{urlencode(params)}"

    try:
        resp = session.get(
            url,
            headers={"User-Agent": HTTP_USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
        if resp.status_code in (429, 503):
            return (
                [],
                f"Google News RSS alcanzó el límite temporal de consultas (HTTP {resp.status_code}). "
                "Se detuvo Google News para esta búsqueda; Bing News RSS y GDELT continúan normalmente.",
                True,
            )
        resp.raise_for_status()
    except requests.RequestException as exc:
        return [], f"Google News RSS error para '{query}': {exc}", False

    feed = feedparser.parse(resp.content)
    results: list[dict[str, str]] = []

    for entry in feed.entries:
        entry_source = ""
        if hasattr(entry, "source") and isinstance(entry.source, dict):
            entry_source = entry.source.get("title", "")
        elif hasattr(entry, "source") and hasattr(entry.source, "title"):
            entry_source = str(entry.source.title)

        published = entry.get("published") or entry.get("updated") or ""
        link = entry.get("link", "")
        title = _clean_google_news_title(entry.get("title", ""), entry_source)

        record = normalize_record(
            {
                "Fecha de Publicación": published,
                "Título": title,
                "Organismo/Medio": source_name or entry_source,
                "Link": link,
            },
            min_date=min_date,
            max_date=max_date,
        )
        if record:
            results.append(record)

    return results, None, False


def search_google_news(
    keyword: str,
    sources: list[dict[str, str]],
    start_date: date = CUTOFF_DATE,
    end_date: date | None = None,
    when_days: int | None = None,
    request_delay: float = 0.35,
    resolve_urls: bool = True,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Busca noticias en Google News RSS por palabra clave y lista de fuentes.

    Si `when_days` está definido (ej. `2` para monitoreo diario), usa el operador `when:2d`.
    En caso contrario, particiona la búsqueda mes a mes con `after:` y `before:` desde
    `max(start_date, 2023-12-10)` hasta `end_date`.
    """
    clean_kw = clean_text(keyword)
    if not clean_kw:
        return [], ["La palabra clave está vacía."]

    today = date.today()
    effective_end = end_date or today
    effective_start = max(start_date, CUTOFF_DATE)

    target_sources = sources if sources else [{"Organismo/Medio": "", "Dominio": ""}]
    all_results: list[dict[str, str]] = []
    domain_hints: dict[str, str] = {}
    warnings: list[str] = []

    session = requests.Session()

    if when_days is not None and when_days > 0:
        min_date = max(today - timedelta(days=when_days), CUTOFF_DATE)
        total_steps = len(target_sources)
        for idx, src in enumerate(target_sources, start=1):
            domain = src.get("Dominio", "").strip()
            name = src.get("Organismo/Medio", "").strip() or domain
            site_clause = f" site:{domain}" if domain else ""
            query = f"{clean_kw}{site_clause} when:{when_days}d"

            if progress_callback:
                progress_callback(
                    idx, total_steps, f"Google News: {name} (últimos {when_days}d)"
                )

            batch, err, hit_429 = _fetch_rss_query(
                query=query,
                session=session,
                source_name=name,
                min_date=min_date,
                max_date=today,
            )
            for rec in batch:
                domain_hints[rec["Link"]] = domain
            all_results.extend(batch)
            if err:
                warnings.append(err)
            if hit_429:
                break
            if request_delay > 0 and idx < total_steps:
                time.sleep(request_delay)
    else:
        # Modo histórico particionado mes a mes
        monthly_ranges = generate_monthly_ranges(effective_start, effective_end)
        if not monthly_ranges:
            return [], [
                "El rango de fechas seleccionado es anterior al 10/12/2023 o inválido."
            ]

        total_steps = len(target_sources) * len(monthly_ranges)
        step = 0
        stop_due_to_429 = False

        for src in target_sources:
            if stop_due_to_429:
                break
            domain = src.get("Dominio", "").strip()
            name = src.get("Organismo/Medio", "").strip() or domain
            site_clause = f" site:{domain}" if domain else ""

            for chunk_start, chunk_end_excl in monthly_ranges:
                step += 1
                query = (
                    f"{clean_kw}{site_clause} "
                    f"after:{chunk_start.isoformat()} before:{chunk_end_excl.isoformat()}"
                )
                if progress_callback:
                    progress_callback(
                        step,
                        total_steps,
                        f"Google News: {name} ({chunk_start.strftime('%Y-%m')})",
                    )

                batch, err, hit_429 = _fetch_rss_query(
                    query=query,
                    session=session,
                    source_name=name,
                    min_date=effective_start,
                    max_date=effective_end,
                )
                for rec in batch:
                    domain_hints[rec["Link"]] = domain
                all_results.extend(batch)
                if err:
                    warnings.append(err)
                if hit_429:
                    stop_due_to_429 = True
                    break
                if request_delay > 0 and step < total_steps:
                    time.sleep(request_delay)

    if resolve_urls and all_results:
        all_results, resolve_warnings = _resolve_results_urls(
            all_results,
            domain_hints=domain_hints,
            progress_callback=progress_callback,
        )
        warnings.extend(resolve_warnings)

    return all_results, warnings
