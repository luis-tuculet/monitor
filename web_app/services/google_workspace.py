"""Integración con Google Drive API v3 y Google Sheets aislada por sesión de usuario web."""

from __future__ import annotations

import re
from typing import Any, Iterable

import gspread
import pandas as pd
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from config import (
    DEFAULT_SOURCES,
    RESULT_COLUMNS,
    SHEET_HEADERS,
    SHEET_KEYWORDS,
    SHEET_RESULTS,
    SHEET_SOURCES,
    SOURCE_TYPES,
)
from services.deduplicator import (
    clean_text,
    filter_duplicates_against_existing,
    normalize_domain,
    normalize_url,
)

_SHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_FOLDER_ID_RE = re.compile(r"/folders/([a-zA-Z0-9-_]+)")
_RAW_ID_RE = re.compile(r"^[a-zA-Z0-9-_]{15,}$")


def extract_sheet_id(url: str) -> str:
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
    if not url_or_id or not isinstance(url_or_id, str):
        raise ValueError("El enlace o ID de la carpeta de Drive no puede estar vacío.")
    text = url_or_id.strip()
    match = _FOLDER_ID_RE.search(text)
    if match:
        return match.group(1)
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
    """Cliente Google Sheets y Drive API v3 con credenciales aisladas en memoria por sesión.

    A diferencia de la versión local, nunca lee ni escribe `token.json` en disco.
    """

    def __init__(self, creds: Credentials) -> None:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        self.creds = creds
        self.gc = gspread.authorize(creds)
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    def validate_sheet(self, sheet_id: str) -> dict[str, Any]:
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
                f"No se pudo acceder al Google Sheet del proyecto (HTTP {exc.resp.status}). "
                "Verificá que tu cuenta tenga permisos sobre el archivo."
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
                if not ws.row_values(1):
                    ws.update("A1", [headers], value_input_option="USER_ENTERED")
        return created_tabs

    def get_sources(self, sheet_id: str) -> list[dict[str, str]]:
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
                tipo = SOURCE_TYPES[0] if ".gob.ar" in domain else SOURCE_TYPES[1]
            sources.append(
                {"Organismo/Medio": nombre or domain, "Dominio": domain, "Tipo": tipo}
            )
        return sources

    def add_source_to_sheet(
        self, sheet_id: str, nombre: str, dominio: str, tipo: str
    ) -> tuple[bool, str, str]:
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
            return False, f"El dominio '{normalized_dom}' ya existe en Config_Fuentes.", normalized_dom

        ws.append_row([clean_name, normalized_dom, clean_tipo], value_input_option="USER_ENTERED")
        return True, f"Fuente '{clean_name}' ({normalized_dom}) agregada a Config_Fuentes.", normalized_dom

    def get_existing_links(self, sheet_id: str) -> set[str]:
        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_RESULTS)
        headers = ws.row_values(1)

        link_col_idx = 4
        for idx, header in enumerate(headers, start=1):
            if clean_text(header).lower() == "link":
                link_col_idx = idx
                break

        raw_links = ws.col_values(link_col_idx)[1:]
        return {norm for raw in raw_links if raw and (norm := normalize_url(raw))}

    def append_results_to_general_sheet(
        self, sheet_id: str, records: Iterable[dict[str, Any]] | pd.DataFrame
    ) -> tuple[int, int]:
        existing_links = self.get_existing_links(sheet_id)
        new_records, (nuevos, duplicados) = filter_duplicates_against_existing(
            records=records, existing_links=existing_links
        )
        if not new_records:
            return 0, duplicados

        spreadsheet = self.gc.open_by_key(sheet_id)
        ws = spreadsheet.worksheet(SHEET_RESULTS)
        if not ws.row_values(1):
            ws.update("A1", [RESULT_COLUMNS], value_input_option="USER_ENTERED")

        rows_to_append = [[rec[col] for col in RESULT_COLUMNS] for rec in new_records]
        for start in range(0, len(rows_to_append), 500):
            ws.append_rows(
                rows_to_append[start : start + 500],
                value_input_option="USER_ENTERED",
            )
        return nuevos, duplicados

    def create_spreadsheet_with_results(
        self,
        title: str,
        records: Iterable[dict[str, Any]] | pd.DataFrame,
        folder_id: str | None = None,
    ) -> dict[str, str]:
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

        rows_dicts = records.to_dict(orient="records") if isinstance(records, pd.DataFrame) else list(records)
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
