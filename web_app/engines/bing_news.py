"""Motor de búsqueda gratuito basado en Bing News RSS con URLs directas al medio/organismo."""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse

import feedparser
import requests

from config import CUTOFF_DATE, HTTP_TIMEOUT, HTTP_USER_AGENT
from services.deduplicator import (
    clean_text,
    matches_keyword_relevance,
    normalize_record,
)

BING_NEWS_RSS_URL: str = "https://www.bing.com/news/search"


def _extract_direct_url(bing_link: str) -> str:
    """Extrae la URL directa del organismo o medio desde el parámetro `url=` de Bing News."""
    if not bing_link:
        return ""
    parsed = urlparse(bing_link)
    qs = parse_qs(parsed.query)
    if "url" in qs and qs["url"]:
        return qs["url"][0]
    return bing_link


def _extract_host(domain_or_path: str) -> str:
    cleaned = domain_or_path.strip().lower()
    if "/" in cleaned:
        return cleaned.split("/", 1)[0]
    return cleaned


def search_bing_news(
    keyword: str,
    sources: list[dict[str, str]],
    start_date: date = CUTOFF_DATE,
    end_date: date | None = None,
    when_days: int | None = None,
    request_delay: float = 0.2,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Consulta Bing News RSS (gratuito) devolviendo siempre el enlace real al medio u organismo."""
    clean_kw = clean_text(keyword)
    if not clean_kw:
        return [], ["La palabra clave está vacía."]

    today = date.today()
    effective_end = end_date or today
    if when_days is not None and when_days > 0:
        effective_start = max(today - timedelta(days=when_days), CUTOFF_DATE)
    else:
        effective_start = max(start_date, CUTOFF_DATE)

    if effective_start > effective_end:
        return [], ["El rango de fechas para Bing News es inválido."]

    target_sources = sources if sources else [{"Organismo/Medio": "", "Dominio": ""}]
    all_results: list[dict[str, str]] = []
    warnings: list[str] = []
    session = requests.Session()
    total = len(target_sources)

    for idx, src in enumerate(target_sources, start=1):
        domain = src.get("Dominio", "").strip()
        name = src.get("Organismo/Medio", "").strip() or domain
        host = _extract_host(domain) if domain else ""
        site_clause = f" site:{host}" if host else ""
        # Si son varias palabras sin comillas ni OR, encerrar en comillas para evitar ruido en Bing
        if " " in clean_kw and '"' not in clean_kw and " OR " not in clean_kw:
            bing_kw = f'"{clean_kw}"'
        else:
            bing_kw = clean_kw
        query = f"{bing_kw}{site_clause}"

        if progress_callback:
            progress_callback(idx, total, f"Bing News RSS: {name}")

        params: dict[str, str] = {
            "q": query,
            "format": "rss",
            "mkt": "es-AR",
            "setlang": "es",
        }
        if when_days is not None and when_days <= 1:
            params["qft"] = 'interval="7"'
        elif when_days is not None and when_days <= 7:
            params["qft"] = 'interval="8"'

        url = f"{BING_NEWS_RSS_URL}?{urlencode(params)}"
        try:
            resp = session.get(
                url,
                headers={"User-Agent": HTTP_USER_AGENT},
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            warnings.append(f"Bing News RSS error para '{name}': {exc}")
            continue

        feed = feedparser.parse(resp.content)
        for entry in feed.entries:
            direct_url = _extract_direct_url(entry.get("link", ""))
            if not direct_url:
                continue

            # Si el usuario especificó una subruta (ej. argentina.gob.ar/economia), priorizar coincidencia
            if "/" in domain and domain.lower() not in direct_url.lower():
                continue

            # Filtro estricto de coherencia: título + resumen deben coincidir con la búsqueda
            title_text = clean_text(entry.get("title", ""))
            summary_text = clean_text(entry.get("summary") or entry.get("description") or "")
            if not matches_keyword_relevance(f"{title_text} {summary_text}", clean_kw):
                continue

            record = normalize_record(
                {
                    "Fecha de Publicación": entry.get("published") or entry.get("updated") or "",
                    "Título": title_text,
                    "Organismo/Medio": name,
                    "Link": direct_url,
                },
                min_date=effective_start,
                max_date=effective_end,
            )
            if record:
                all_results.append(record)

        if request_delay > 0 and idx < total:
            time.sleep(request_delay)

    return all_results, warnings
