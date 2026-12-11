"""Motor gratuito directo contra el buscador oficial de Argentina.gob.ar (Apache Solr)."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Callable
from urllib.parse import quote, urljoin

import requests

from config import CUTOFF_DATE, HTTP_TIMEOUT, HTTP_USER_AGENT
from services.deduplicator import (
    clean_text,
    matches_keyword_relevance,
    normalize_date,
    normalize_record,
)

ARGENTINA_SEARCH_BASE: str = "https://www.argentina.gob.ar/buscar/"

_CARD_RE = re.compile(
    r'<li[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*class="[^"]*panel[^"]*"[^>]*>(.*?)</a>\s*</li>',
    re.S | re.I,
)
_H2_RE = re.compile(r"<h2[^>]*>(.*?)</h2>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_META_PUB_RE = re.compile(
    r'<meta[^>]+(?:property|name)="(?:article:published_time|article:modified_time|dcterms\.date)"[^>]+content="([^"]+)"',
    re.I,
)
_TIME_DT_RE = re.compile(r'<time[^>]+datetime="([^"]+)"', re.I)


def _strip_html(fragment: str) -> str:
    return clean_text(_TAG_RE.sub(" ", fragment))


def _fetch_article_date(
    url: str, min_date: date, session: requests.Session
) -> str | None:
    """Obtiene la fecha de publicación real desde los metadatos de la página oficial."""
    try:
        resp = session.get(
            url, headers={"User-Agent": HTTP_USER_AGENT}, timeout=HTTP_TIMEOUT
        )
        if not resp.ok:
            return None
        html_text = resp.text
        meta_m = _META_PUB_RE.search(html_text)
        if meta_m:
            norm = normalize_date(meta_m.group(1), min_date=min_date)
            if norm:
                return norm
        time_m = _TIME_DT_RE.search(html_text)
        if time_m:
            norm = normalize_date(time_m.group(1), min_date=min_date)
            if norm:
                return norm
    except requests.RequestException:
        return None
    return None


def search_argentina_gob(
    keyword: str,
    sources: list[dict[str, str]],
    start_date: date = CUTOFF_DATE,
    end_date: date | None = None,
    when_days: int | None = None,
    max_pages: int = 2,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Busca directamente en el buscador oficial de `argentina.gob.ar`.

    Solo se ejecuta si entre las fuentes seleccionadas hay al menos un dominio
    de `argentina.gob.ar` (raíz o ministerios/subrutas). Devuelve enlaces directos
    y verifica la fecha de publicación real de cada página contra el corte 2023-12-10.
    """
    arg_sources = [
        s for s in sources if "argentina.gob.ar" in s.get("Dominio", "").lower()
    ]
    if not arg_sources:
        return [], []

    clean_kw = clean_text(keyword)
    if not clean_kw:
        return [], []

    today = date.today()
    effective_end = end_date or today
    if when_days is not None and when_days > 0:
        effective_start = max(today - timedelta(days=when_days), CUTOFF_DATE)
    else:
        effective_start = max(start_date, CUTOFF_DATE)

    if effective_start > effective_end:
        return [], []

    # Determinar si el usuario pidió solo subrutas específicas o todo argentina.gob.ar
    include_all_arg = any(
        s.get("Dominio", "").strip().lower() == "argentina.gob.ar"
        for s in arg_sources
    )
    subpath_sources = [
        s
        for s in arg_sources
        if "/" in s.get("Dominio", "").strip().lower()
    ]

    candidates: dict[str, tuple[str, str]] = {}  # url -> (title, source_name)
    warnings: list[str] = []
    session = requests.Session()

    # Consultar tanto orden por relevancia como por fecha descendente
    search_url = f"{ARGENTINA_SEARCH_BASE}{quote(clean_kw)}"
    queries_to_run: list[tuple[str, dict[str, str | int]]] = []
    for page in range(max_pages):
        queries_to_run.append(("relevancia", {"page": page}))
    queries_to_run.append(("más recientes", {"solrsort": "ds_created desc", "page": 0}))

    total_fetch_steps = len(queries_to_run)
    for idx, (mode_label, params) in enumerate(queries_to_run, start=1):
        if progress_callback:
            progress_callback(
                idx,
                total_fetch_steps,
                f"Argentina.gob.ar oficial ({mode_label}, pág. {int(params['page']) + 1})",
            )
        try:
            resp = session.get(
                search_url,
                params=params,
                headers={"User-Agent": HTTP_USER_AGENT},
                timeout=HTTP_TIMEOUT,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            warnings.append(f"Error al consultar argentina.gob.ar/buscar: {exc}")
            break

        cards = _CARD_RE.findall(resp.text)
        if not cards:
            continue

        for raw_href, card_html in cards:
            full_url = urljoin("https://www.argentina.gob.ar", raw_href.strip())
            url_lower = full_url.lower()

            # Filtrar por subruta si el usuario no seleccionó argentina.gob.ar raíz
            matched_source_name = "Argentina.gob.ar"
            matched_sub = None
            for sub in subpath_sources:
                if sub["Dominio"].lower() in url_lower:
                    matched_sub = sub
                    break

            if matched_sub:
                matched_source_name = matched_sub.get("Organismo/Medio", "Argentina.gob.ar")
            elif not include_all_arg:
                continue

            h2_m = _H2_RE.search(card_html)
            title = _strip_html(h2_m.group(1)) if h2_m else _strip_html(card_html)[:160]
            card_full_text = _strip_html(card_html)

            # Filtro estricto de coherencia contra el título y snippet de la tarjeta oficial
            if not matches_keyword_relevance(card_full_text, clean_kw):
                continue

            if full_url not in candidates and title:
                candidates[full_url] = (title, matched_source_name)

    if not candidates:
        return [], warnings

    # Verificar la fecha de publicación real de cada resultado en paralelo
    candidate_items = list(candidates.items())[:35]
    results: list[dict[str, str]] = []
    total_cands = len(candidate_items)

    def _resolve_one(item: tuple[str, tuple[str, str]]) -> dict[str, str] | None:
        url, (title, src_name) = item
        with requests.Session() as s:
            pub_date = _fetch_article_date(url, min_date=effective_start, session=s)
        if not pub_date:
            return None
        return normalize_record(
            {
                "Fecha de Publicación": pub_date,
                "Título": title,
                "Organismo/Medio": src_name,
                "Link": url,
            },
            min_date=effective_start,
            max_date=effective_end,
        )

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(_resolve_one, item) for item in candidate_items]
        for done_idx, future in enumerate(as_completed(futures), start=1):
            if progress_callback:
                progress_callback(
                    done_idx,
                    total_cands,
                    f"Verificando fechas oficiales en argentina.gob.ar ({done_idx}/{total_cands})...",
                )
            try:
                rec = future.result()
                if rec:
                    results.append(rec)
            except Exception:
                continue

    return results, warnings
