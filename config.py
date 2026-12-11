"""Configuración global del Monitor de Medios y Organismos Argentinos."""

from __future__ import annotations

import os
from datetime import date

# --- Corte histórico estricto ---
CUTOFF_DATE_STR: str = "2023-12-10"
CUTOFF_DATE: date = date(2023, 12, 10)
GDELT_MIN_DATETIME: str = "20231210000000"

# --- Columnas normalizadas obligatorias ---
RESULT_COLUMNS: list[str] = [
    "Fecha de Publicación",
    "Título",
    "Organismo/Medio",
    "Link",
]

# --- Estructura del Google Sheet General ---
SHEET_RESULTS: str = "Resultados"
SHEET_SOURCES: str = "Config_Fuentes"
SHEET_KEYWORDS: str = "Config_Keywords"

SHEET_HEADERS: dict[str, list[str]] = {
    SHEET_RESULTS: RESULT_COLUMNS,
    SHEET_SOURCES: ["Organismo/Medio", "Dominio", "Tipo"],
    SHEET_KEYWORDS: ["Keyword"],
}

# --- Tipos de fuente permitidos ---
SOURCE_TYPE_OFFICIAL: str = "Organismo Oficial (.gob.ar)"
SOURCE_TYPE_MEDIA: str = "Medio de Comunicación"
SOURCE_TYPES: list[str] = [SOURCE_TYPE_OFFICIAL, SOURCE_TYPE_MEDIA]

# --- Scopes y archivos de credenciales Google ---
GOOGLE_SCOPES: list[str] = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]
CREDENTIALS_FILE: str = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")
TOKEN_FILE: str = os.getenv("GOOGLE_TOKEN_FILE", "token.json")

# --- Configuración de motores de búsqueda gratuitos ---
HTTP_TIMEOUT: int = 20
HTTP_USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

GOOGLE_NEWS_RSS_URL: str = "https://news.google.com/rss/search"
GOOGLE_NEWS_PARAMS: dict[str, str] = {
    "hl": "es-419",
    "gl": "AR",
    "ceid": "AR:es-419",
}

GDELT_DOC_API_URL: str = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_MAX_RECORDS: int = 250

GOOGLE_CSE_API_URL: str = "https://www.googleapis.com/customsearch/v1"
GOOGLE_CSE_DAILY_LIMIT: int = 100

# --- Fuentes por defecto (cuando aún no se conectó el Sheet compartido) ---
DEFAULT_SOURCES: list[dict[str, str]] = [
    {
        "Organismo/Medio": "Argentina.gob.ar",
        "Dominio": "argentina.gob.ar",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "Casa Rosada",
        "Dominio": "casarosada.gob.ar",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "Boletín Oficial de la República Argentina",
        "Dominio": "boletinoficial.gob.ar",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "Ministerio de Economía",
        "Dominio": "argentina.gob.ar/economia",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "Ministerio de Capital Humano",
        "Dominio": "argentina.gob.ar/capital-humano",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "Ministerio de Salud",
        "Dominio": "argentina.gob.ar/salud",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "INDEC",
        "Dominio": "indec.gob.ar",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "BCRA",
        "Dominio": "bcra.gob.ar",
        "Tipo": SOURCE_TYPE_OFFICIAL,
    },
    {
        "Organismo/Medio": "Infobae",
        "Dominio": "infobae.com",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "La Nación",
        "Dominio": "lanacion.com.ar",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "Clarín",
        "Dominio": "clarin.com",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "Ámbito Financiero",
        "Dominio": "ambito.com",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "El Cronista",
        "Dominio": "cronista.com",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "Página/12",
        "Dominio": "pagina12.com.ar",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "Perfil",
        "Dominio": "perfil.com",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "TN",
        "Dominio": "tn.com.ar",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
    {
        "Organismo/Medio": "Chequeado",
        "Dominio": "chequeado.com",
        "Tipo": SOURCE_TYPE_MEDIA,
    },
]
