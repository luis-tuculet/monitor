"""Integración con Google Drive API v3 y Google Sheets vía OAuth 2.0 / Service Account."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

import gspread
import pandas as pd
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from config import (
    CREDENTIALS_FILE,
    DEFAULT_SOURCES,
    GOOGLE_SCOPES,
    RESULT_COLUMNS,
    SHEET_HEADERS,
    SHEET_KEYWORDS,
    SHEET_RESULTS,
    SHEET_SOURCES,
    SOURCE_TYPES,
    TOKEN_FILE,
)
from services.deduplicator import (
    clean_text,
    filter_duplicates_against_existing,
    normalize_domain,
    normalize_url,
)

# Regex para extraer IDs de Google Sheets y Carpetas de Google Drive
_SHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_FOLDER_ID_RE = re.compile(r"/folders/([a-zA-Z0-9-_]+)")
_RAW_ID_RE = re.compile(r"^[a-zA-Z0-9-_]{15,}$")


def extract_sheet_id(url: str) -> str:
    """Extrae el ID de un Google Sheet a partir de su URL estándar o ID directo.

    Lanza `ValueError` si no se puede identificar un ID válido.
    """
    if not url or not isinstance(url, str):
        raise ValueError("El enlace o ID del Google Sheet no puede estar vacío.")

    text = url.strip()
    match = _SHEET_ID_RE.search(text)
    if match:
        return match.group(1)

    if _RAW_ID_RE.match(text):
        return text

    raise ValueError(
        "No se pudo extraer el ID del Google Sheet. Pegá un enlace válido "
        "(ej. https://docs.google.com/spreadsheets/d/ID_DEL_SHEET/edit)."
    )


def extract_folder_id(url_or_id: str) -> str:
    """Extrae el ID de una carpeta de Google Drive a partir de su URL o ID directo."""
    if not url_or_id or not isinstance(url_or_id, str):
        raise ValueError("El enlace o ID de la carpeta de Drive no puede estar vacío.")

    text = url_or_id.strip()
    match = _FOLDER_ID_RE.search(text)
    if match:
        return match.group(1)

    # También soportar enlaces con ?id=...
    id_param = re.search(r"[?&]id=([a-zA-Z0-9-_]+)", text)
    if id_param:
        return id_param.group(1)

    if _RAW_ID_RE.match(text):
        return text

    raise ValueError(
        "No se pudo extraer el ID de la carpeta de Drive. Pegá un enlace válido "
        "(ej. https://drive.google.com/drive/folders/ID_CARPETA) o el ID directo."
    )


class GoogleWorkspaceService:
    """Cliente unificado para Google Sheets (gspread) y Google Drive API v3."""

    def __init__(self, creds: Credentials | service_account.Credentials) -> None:
        self.creds = creds
        self.gc = gspread.authorize(creds)
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    @classmethod
    def from_oauth(
        cls,
        credentials_path: str = CREDENTIALS_FILE,
        token_path: str = TOKEN_FILE,
        interactive: bool = True,
    ) -> "GoogleWorkspaceService":
        """Autentica mediante OAuth 2.0 (cuenta institucional del investigador)."""
        creds: Credentials | None = None
        token_file = Path(token_path)

        if token_file.exists():
            try:
                creds = Credentials.from_authorized_user_file(
                    str(token_file), GOOGLE_SCOPES
                )
            except Exception:
                creds = None

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                token_file.write_text(creds.to_json(), encoding="utf-8")
            except Exception:
                creds = None

        if not creds or not creds.valid:
            if not interactive:
                raise RuntimeError(
                    "No hay un token OAuth válido disponible para ejecución no interactiva."
                )
            cred_file = Path(credentials_path)
            if not cred_file.exists():
                raise FileNotFoundError(
                    f"No se encontró el archivo '{credentials_path}'. "
                    "Consultá el README.md para descargarlo desde Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(cred_file), GOOGLE_SCOPES
            )
            creds = flow.run_local_server(port=0, prompt="consent")
            token_file.write_text(creds.to_json(), encoding="utf-8")

        return cls(creds)

    @classmethod
    def from_service_account_json(cls, json_str_or_path: str) -> "GoogleWorkspaceService":
        """Autentica mediante Service Account (ideal para GitHub Actions / cron)."""
        text = json_str_or_path.strip()
        if text.startswith("{"):
            info = json.loads(text)
            creds = service_account.Credentials.from_service_account_info(
                info, scopes=GOOGLE_SCOPES
            )
        else:
            creds = service_account.Credentials.from_service_account_file(
                text, scopes=GOOGLE_SCOPES
            )
        return cls(creds)

    @classmethod
    def from_oauth_token_json(cls, token_json_str: str) -> "GoogleWorkspaceService":
        """Autentica a partir de un token OAuth serializado en JSON (variable de entorno)."""
        info = json.loads(token_json_str)
        creds = Credentials.from_authorized_user_info(info, GOOGLE_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        return cls(creds)

    @classmethod
    def from_environment(cls) -> "GoogleWorkspaceService":
        """Inicializa credenciales automáticamente para entornos CI/CD o locales."""
        sa_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        if sa_json:
            return cls.from_service_account_json(sa_json)

        oauth_token = os.getenv("GOOGLE_OAUTH_TOKEN_JSON", "").strip()
        if oauth_token:
            return cls.from_oauth_token_json(oauth_token)

        return cls.from_oauth(interactive=False)

    def get_user_info(self) -> dict[str, str]:
        """Obtiene el nombre y correo de la cuenta autenticada."""
        try:
            about = (
                self.drive.about()
                .get(fields="user(displayName,emailAddress)")
                .execute()
            )
            user = about.get("user", {})
            return {
                "name": user.get("displayName", ""),
                "email": user.get("emailAddress", ""),
            }
        except Exception:
            return {"name": "", "email": ""}

    # ------------------------------------------------------------------
    # Validación e inicialización del Sheet General
    # ------------------------------------------------------------------
    def validate_sheet(self, sheet_id: str) -> dict[str, Any]:
        """Verifica permisos de lectura/escritura y la estructura de pestañas del Sheet."""
        try:
            file_meta = (
                self.drive.files()
                .get(
                    fileId=sheet_id,
                    fields="id,name,mimeType,capabilities(canEdit)",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except HttpError as exc:
            raise PermissionError(
                f"No se pudo acceder al Google Sheet (HTTP {exc.resp.status}). "
                "Verificá el enlace y que tu cuenta tenga permisos en el Drive compartido."
            ) from exc

        can_edit = bool(file_meta.get("capabilities", {}).get("canEdit", False))
        spreadsheet = self.gc.open_by_key(sheet_id)
        existing_tabs = [ws.title for ws in spreadsheet.worksheets()]
        required_tabs = [SHEET_RESULTS, SHEET_SOURCES, SHEET_KEYWORDS]
        missing_tabs = [t for t in required_tabs if t not in existing_tabs]

        return {
            "id": sheet_id,
            "title": file_meta.get("name", spreadsheet.title),
            "url": f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
            "can_edit": can_edit,
            "existing_tabs": existing_tabs,
            "missing_tabs": missing_tabs,
            "is_ready": can_edit and len(missing_tabs) == 0,
        }

    def initialize_sheet_structure(
        self, sheet_id: str, seed_default_sources: bool = True
    ) -> list[str]:
        """Crea las pestañas faltantes (`Resultados`, `Config_Fuentes`, `Config_Keywords`) y sus encabezados."""
        spreadsheet = self.gc.open_by_key(sheet_id)
        existing_titles = {ws.title for ws in spreadsheet.worksheets()}
        created_tabs: list[str] = []

        for tab_name, headers in SHEET_HEADERS.items():
            if tab_name not in existing_titles:
                ws = spreadsheet.add_worksheet(
                    title=tab_name, rows=1000, cols=max(len(headers), 6)
                )
                ws.update("A1", [headers], value_input_option="USER_ENTERED")
                created_tabs.append(tab_name)
                if tab_name == SHEET_SOURCES and seed_default_sources:
                    rows = [
                        [s["Organismo/Medio"], s["Dominio"], s["Tipo"]]
                        for s in DEFAULT_SOURCES
                    ]
                    if rows:
                        ws.append_rows(rows, value_input_option="USER_ENTERED")
            else:
                ws = spreadsheet.worksheet(tab_name)
                first_row = ws.row_values(1)
                if not first_row:
                    ws.update("A1", [headers], value_input_option="USER_ENTERED")

        return created_tabs

    # ------------------------------------------------------------------
    # Lectura y gestión de Config_Fuentes y Config_Keywords
    # ------------------------------------------------------------------
    def get_sources(self, sheet_id: str) -> list[dict[str, str]]:
        """Lee la lista de fuentes configuradas en `Config_Fuentes`."""
        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_SOURCES)
        rows = ws.get_all_values()
        if len(rows) <= 1:
            return []

        sources: list[dict[str, str]] = []
        seen_domains: set[str] = set()
        for row in rows[1:]:
            if len(row) < 2:
                continue
            nombre = clean_text(row[0])
            raw_domain = row[1].strip()
            tipo = clean_text(row[2]) if len(row) >= 3 else ""
            if not raw_domain:
                continue
            try:
                domain = normalize_domain(raw_domain)
            except ValueError:
                continue
            if domain in seen_domains:
                continue
            seen_domains.add(domain)
            if tipo not in SOURCE_TYPES:
                tipo = (
                    SOURCE_TYPES[0]
                    if ".gob.ar" in domain
                    else SOURCE_TYPES[1]
                )
            sources.append(
                {
                    "Organismo/Medio": nombre or domain,
                    "Dominio": domain,
                    "Tipo": tipo,
                }
            )
        return sources

    def add_source_to_sheet(
        self, sheet_id: str, nombre: str, dominio: str, tipo: str
    ) -> tuple[bool, str, str]:
        """Agrega una fuente a `Config_Fuentes` evitando dominios duplicados.

        Returns:
            `(agregado, mensaje, dominio_normalizado)`
        """
        clean_name = clean_text(nombre)
        if not clean_name:
            raise ValueError("El nombre del organismo o medio no puede estar vacío.")

        normalized_dom = normalize_domain(dominio)
        clean_tipo = tipo if tipo in SOURCE_TYPES else (
            SOURCE_TYPES[0] if ".gob.ar" in normalized_dom else SOURCE_TYPES[1]
        )

        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_SOURCES)
        rows = ws.get_all_values()

        existing_domains: set[str] = set()
        for row in rows[1:]:
            if len(row) >= 2 and row[1].strip():
                try:
                    existing_domains.add(normalize_domain(row[1]))
                except ValueError:
                    continue

        if normalized_dom in existing_domains:
            return (
                False,
                f"El dominio '{normalized_dom}' ya existe en Config_Fuentes.",
                normalized_dom,
            )

        ws.append_row(
            [clean_name, normalized_dom, clean_tipo],
            value_input_option="USER_ENTERED",
        )
        return (
            True,
            f"Fuente '{clean_name}' ({normalized_dom}) agregada correctamente a Config_Fuentes.",
            normalized_dom,
        )

    def get_keywords(self, sheet_id: str) -> list[str]:
        """Lee las palabras clave configuradas en `Config_Keywords`."""
        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_KEYWORDS)
        col_values = ws.col_values(1)
        keywords: list[str] = []
        seen: set[str] = set()
        for idx, val in enumerate(col_values):
            cleaned = clean_text(val)
            if not cleaned:
                continue
            if idx == 0 and cleaned.lower() in {"keyword", "keywords", "palabra clave", "palabras clave"}:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                keywords.append(cleaned)
        return keywords

    # ------------------------------------------------------------------
    # Lectura de Links existentes y volcado deduplicado en Resultados
    # ------------------------------------------------------------------
    def get_existing_links(self, sheet_id: str) -> set[str]:
        """Lee toda la columna `Link` de `Resultados` y devuelve un `set` normalizado."""
        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_RESULTS)
        headers = ws.row_values(1)

        link_col_idx = 4  # Columna D por defecto ("Link")
        for idx, header in enumerate(headers, start=1):
            if clean_text(header).lower() == "link":
                link_col_idx = idx
                break

        raw_links = ws.col_values(link_col_idx)[1:]  # Omitir encabezado
        return {
            norm
            for raw in raw_links
            if raw and (norm := normalize_url(raw))
        }

    def append_results_to_general_sheet(
        self,
        sheet_id: str,
        records: Iterable[dict[str, Any]] | pd.DataFrame,
    ) -> tuple[int, int]:
        """Verifica duplicados contra `Resultados` e inserta únicamente los registros nuevos.

        Returns:
            `(registros_nuevos_insertados, registros_duplicados_omitidos)`
        """
        existing_links = self.get_existing_links(sheet_id)
        new_records, (nuevos, duplicados) = filter_duplicates_against_existing(
            records=records,
            existing_links=existing_links,
        )

        if not new_records:
            return 0, duplicados

        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_RESULTS)

        # Garantizar encabezados si la hoja estuviera vacía
        if not ws.row_values(1):
            ws.update("A1", [RESULT_COLUMNS], value_input_option="USER_ENTERED")

        rows_to_append = [
            [rec[col] for col in RESULT_COLUMNS] for rec in new_records
        ]
        # Insertar en lotes para evitar límites de tamaño por petición
        batch_size = 500
        for start in range(0, len(rows_to_append), batch_size):
            ws.append_rows(
                rows_to_append[start : start + batch_size],
                value_input_option="USER_ENTERED",
            )

        return nuevos, duplicados

    # ------------------------------------------------------------------
    # Creación de nuevos Sheets en Drive Personal o Drive Compartido
    # ------------------------------------------------------------------
    def verify_folder_access(self, folder_id: str) -> dict[str, Any]:
        """Verifica acceso a una carpeta de Drive (incluyendo Unidades Compartidas)."""
        try:
            meta = (
                self.drive.files()
                .get(
                    fileId=folder_id,
                    fields="id,name,mimeType,driveId,capabilities(canAddChildren)",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except HttpError as exc:
            raise PermissionError(
                f"No se pudo acceder a la carpeta de Drive (HTTP {exc.resp.status})."
            ) from exc

        if meta.get("mimeType") != "application/vnd.google-apps.folder":
            raise ValueError("El ID proporcionado no corresponde a una carpeta de Google Drive.")

        return meta

    def create_spreadsheet_with_results(
        self,
        title: str,
        records: Iterable[dict[str, Any]] | pd.DataFrame,
        folder_id: str | None = None,
    ) -> dict[str, str]:
        """Crea un nuevo Google Sheet (en Drive personal o carpeta compartida) y carga los datos.

        Usa obligatoriamente `supportsAllDrives=True` para compatibilidad con Shared Drives.
        """
        clean_title = clean_text(title)
        if not clean_title:
            raise ValueError("El nombre del archivo no puede estar vacío.")

        file_metadata: dict[str, Any] = {
            "name": clean_title,
            "mimeType": "application/vnd.google-apps.spreadsheet",
        }
        if folder_id:
            file_metadata["parents"] = [folder_id]

        try:
            created = (
                self.drive.files()
                .create(
                    body=file_metadata,
                    fields="id,name,webViewLink",
                    supportsAllDrives=True,
                )
                .execute()
            )
        except HttpError as exc:
            raise RuntimeError(
                f"Error al crear el Google Sheet en Drive (HTTP {exc.resp.status}): {exc}"
            ) from exc

        new_sheet_id = created["id"]
        spreadsheet = self.gc.open_by_key(new_sheet_id)
        ws = spreadsheet.sheet1
        ws.update_title(SHEET_RESULTS)

        if isinstance(records, pd.DataFrame):
            rows_dicts = records.to_dict(orient="records")
        else:
            rows_dicts = list(records)

        values: list[list[str]] = [RESULT_COLUMNS]
        for rec in rows_dicts:
            values.append([str(rec.get(col, "")) for col in RESULT_COLUMNS])

        ws.update("A1", values, value_input_option="USER_ENTERED")

        return {
            "id": new_sheet_id,
            "name": created.get("name", clean_title),
            "url": created.get(
                "webViewLink",
                f"https://docs.google.com/spreadsheets/d/{new_sheet_id}/edit",
            ),
        }

    def list_shared_drive_files(
        self, folder_id: str, page_size: int = 20
    ) -> list[dict[str, Any]]:
        """Lista archivos dentro de una carpeta en Drive personal o compartido."""
        resp = (
            self.drive.files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false",
                fields="files(id,name,mimeType,webViewLink)",
                pageSize=page_size,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        return resp.get("files", [])


def add_source_to_sheet(
    sheet_id: str,
    nombre: str,
    dominio: str,
    tipo: str,
    service: GoogleWorkspaceService | None = None,
) -> tuple[bool, str, str]:
    """Función auxiliar de módulo para agregar una fuente a `Config_Fuentes`."""
    ws_service = service or GoogleWorkspaceService.from_oauth()
    return ws_service.add_source_to_sheet(
        sheet_id=sheet_id, nombre=nombre, dominio=dominio, tipo=tipo
    )
