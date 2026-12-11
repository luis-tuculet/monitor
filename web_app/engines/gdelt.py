"""Motor de búsqueda gratuito basado en GDELT DOC 2.0 API filtrado por Argentina."""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Callable

import requests

from config import (
    CUTOFF_DATE,
    GDELT_DOC_API_URL,
    GDELT_MAX_RECORDS,
    GDELT_MIN_DATETIME,
    HTTP_TIMEOUT,
    HTTP_USER_AGENT,
)
from services.deduplicator import clean_text, normalize_record


def _extract_host(domain_or_path: str) -> str:
    """Extrae el host sin subrutas para el operador `domain:` de GDELT."""
    cleaned = domain_or_path.strip().lower()
    if "/" in cleaned:
        return cleaned.split("/", 1)[0]
    return cleaned


def _format_gdelt_datetime(d: date, end_of_day: bool = False) -> str:
    suffix = "235959" if end_of_day else "000000"
    formatted = f"{d.strftime('%Y%m%d')}{suffix}"
    return max(formatted, GDELT_MIN_DATETIME)


def search_gdelt(
    keyword: str,
    sources: list[dict[str, str]] | None = None,
    start_date: date = CUTOFF_DATE,
    end_date: date | None = None,
    when_days: int | None = None,
    max_records: int = GDELT_MAX_RECORDS,
    request_delay: float = 5.5,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Consulta la API pública GDELT DOC 2.0 filtrando por `sourcecountry:AR`.

    Respeta el corte histórico estricto al `2023-12-10` (`20231210000000`).
    """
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
        return [], ["El rango de fechas para GDELT es inválido."]

    # Construir mapa de host -> lista de fuentes (para conservar nombre legible y filtrar subruta)
    host_to_sources: dict[str, list[dict[str, str]]] = {}
    unique_hosts: list[str] = []
    if sources:
        for src in sources:
            dom = src.get("Dominio", "").strip().lower()
            if not dom:
                continue
            host = _extract_host(dom)
            if host not in host_to_sources:
                host_to_sources[host] = []
                unique_hosts.append(host)
            host_to_sources[host].append(src)

    # Dividir hosts en lotes para minimizar solicitudes (GDELT limita a 1 req cada 5s)
    batch_size = 10
    host_batches: list[list[str]] = (
        [
            unique_hosts[i : i + batch_size]
            for i in range(0, len(unique_hosts), batch_size)
        ]
        if unique_hosts
        else [[]]
    )

    all_results: list[dict[str, str]] = []
    warnings: list[str] = []
    session = requests.Session()
    total_batches = len(host_batches)

    for idx, host_batch in enumerate(host_batches, start=1):
        query_parts = [clean_kw, "sourcecountry:AR"]
        if host_batch:
            if len(host_batch) == 1:
                query_parts.append(f"domain:{host_batch[0]}")
            else:
                or_clause = " OR ".join(f"domain:{h}" for h in host_batch)
                query_parts.append(f"({or_clause})")

        query = " ".join(query_parts)
        params: dict[str, str | int] = {
            "query": query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": min(max_records, GDELT_MAX_RECORDS),
            "sort": "DateDesc",
            "startdatetime": _format_gdelt_datetime(effective_start, end_of_day=False),
            "enddatetime": _format_gdelt_datetime(effective_end, end_of_day=True),
        }

        if progress_callback:
            label = ", ".join(host_batch[:2]) if host_batch else "Argentina (general)"
            progress_callback(idx, total_batches, f"GDELT: {label}")

        resp = None
        for attempt in range(2):
            try:
                resp = session.get(
                    GDELT_DOC_API_URL,
                    params=params,
                    headers={"User-Agent": HTTP_USER_AGENT},
                    timeout=max(HTTP_TIMEOUT, 35),
                )
                if resp.status_code == 429 and attempt == 0:
                    if progress_callback:
                        progress_callback(
                            idx,
                            total_batches,
                            "GDELT solicitó pausa de 6s (límite 1 req/5s), reintentando...",
                        )
                    time.sleep(6.0)
                    continue
                break
            except requests.RequestException as exc:
                warnings.append(
                    f"Error al consultar GDELT (lote {idx}/{total_batches}): {exc}"
                )
                resp = None
                break

        if resp is None:
            continue

        if resp.status_code == 429:
            warnings.append(
                "GDELT alcanzó el límite temporal de solicitudes (HTTP 429: máximo 1 consulta cada 5 segundos). "
                "Esperá unos segundos antes de reintentar."
            )
            break

        try:
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            warnings.append(f"Error HTTP en GDELT (lote {idx}/{total_batches}): {exc}")
            continue
        except ValueError:
            text_preview = resp.text.strip()[:160]
            if text_preview:
                warnings.append(f"GDELT devolvió respuesta no JSON: {text_preview}")
            continue

        articles = data.get("articles") or []
        for art in articles:
            url = art.get("url", "")
            art_domain = str(art.get("domain", "")).lower().strip()
            if art_domain.startswith("www."):
                art_domain = art_domain[4:]

            # Resolver nombre legible y verificar subruta si el usuario filtró por una sección específica
            matched_name = art_domain
            if art_domain in host_to_sources:
                candidates = host_to_sources[art_domain]
                url_lower = url.lower()
                subpath_matched = None
                for cand in candidates:
                    dom_rule = cand.get("Dominio", "").lower()
                    if dom_rule in url_lower:
                        subpath_matched = cand
                        break
                if subpath_matched:
                    matched_name = subpath_matched.get("Organismo/Medio", art_domain)
                else:
                    # Si todas las reglas para este host tenían subruta específica y ninguna coincidió, omitir
                    if all("/" in c.get("Dominio", "") for c in candidates):
                        continue
                    matched_name = candidates[0].get("Organismo/Medio", art_domain)

            record = normalize_record(
                {
                    "Fecha de Publicación": art.get("seendate", ""),
                    "Título": art.get("title", ""),
                    "Organismo/Medio": matched_name,
                    "Link": url,
                },
                min_date=effective_start,
                max_date=effective_end,
            )
            if record:
                all_results.append(record)

        if request_delay > 0 and idx < total_batches:
            time.sleep(request_delay)

    return all_results, warnings
