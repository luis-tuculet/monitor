"""Motor Google Custom Search JSON API (capa gratuita 100 req/día) para dominios .gob.ar."""

from __future__ import annotations

import os
import re
from datetime import date, timedelta
from typing import Any, Callable

import requests

from config import (
    CUTOFF_DATE,
    GOOGLE_CSE_API_URL,
    GOOGLE_CSE_DAILY_LIMIT,
    HTTP_TIMEOUT,
    HTTP_USER_AGENT,
)
from services.deduplicator import clean_text, normalize_date, normalize_record

_META_DATE_KEYS: tuple[str, ...] = (
    "article:published_time",
    "og:published_time",
    "pubdate",
    "publishdate",
    "date",
    "dc.date",
    "dc.date.issued",
    "dcterms.issued",
    "dcterms.created",
    "article:modified_time",
    "og:updated_time",
)
_SNIPPET_DATE_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/20\d{2}|\d{1,2}\s+de\s+[a-zA-Záéíóú]+\s+de\s+20\d{2}|[A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2})\b"
)


def _extract_item_date(item: dict[str, Any], min_date: date) -> str | None:
    """Extrae la fecha de publicación desde pagemap/metatags o el snippet de Google CSE."""
    pagemap = item.get("pagemap") or {}
    metatags = pagemap.get("metatags") or []
    for meta in metatags:
        if not isinstance(meta, dict):
            continue
        lower_meta = {k.lower(): v for k, v in meta.items()}
        for key in _META_DATE_KEYS:
            val = lower_meta.get(key)
            if val:
                norm = normalize_date(val, min_date=min_date)
                if norm:
                    return norm

    # Revisar newsarticle / article / webpage en pagemap
    for section in ("newsarticle", "article", "webpage"):
        entries = pagemap.get(section) or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for field in ("datepublished", "datecreated", "datemodified"):
                val = entry.get(field)
                if val:
                    norm = normalize_date(val, min_date=min_date)
                    if norm:
                        return norm

    # Último recurso: buscar fecha explícita en el snippet
    snippet = str(item.get("snippet") or "")
    match = _SNIPPET_DATE_RE.search(snippet)
    if match:
        norm = normalize_date(match.group(1), min_date=min_date)
        if norm:
            return norm

    return None


