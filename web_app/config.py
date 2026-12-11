"""Configuración global de la aplicación Web Multiusuario (Monitor de Medios y Organismos Oficiales)."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

# Cargar .env si python-dotenv está disponible
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# --- Identidad oficial ---
APP_TITLE: str = "Monitor de Medios y Organismos Oficiales"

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

# --- Estructura del Google Sheet de cada Proyecto ---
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

# --- Roles RBAC ---
ROLE_ADMIN: str = "admin"
ROLE_DIRECTOR: str = "director"
ROLE_USER: str = "user"
GLOBAL_ROLES: tuple[str, ...] = (ROLE_ADMIN, ROLE_DIRECTOR, ROLE_USER)
PROJECT_ROLES: tuple[str, ...] = (ROLE_DIRECTOR, ROLE_USER)

ROLE_LABELS: dict[str, str] = {
    ROLE_ADMIN: "Administrador",
    ROLE_DIRECTOR: "Director de Proyecto",
    ROLE_USER: "Investigador",
}

# --- Autenticación Google OAuth 2.0 Web y Whitelist UNM ---
ALLOWED_DOMAINS: tuple[str, ...] = tuple(
    d.strip().lower()
    for d in os.getenv(
        "ALLOWED_DOMAINS",
        "unm.edu.ar,docentes.unm.edu.ar,alumnos.unm.edu.ar",
    ).split(",")
    if d.strip()
)

GOOGLE_OAUTH_CLIENT_ID: str = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
GOOGLE_OAUTH_CLIENT_SECRET: str = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
OAUTH_REDIRECT_URI: str = os.getenv("OAUTH_REDIRECT_URI", "http://localhost:8502/").strip()
APP_SECRET_KEY: str = os.getenv("APP_SECRET_KEY", "dev-insecure-change-me-in-prod").strip()
SUPERADMIN_EMAIL: str = os.getenv("SUPERADMIN_EMAIL", "").strip().lower()
DEV_AUTH_BYPASS: bool = os.getenv("DEV_AUTH_BYPASS", "false").strip().lower() in {
    "1",
    "true",
    "yes",
}

GOOGLE_SCOPES: list[str] = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# --- Base de datos SQLite ---
BASE_DIR: Path = Path(__file__).resolve().parent
DATABASE_PATH: str = os.getenv(
    "DATABASE_PATH", str(BASE_DIR / "data" / "monitor.db")
)

# --- Motores gratuitos disponibles (configurables por proyecto por Admin/Director) ---
DEFAULT_ENABLED_ENGINES: dict[str, bool] = {
    "argentina_gob": True,
    "bing_news": True,
    "gdelt": True,
    "google_news": True,
    "custom_search": False,
}

ENGINE_LABELS: dict[str, str] = {
    "argentina_gob": "Argentina.gob.ar (buscador oficial directo)",
    "bing_news": "Bing News RSS (enlaces directos)",
    "gdelt": "GDELT DOC 2.0 (sourcecountry:AR)",
    "google_news": "Google News RSS (particionado mes a mes)",
    "custom_search": "Google Custom Search API (.gob.ar, 100 req/día)",
}

# --- Configuración HTTP de motores ---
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

# --- Fuentes por defecto ---
DEFAULT_SOURCES: list[dict[str, str]] = [
    {"Organismo/Medio": "Argentina.gob.ar", "Dominio": "argentina.gob.ar", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "Casa Rosada", "Dominio": "casarosada.gob.ar", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "Boletín Oficial de la República Argentina", "Dominio": "boletinoficial.gob.ar", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "Ministerio de Economía", "Dominio": "argentina.gob.ar/economia", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "Ministerio de Capital Humano", "Dominio": "argentina.gob.ar/capital-humano", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "Ministerio de Salud", "Dominio": "argentina.gob.ar/salud", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "INDEC", "Dominio": "indec.gob.ar", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "BCRA", "Dominio": "bcra.gob.ar", "Tipo": SOURCE_TYPE_OFFICIAL},
    {"Organismo/Medio": "Infobae", "Dominio": "infobae.com", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "La Nación", "Dominio": "lanacion.com.ar", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "Clarín", "Dominio": "clarin.com", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "Ámbito Financiero", "Dominio": "ambito.com", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "El Cronista", "Dominio": "cronista.com", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "Página/12", "Dominio": "pagina12.com.ar", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "Perfil", "Dominio": "perfil.com", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "TN", "Dominio": "tn.com.ar", "Tipo": SOURCE_TYPE_MEDIA},
    {"Organismo/Medio": "Chequeado", "Dominio": "chequeado.com", "Tipo": SOURCE_TYPE_MEDIA},
]
