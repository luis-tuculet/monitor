"""Normalización de URLs, dominios, fechas y deduplicación estricta."""

from __future__ import annotations

import html
import re
import unicodedata
from datetime import date, datetime
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import pandas as pd
from dateutil import parser as date_parser

from config import CUTOFF_DATE, RESULT_COLUMNS

# Parámetros de rastreo a eliminar en URLs
TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "gbraid",
        "wbraid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "ref_src",
        "ref_url",
    }
)

# Expresión regular para validar hostnames estándar (ej. ambito.com, argentina.gob.ar)
_HOSTNAME_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_GDELT_COMPACT_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?:T?\d{6}Z?)?$")


def clean_text(value: Any) -> str:
    """Limpia texto eliminando saltos de línea, entidades HTML y espacios redundantes."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def normalize_url(url: str) -> str:
    """Normaliza una URL eliminando parámetros de rastreo, fragmentos y barras finales.

    - Convierte esquema y dominio a minúsculas.
    - Elimina parámetros `utm_*`, `fbclid`, `gclid` y similares.
    - Elimina fragmentos (`#...`).
    - Elimina barras finales (`/`) del path.
    """
    if not url or not isinstance(url, str):
        return ""

    raw = url.strip()
    if not raw:
        return ""

    # Si no trae esquema, asumimos https para poder parsear correctamente
    if "://" not in raw:
        raw = f"https://{raw}"

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower().strip()
    if not netloc:
        return ""

    # Eliminar puerto por defecto si viene explícito
    if scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]
    elif scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]

    # Limpiar path: colapsar barras repetidas y quitar barra final
    path = re.sub(r"/{2,}", "/", parsed.path or "")
    path = path.rstrip("/")

    # Filtrar parámetros de rastreo conservando los demás en orden estable
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    filtered_query.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(filtered_query, doseq=True)

    return urlunparse((scheme, netloc, path, "", query, ""))


def normalize_domain(input_str: str) -> str:
    """Normaliza un dominio o URL completa para la configuración de fuentes.

    Ejemplos:
        - `infobae.com` -> `infobae.com`
        - `https://www.argentina.gob.ar/educacion/` -> `argentina.gob.ar/educacion`
        - `http://WWW.AMBITO.COM/economia/?utm_source=x` -> `ambito.com/economia`

    Lanza `ValueError` si el dominio está vacío o mal formado.
    """
    if not input_str or not isinstance(input_str, str):
        raise ValueError("El dominio o URL no puede estar vacío.")

    raw = input_str.strip()
    if not raw or any(ch.isspace() for ch in raw):
        raise ValueError(f"Dominio mal formado: '{input_str}'.")

    # Agregar esquema temporal si no existe para que urlparse extraiga netloc
    to_parse = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(to_parse)

    host = parsed.netloc.lower().strip()
    # Quitar credenciales o puerto si existieran
    if "@" in host:
        host = host.split("@", 1)[-1]
    if ":" in host:
        host = host.split(":", 1)[0]

    # Quitar prefijo www.
    if host.startswith("www."):
        host = host[4:]

    if not host or not _HOSTNAME_RE.match(host):
        raise ValueError(
            f"Dominio inválido: '{input_str}'. Ingresá un dominio válido (ej. ambito.com o argentina.gob.ar/economia)."
        )

    # Conservar subruta válida limpia (sin barra final ni duplicadas)
    path = re.sub(r"/{2,}", "/", parsed.path or "").strip("/")
    if path:
        return f"{host}/{path}"
    return host


def normalize_date(raw_date: Any, min_date: date = CUTOFF_DATE) -> str | None:
    """Convierte una fecha a formato estricto `YYYY-MM-DD`.

    Devuelve `None` si la fecha no puede interpretarse o es anterior a `min_date`
    (por defecto `2023-12-10`).
    """
    if raw_date is None:
        return None

    parsed_date: date | None = None

    if isinstance(raw_date, datetime):
        parsed_date = raw_date.date()
    elif isinstance(raw_date, date):
        parsed_date = raw_date
    else:
        text = str(raw_date).strip()
        if not text:
            return None

        # Formato compacto GDELT (ej. 20240115T143000Z o 20240115143000)
        match = _GDELT_COMPACT_RE.match(text)
        if match:
            try:
                parsed_date = date(
                    int(match.group(1)), int(match.group(2)), int(match.group(3))
                )
            except ValueError:
                return None
        else:
            try:
                parsed_dt = date_parser.parse(text, fuzzy=True)
                parsed_date = parsed_dt.date()
            except (ValueError, TypeError, OverflowError):
                return None

    if parsed_date is None or parsed_date < min_date:
        return None

    return parsed_date.strftime("%Y-%m-%d")


def normalize_record(
    record: dict[str, Any],
    min_date: date = CUTOFF_DATE,
    max_date: date | None = None,
) -> dict[str, str] | None:
    """Normaliza un registro individual a las 4 columnas obligatorias.

    Descarta registros sin Link válido, sin fecha válida o anteriores a `min_date`.
    """
    raw_date = (
        record.get("Fecha de Publicación")
        or record.get("fecha")
        or record.get("date")
        or record.get("published")
    )
    fecha = normalize_date(raw_date, min_date=min_date)
    if not fecha:
        return None

    if max_date is not None:
        record_date = date.fromisoformat(fecha)
        if record_date > max_date:
            return None

    raw_link = record.get("Link") or record.get("link") or record.get("url") or ""
    link = normalize_url(str(raw_link))
    if not link:
        return None

    titulo = clean_text(
        record.get("Título") or record.get("titulo") or record.get("title") or ""
    )
    if not titulo:
        titulo = "(Sin título)"

    fuente = clean_text(
        record.get("Organismo/Medio")
        or record.get("fuente")
        or record.get("source")
        or ""
    )
    if not fuente:
        host = urlparse(link).netloc.lower()
        fuente = host[4:] if host.startswith("www.") else host

    return {
        "Fecha de Publicación": fecha,
        "Título": titulo,
        "Organismo/Medio": fuente,
        "Link": link,
    }


def normalize_and_deduplicate(
    records: Iterable[dict[str, Any]],
    min_date: date = CUTOFF_DATE,
    max_date: date | None = None,
) -> pd.DataFrame:
    """Normaliza una colección de resultados y elimina duplicados internos por URL.

    Retorna un DataFrame con exactamente las 4 columnas definidas en `RESULT_COLUMNS`,
    ordenado por `Fecha de Publicación` descendente.
    """
    seen_urls: set[str] = set()
    cleaned: list[dict[str, str]] = []

    for item in records:
        norm = normalize_record(item, min_date=min_date, max_date=max_date)
        if not norm:
            continue
        url_key = norm["Link"]
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)
        cleaned.append(norm)

    if not cleaned:
        return pd.DataFrame(columns=RESULT_COLUMNS)

    df = pd.DataFrame(cleaned, columns=RESULT_COLUMNS)
    df = df.sort_values(by="Fecha de Publicación", ascending=False).reset_index(
        drop=True
    )
    return df


_SPANISH_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "al", "con", "de", "del", "el", "en", "es", "la", "las", "lo",
        "los", "o", "para", "por", "que", "se", "sin", "su", "sus", "un",
        "una", "unas", "unos", "y",
    }
)


def _strip_accents_lower(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    no_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", no_accents.lower()).strip()


def matches_keyword_relevance(text: str, keyword: str) -> bool:
    """Verifica que un resultado (título + resumen/snippet) sea realmente coherente con la búsqueda.

    - Soporta frases exactas entre comillas (`"comedores comunitarios"`).
    - Soporta operador `OR` entre términos o frases.
    - Para búsquedas de varias palabras sin comillas, exige que aparezcan TODOS los términos
      significativos (ignorando acentos, mayúsculas y conectores cortos en español).
    """
    norm_text = _strip_accents_lower(clean_text(text))
    raw_kw = clean_text(keyword)
    if not norm_text or not raw_kw:
        return False

    # Separar por operador booleano OR si el usuario lo utilizó
    or_branches = [b.strip() for b in re.split(r"\s+OR\s+", raw_kw) if b.strip()]
    if not or_branches:
        return False

    for branch in or_branches:
        # Extraer frases exactas entre comillas dentro de la rama
        quoted_phrases = re.findall(r'"([^"]+)"', branch)
        remainder = re.sub(r'"[^"]+"', " ", branch)

        all_phrases_ok = all(
            _strip_accents_lower(phrase) in norm_text
            for phrase in quoted_phrases
            if phrase.strip()
        )
        if not all_phrases_ok:
            continue

        # Extraer palabras significativas fuera de comillas
        tokens = [
            _strip_accents_lower(tok)
            for tok in re.findall(r"[a-zA-ZáéíóúÁÉÍÓÚñÑüÜ0-9]+", remainder)
        ]
        sig_tokens = [
            t for t in tokens if len(t) >= 3 and t not in _SPANISH_STOPWORDS
        ]
        if not sig_tokens and not quoted_phrases:
            # Si solo había palabras muy cortas (ej. "IVA"), exigirlas tal cual
            sig_tokens = [t for t in tokens if t]

        if all(tok in norm_text for tok in sig_tokens):
            return True

    return False


def filter_duplicates_against_existing(
    records: Iterable[dict[str, Any]] | pd.DataFrame,
    existing_links: Iterable[str],
    min_date: date = CUTOFF_DATE,
) -> tuple[list[dict[str, str]], tuple[int, int]]:
    """Filtra registros nuevos comparando sus URLs normalizadas contra un conjunto existente.

    Args:
        records: Lista de diccionarios o DataFrame con resultados candidatos.
        existing_links: Iterable con los links actualmente almacenados en el Sheet.
        min_date: Fecha mínima permitida (por defecto `2023-12-10`).

    Returns:
        Tupla `(registros_nuevos, (registros_nuevos_insertados, registros_duplicados_omitidos))`.
    """
    existing_set: set[str] = {
        norm_u
        for u in existing_links
        if u and (norm_u := normalize_url(str(u)))
    }

    if isinstance(records, pd.DataFrame):
        iterable: Iterable[dict[str, Any]] = records.to_dict(orient="records")
    else:
        iterable = records

    new_records: list[dict[str, str]] = []
    seen_in_batch: set[str] = set()
    duplicates_count = 0

    for raw in iterable:
        norm = normalize_record(raw, min_date=min_date)
        if not norm:
            continue
        url_key = norm["Link"]
        if url_key in existing_set or url_key in seen_in_batch:
            duplicates_count += 1
            continue
        seen_in_batch.add(url_key)
        new_records.append(norm)

    return new_records, (len(new_records), duplicates_count)