def search_custom_search(
    keyword: str,
    sources: list[dict[str, str]] | None = None,
    start_date: date = CUTOFF_DATE,
    end_date: date | None = None,
    when_days: int | None = None,
    api_key: str | None = None,
    cx: str | None = None,
    max_requests: int = 20,
    pages_per_source: int = 2,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Consulta Google Custom Search API enfocada en dominios `.gob.ar`.

    Maneja el límite gratuito de 100 consultas diarias sin interrumpir la ejecución.
    """
    resolved_key = (api_key or os.getenv("GOOGLE_CSE_API_KEY", "")).strip()
    resolved_cx = (cx or os.getenv("GOOGLE_CSE_CX", "")).strip()

    if not resolved_key or not resolved_cx:
        return [], [
            "Google Custom Search omitido: faltan GOOGLE_CSE_API_KEY y/o GOOGLE_CSE_CX."
        ]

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
        return [], ["El rango de fechas para Google Custom Search es inválido."]

    # Enfocar exclusivamente en dominios .gob.ar
    gob_sources = [
        src
        for src in (sources or [])
        if ".gob.ar" in src.get("Dominio", "").lower()
    ]
    if not gob_sources:
        gob_sources = [{"Organismo/Medio": "Organismos .gob.ar", "Dominio": "gob.ar"}]

    request_budget = max(1, min(max_requests, GOOGLE_CSE_DAILY_LIMIT))
    pages_per_src = max(1, min(pages_per_source, 10))
    requests_made = 0
    quota_exceeded = False

    all_results: list[dict[str, str]] = []
    warnings: list[str] = []
    session = requests.Session()

    # Filtro de fechas en formato Google CSE: sort=date:r:YYYYMMDD:YYYYMMDD
    date_sort = (
        f"date:r:{effective_start.strftime('%Y%m%d')}:{effective_end.strftime('%Y%m%d')}"
    )
    total_planned = min(len(gob_sources) * pages_per_src, request_budget)

    for src in gob_sources:
        if requests_made >= request_budget or quota_exceeded:
            break

        domain = src.get("Dominio", "").strip()
        name = src.get("Organismo/Medio", "").strip() or domain
        query = f"{clean_kw} site:{domain}"

        for page_idx in range(pages_per_src):
            if requests_made >= request_budget or quota_exceeded:
                break

            start_index = page_idx * 10 + 1
            requests_made += 1

            if progress_callback:
                progress_callback(
                    requests_made,
                    total_planned,
                    f"Google CSE (.gob.ar): {name} (pág. {page_idx + 1})",
                )

            params: dict[str, str | int] = {
                "key": resolved_key,
                "cx": resolved_cx,
                "q": query,
                "start": start_index,
                "num": 10,
                "gl": "ar",
                "lr": "lang_es",
                "sort": date_sort,
            }
            if when_days is not None and when_days > 0:
                params["dateRestrict"] = f"d{when_days}"

            try:
                resp = session.get(
                    GOOGLE_CSE_API_URL,
                    params=params,
                    headers={"User-Agent": HTTP_USER_AGENT},
                    timeout=HTTP_TIMEOUT,
                )
            except requests.RequestException as exc:
                warnings.append(f"Error de red en Google CSE para '{domain}': {exc}")
                break

            if resp.status_code == 429:
                quota_exceeded = True
                warnings.append(
                    "Se alcanzó el límite diario gratuito de Google Custom Search (100 req/día). "
                    "Se conservan los resultados obtenidos hasta el momento."
                )
                break

            if resp.status_code == 403:
                try:
                    err_body = resp.json()
                    reason = (
                        err_body.get("error", {})
                        .get("errors", [{}])[0]
                        .get("reason", "")
                    )
                except ValueError:
                    reason = ""
                if reason in {"dailyLimitExceeded", "rateLimitExceeded", "quotaExceeded"}:
                    quota_exceeded = True
                    warnings.append(
                        "Cuota diaria de Google Custom Search agotada (100 req/día). "
                        "La búsqueda continuó con los demás motores sin errores."
                    )
                else:
                    warnings.append(
                        f"Google CSE devolvió HTTP 403 para '{domain}'. Verificá tu API Key y CX."
                    )
                break

            if not resp.ok:
                warnings.append(
                    f"Google CSE devolvió HTTP {resp.status_code} para '{domain}'."
                )
                break

            try:
                payload = resp.json()
            except ValueError:
                warnings.append(f"Respuesta no válida de Google CSE para '{domain}'.")
                break

            items = payload.get("items") or []
            if not items:
                break

            for item in items:
                fecha = _extract_item_date(item, min_date=effective_start)
                if not fecha:
                    # Respetar corte histórico estricto: si no hay fecha verificable >= 2023-12-10, descartar
                    continue
                record = normalize_record(
                    {
                        "Fecha de Publicación": fecha,
                        "Título": item.get("title", ""),
                        "Organismo/Medio": name,
                        "Link": item.get("link", ""),
                    },
                    min_date=effective_start,
                    max_date=effective_end,
                )
                if record:
                    all_results.append(record)

            # Si vinieron menos de 10 resultados, no hay más páginas para esta fuente
            if len(items) < 10:
                break

    if requests_made >= request_budget and not quota_exceeded and len(gob_sources) * pages_per_src > request_budget:
        warnings.append(
            f"Google CSE alcanzó el tope configurado para esta búsqueda ({request_budget} solicitudes) "
            "para resguardar la cuota gratuita de 100 req/día."
        )

    return all_results, warnings
