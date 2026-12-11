"""Interfaz principal en Streamlit del Monitor de Medios y Organismos Argentinos."""

from __future__ import annotations

import os
from datetime import date, datetime
from typing import Any

import pandas as pd
import streamlit as st

from config import (
    CUTOFF_DATE,
    DEFAULT_SOURCES,
    RESULT_COLUMNS,
    SOURCE_TYPE_MEDIA,
    SOURCE_TYPE_OFFICIAL,
    SOURCE_TYPES,
)
from engines.argentina_gob import search_argentina_gob
from engines.bing_news import search_bing_news
from engines.custom_search import search_custom_search
from engines.gdelt import search_gdelt
from engines.google_news import search_google_news
from services.deduplicator import (
    clean_text,
    normalize_and_deduplicate,
    normalize_domain,
    normalize_url,
)
from services.google_workspace import (
    GoogleWorkspaceService,
    extract_folder_id,
    extract_sheet_id,
)

st.set_page_config(
    page_title="Monitor de Medios y Organismos Argentinos",
    page_icon="🇦🇷",
    layout="wide",
)


# ----------------------------------------------------------------------
# Inicialización de estado de sesión
# ----------------------------------------------------------------------
def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "gws_service": None,
        "user_info": {},
        "sheet_url": "",
        "sheet_id": "",
        "sheet_status": None,
        "shared_folder_input": "",
        "shared_folder_id": "",
        "sheet_sources": [],
        "session_sources": [],
        "existing_links": set(),
        "search_results_df": pd.DataFrame(columns=RESULT_COLUMNS),
        "search_warnings": [],
        "last_keyword": "",
        "sources_feedback": [],
        "cse_api_key": os.getenv("GOOGLE_CSE_API_KEY", ""),
        "cse_cx": os.getenv("GOOGLE_CSE_CX", ""),
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _get_combined_sources() -> list[dict[str, str]]:
    """Combina fuentes del Sheet compartido (o por defecto) + fuentes de la sesión actual."""
    combined: list[dict[str, str]] = []
    seen: set[str] = set()

    if st.session_state["sheet_status"] and st.session_state["sheet_status"].get("is_ready"):
        base_sources = st.session_state["sheet_sources"]
        origin_label = "Sheet compartido"
    else:
        base_sources = DEFAULT_SOURCES
        origin_label = "Por defecto (sin Sheet)"

    for src in base_sources:
        dom = src["Dominio"]
        if dom not in seen:
            seen.add(dom)
            combined.append({**src, "Origen": origin_label})

    for src in st.session_state["session_sources"]:
        dom = src["Dominio"]
        if dom not in seen:
            seen.add(dom)
            combined.append({**src, "Origen": "Sesión actual"})

    return combined


def _refresh_sheet_data(service: GoogleWorkspaceService, sheet_id: str) -> None:
    """Recarga fuentes y links existentes desde el Sheet General conectado."""
    st.session_state["sheet_sources"] = service.get_sources(sheet_id)
    st.session_state["existing_links"] = service.get_existing_links(sheet_id)


# ----------------------------------------------------------------------
# Barra lateral: Configuración del Equipo
# ----------------------------------------------------------------------
def render_sidebar() -> None:
    with st.sidebar:
        st.header("⚙️ Configuración del Equipo")

        # 1. Autenticación OAuth 2.0
        st.subheader("1. Cuenta de Google")
        service: GoogleWorkspaceService | None = st.session_state["gws_service"]

        if service is None:
            st.info(
                "Iniciá sesión con tu cuenta institucional de Google para leer/escribir "
                "en el Sheet compartido y crear archivos en Drive."
            )
            if st.button("🔐 Iniciar sesión con Google", use_container_width=True):
                try:
                    with st.spinner("Abriendo autenticación OAuth 2.0 en el navegador..."):
                        svc = GoogleWorkspaceService.from_oauth(interactive=True)
                    st.session_state["gws_service"] = svc
                    st.session_state["user_info"] = svc.get_user_info()
                    st.success("Sesión iniciada correctamente.")
                    st.rerun()
                except FileNotFoundError as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(f"Error durante la autenticación OAuth 2.0: {exc}")
        else:
            user_info = st.session_state.get("user_info") or {}
            email = user_info.get("email") or "Cuenta conectada"
            st.success(f"Conectado como:\n**{email}**")
            if st.button("Cerrar sesión local", use_container_width=True):
                st.session_state["gws_service"] = None
                st.session_state["user_info"] = {}
                st.session_state["sheet_status"] = None
                st.session_state["sheet_sources"] = []
                st.session_state["existing_links"] = set()
                st.rerun()

        st.divider()

        # 2. Conexión al Sheet General
        st.subheader("2. Sheet General del Equipo")
        sheet_url = st.text_input(
            "URL o ID del Google Sheet compartido",
            value=st.session_state["sheet_url"],
            placeholder="https://docs.google.com/spreadsheets/d/...",
        )
        st.session_state["sheet_url"] = sheet_url

        if st.button("🔗 Conectar y Validar", use_container_width=True, type="primary"):
            if st.session_state["gws_service"] is None:
                st.warning("Primero debés iniciar sesión con Google.")
            else:
                try:
                    sid = extract_sheet_id(sheet_url)
                    with st.spinner("Validando permisos y estructura del Sheet..."):
                        status = st.session_state["gws_service"].validate_sheet(sid)
                    st.session_state["sheet_id"] = sid
                    st.session_state["sheet_status"] = status

                    if not status["can_edit"]:
                        st.error(
                            "Tenés acceso de lectura, pero no permisos de escritura en este Sheet."
                        )
                    elif status["missing_tabs"]:
                        st.warning(
                            f"Conectado a **{status['title']}**, pero faltan las pestañas: "
                            f"{', '.join(status['missing_tabs'])}."
                        )
                    else:
                        _refresh_sheet_data(st.session_state["gws_service"], sid)
                        st.success(f"Conectado y validado: **{status['title']}**")
                except Exception as exc:
                    st.session_state["sheet_status"] = None
                    st.error(f"No se pudo conectar al Sheet: {exc}")

        status = st.session_state.get("sheet_status")
        if status:
            if status["is_ready"]:
                st.caption(
                    f"✅ Sheet activo: [{status['title']}]({status['url']}) "
                    f"({len(st.session_state['sheet_sources'])} fuentes, "
                    f"{len(st.session_state['existing_links'])} links registrados)"
                )
            elif status["can_edit"] and status["missing_tabs"]:
                st.warning(
                    f"Faltan pestañas obligatorias: {', '.join(status['missing_tabs'])}"
                )
                if st.button(
                    "🛠️ Inicializar estructura automáticamente",
                    use_container_width=True,
                ):
                    try:
                        with st.spinner("Creando pestañas y encabezados..."):
                            created = st.session_state[
                                "gws_service"
                            ].initialize_sheet_structure(
                                st.session_state["sheet_id"],
                                seed_default_sources=True,
                            )
                            new_status = st.session_state[
                                "gws_service"
                            ].validate_sheet(st.session_state["sheet_id"])
                            st.session_state["sheet_status"] = new_status
                            _refresh_sheet_data(
                                st.session_state["gws_service"],
                                st.session_state["sheet_id"],
                            )
                        st.success(
                            f"Estructura inicializada correctamente. Pestañas creadas: {', '.join(created)}."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Error al inicializar el Sheet: {exc}")

        st.divider()

        # 3. Carpeta del Drive Compartido (opcional)
        st.subheader("3. Carpeta de Drive Compartido (opcional)")
        folder_input = st.text_input(
            "URL o ID de la carpeta del grupo",
            value=st.session_state["shared_folder_input"],
            placeholder="https://drive.google.com/drive/folders/...",
            help="Necesario para la Opción B: crear nuevos Sheets dentro de la carpeta compartida del grupo.",
        )
        st.session_state["shared_folder_input"] = folder_input
        if folder_input.strip():
            try:
                st.session_state["shared_folder_id"] = extract_folder_id(folder_input)
                st.caption(f"📁 ID de carpeta detectado: `{st.session_state['shared_folder_id']}`")
            except ValueError as exc:
                st.session_state["shared_folder_id"] = ""
                st.warning(str(exc))
        else:
            st.session_state["shared_folder_id"] = ""

        st.divider()

        # 4. Google Custom Search API (opcional, capa gratuita para .gob.ar)
        with st.expander("🔎 Google Custom Search (.gob.ar, opcional)"):
            st.caption(
                "Capa gratuita: 100 consultas/día. Se puede configurar aquí o vía "
                "variables de entorno `GOOGLE_CSE_API_KEY` y `GOOGLE_CSE_CX`."
            )
            st.session_state["cse_api_key"] = st.text_input(
                "GOOGLE_CSE_API_KEY",
                value=st.session_state["cse_api_key"],
                type="password",
            )
            st.session_state["cse_cx"] = st.text_input(
                "GOOGLE_CSE_CX",
                value=st.session_state["cse_cx"],
            )


# ----------------------------------------------------------------------
# Pestaña 1: Búsqueda y Curación
# ----------------------------------------------------------------------
def render_search_tab() -> None:
    st.subheader("🔍 Búsqueda y Curación de Información")
    st.caption(
        f"Corte histórico estricto: **{CUTOFF_DATE.strftime('%d/%m/%Y')}** "
        "(se descarta automáticamente cualquier publicación anterior)."
    )

    combined_sources = _get_combined_sources()
    source_labels = [
        f"{s['Organismo/Medio']} ({s['Dominio']})" for s in combined_sources
    ]
    label_to_source = dict(zip(source_labels, combined_sources))

    col_kw, col_dates = st.columns([2, 1])
    with col_kw:
        keyword = st.text_input(
            "Palabras clave",
            value=st.session_state["last_keyword"],
            placeholder='Ej: "presupuesto universitario" OR "educación superior"',
            help="Soporta comillas para frases exactas y operadores como OR.",
        )
    with col_dates:
        today = date.today()
        date_range = st.date_input(
            "Rango de fechas",
            value=(CUTOFF_DATE, today),
            min_value=CUTOFF_DATE,
            max_value=today,
            format="YYYY-MM-DD",
        )

    preferred_defaults = [
        lbl
        for lbl in source_labels
        if any(
            dom in lbl
            for dom in (
                "(argentina.gob.ar)",
                "(argentina.gob.ar/capital-humano)",
                "(infobae.com)",
                "(lanacion.com.ar)",
                "(ambito.com)",
            )
        )
    ]
    default_selection = preferred_defaults or (
        source_labels[:5] if len(source_labels) >= 5 else source_labels
    )

    selected_labels = st.multiselect(
        "Medios y Organismos a consultar",
        options=source_labels,
        default=default_selection,
        help="Combina fuentes de Config_Fuentes del Sheet compartido + fuentes temporales de tu sesión.",
    )

    st.markdown("**Motores gratuitos activos:**")
    mcol1, mcol2, mcol3, mcol4, mcol5 = st.columns(5)
    with mcol1:
        use_arg_gob = st.checkbox("Argentina.gob.ar (directo)", value=True)
    with mcol2:
        use_bing = st.checkbox("Bing News RSS (directo)", value=True)
    with mcol3:
        use_gdelt = st.checkbox("GDELT DOC 2.0 (AR)", value=True)
    with mcol4:
        use_gnews = st.checkbox("Google News RSS", value=True)
    with mcol5:
        cse_configured = bool(
            st.session_state["cse_api_key"].strip()
            and st.session_state["cse_cx"].strip()
        )
        use_cse = st.checkbox(
            "Google CSE (.gob.ar)",
            value=cse_configured,
            disabled=not cse_configured,
            help="Configurá GOOGLE_CSE_API_KEY y GOOGLE_CSE_CX en la barra lateral para habilitarlo.",
        )

    if st.button("🚀 Ejecutar Búsqueda", type="primary"):
        if not clean_text(keyword):
            st.error("Ingresá al menos una palabra clave antes de buscar.")
        elif not selected_labels:
            st.error("Seleccioná al menos un medio u organismo.")
        elif not (use_arg_gob or use_bing or use_gnews or use_gdelt or use_cse):
            st.error("Activá al menos un motor de búsqueda.")
        else:
            if isinstance(date_range, tuple) and len(date_range) == 2:
                start_dt, end_dt = date_range
            elif isinstance(date_range, tuple) and len(date_range) == 1:
                start_dt, end_dt = date_range[0], date.today()
            else:
                start_dt, end_dt = CUTOFF_DATE, date.today()

            start_dt = max(start_dt, CUTOFF_DATE)
            selected_sources = [label_to_source[lbl] for lbl in selected_labels]
            st.session_state["last_keyword"] = keyword

            raw_results: list[dict[str, str]] = []
            warnings: list[str] = []
            progress_bar = st.progress(0, text="Iniciando búsqueda...")

            try:
                if use_arg_gob:
                    def _arg_cb(cur: int, tot: int, msg: str) -> None:
                        pct = min(int((cur / max(tot, 1)) * 100), 100)
                        progress_bar.progress(pct, text=msg)

                    res, warn = search_argentina_gob(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_arg_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if use_bing:
                    def _bing_cb(cur: int, tot: int, msg: str) -> None:
                        pct = min(int((cur / max(tot, 1)) * 100), 100)
                        progress_bar.progress(pct, text=msg)

                    res, warn = search_bing_news(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_bing_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if use_gnews:
                    def _gnews_cb(cur: int, tot: int, msg: str) -> None:
                        pct = min(int((cur / max(tot, 1)) * 100), 100)
                        progress_bar.progress(pct, text=msg)

                    res, warn = search_google_news(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_gnews_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if use_gdelt:
                    def _gdelt_cb(cur: int, tot: int, msg: str) -> None:
                        pct = min(int((cur / max(tot, 1)) * 100), 100)
                        progress_bar.progress(pct, text=msg)

                    res, warn = search_gdelt(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_gdelt_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if use_cse and cse_configured:
                    def _cse_cb(cur: int, tot: int, msg: str) -> None:
                        pct = min(int((cur / max(tot, 1)) * 100), 100)
                        progress_bar.progress(pct, text=msg)

                    res, warn = search_custom_search(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        api_key=st.session_state["cse_api_key"],
                        cx=st.session_state["cse_cx"],
                        progress_callback=_cse_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                progress_bar.progress(100, text="Normalizando y deduplicando resultados...")
                df_clean = normalize_and_deduplicate(
                    raw_results, min_date=start_dt, max_date=end_dt
                )
                st.session_state["search_results_df"] = df_clean
                st.session_state["search_warnings"] = warnings
            except Exception as exc:
                st.error(f"Ocurrió un error inesperado durante la búsqueda: {exc}")
            finally:
                progress_bar.empty()

    # Mostrar advertencias de los motores si existieran
    if st.session_state["search_warnings"]:
        with st.expander(
            f"⚠️ Avisos de los motores ({len(st.session_state['search_warnings'])})",
            expanded=False,
        ):
            for w in st.session_state["search_warnings"]:
                st.warning(w)

    # Previsualización, conteo de duplicados en Sheet General y selección
    df_results: pd.DataFrame = st.session_state["search_results_df"]
    if df_results.empty:
        st.info("Ejecutá una búsqueda para visualizar y curar resultados.")
        return

    st.divider()
    st.subheader("📋 Previsualización y Selección")

    existing_links: set[str] = st.session_state.get("existing_links") or set()
    sheet_connected = bool(
        st.session_state.get("sheet_status")
        and st.session_state["sheet_status"].get("is_ready")
    )

    if sheet_connected:
        already_in_sheet = sum(
            1 for link in df_results["Link"] if normalize_url(link) in existing_links
        )
        new_candidates = len(df_results) - already_in_sheet
        m1, m2, m3 = st.columns(3)
        m1.metric("Resultados encontrados", len(df_results))
        m2.metric("Nuevos para el Sheet General", new_candidates)
        m3.metric("Ya existentes en el Sheet General", already_in_sheet)
    else:
        st.metric("Resultados encontrados (deduplicados)", len(df_results))
        st.caption(
            "Conectá el Sheet General en la barra lateral para detectar qué resultados ya fueron registrados."
        )

    editor_df = df_results.copy()
    editor_df.insert(0, "Seleccionar", True)

    edited_df = st.data_editor(
        editor_df,
        use_container_width=True,
        hide_index=True,
        num_rows="fixed",
        column_config={
            "Seleccionar": st.column_config.CheckboxColumn(
                "Seleccionar", default=True, width="small"
            ),
            "Fecha de Publicación": st.column_config.TextColumn(
                "Fecha de Publicación", disabled=True, width="small"
            ),
            "Título": st.column_config.TextColumn(
                "Título", disabled=True, width="large"
            ),
            "Organismo/Medio": st.column_config.TextColumn(
                "Organismo/Medio", disabled=True, width="medium"
            ),
            "Link": st.column_config.LinkColumn(
                "Link", disabled=True, width="medium"
            ),
        },
        key="results_editor",
    )

    selected_rows = edited_df[edited_df["Seleccionar"] == True][RESULT_COLUMNS].copy()  # noqa: E712
    st.caption(f"Filas seleccionadas para exportar: **{len(selected_rows)}** de {len(edited_df)}")

    # Respaldo rápido CSV local
    csv_bytes = selected_rows.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "⬇️ Descargar selección como CSV",
        data=csv_bytes,
        file_name=f"monitor_ar_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
        mime="text/csv",
        disabled=selected_rows.empty,
    )

    # ------------------------------------------------------------------
    # Opciones de Exportación (3 destinos obligatorios)
    # ------------------------------------------------------------------
    st.divider()
    st.subheader("📤 Exportar Filas Seleccionadas a Google Sheets")

    option = st.radio(
        "Elegí el destino de exportación:",
        options=[
            "Opción A — Crear nuevo Sheet en mi Drive personal",
            "Opción B — Crear nuevo Sheet en el Drive del grupo de investigación",
            "Opción C — Volcar al Sheet general del grupo de investigadores",
        ],
        index=2 if sheet_connected else 0,
    )

    service: GoogleWorkspaceService | None = st.session_state["gws_service"]
    default_export_name = (
        f"Monitoreo - {clean_text(st.session_state['last_keyword'])[:40]} - "
        f"{datetime.now().strftime('%Y-%m-%d')}"
    )

    if option.startswith("Opción A"):
        file_name = st.text_input(
            "Nombre del nuevo Google Sheet (Drive personal)",
            value=default_export_name,
            key="export_name_personal",
        )
        if st.button("✅ Crear Sheet en mi Drive personal", type="primary"):
            if service is None:
                st.error("Iniciá sesión con Google en la barra lateral para exportar.")
            elif selected_rows.empty:
                st.warning("No hay filas seleccionadas para exportar.")
            else:
                try:
                    with st.spinner("Creando Google Sheet en tu Drive personal..."):
                        created = service.create_spreadsheet_with_results(
                            title=file_name,
                            records=selected_rows,
                            folder_id=None,
                        )
                    st.success(
                        f"Google Sheet creado con {len(selected_rows)} registros: "
                        f"[{created['name']}]({created['url']})"
                    )
                except Exception as exc:
                    st.error(f"Error al crear el Sheet en Drive personal: {exc}")

    elif option.startswith("Opción B"):
        file_name = st.text_input(
            "Nombre del nuevo Google Sheet (Drive del grupo)",
            value=default_export_name,
            key="export_name_shared",
        )
        folder_id = st.session_state.get("shared_folder_id", "")
        if not folder_id:
            st.warning(
                "Pegá el URL o ID de la Carpeta del Drive Compartido en la barra lateral "
                "(sección 3) para habilitar esta opción."
            )
        if st.button(
            "✅ Crear Sheet en el Drive del grupo",
            type="primary",
            disabled=not bool(folder_id),
        ):
            if service is None:
                st.error("Iniciá sesión con Google en la barra lateral para exportar.")
            elif selected_rows.empty:
                st.warning("No hay filas seleccionadas para exportar.")
            else:
                try:
                    with st.spinner("Creando Google Sheet en la carpeta compartida del grupo..."):
                        created = service.create_spreadsheet_with_results(
                            title=file_name,
                            records=selected_rows,
                            folder_id=folder_id,
                        )
                    st.success(
                        f"Google Sheet creado en el Drive del grupo ({len(selected_rows)} registros): "
                        f"[{created['name']}]({created['url']})"
                    )
                except Exception as exc:
                    st.error(f"Error al crear el Sheet en el Drive compartido: {exc}")

    else:  # Opción C
        if not sheet_connected:
            st.warning(
                "Conectá y validá el Sheet General del grupo en la barra lateral para usar esta opción."
            )
        if st.button(
            "✅ Volcar al Sheet general (con control de duplicados)",
            type="primary",
            disabled=not sheet_connected,
        ):
            if service is None:
                st.error("Iniciá sesión con Google en la barra lateral.")
            elif selected_rows.empty:
                st.warning("No hay filas seleccionadas para volcar.")
            else:
                try:
                    with st.spinner("Verificando duplicados y volcando registros nuevos..."):
                        nuevos, duplicados = service.append_results_to_general_sheet(
                            sheet_id=st.session_state["sheet_id"],
                            records=selected_rows,
                        )
                        # Actualizar caché local de links existentes
                        st.session_state["existing_links"] = service.get_existing_links(
                            st.session_state["sheet_id"]
                        )
                    st.success(
                        f"Se agregaron {nuevos} registros nuevos. Se omitieron {duplicados} duplicados."
                    )
                except Exception as exc:
                    st.error(f"Error al volcar al Sheet general: {exc}")


# ----------------------------------------------------------------------
# Pestaña 2: Cargar Fuentes
# ----------------------------------------------------------------------
def _add_single_source(
    nombre: str, dominio_raw: str, tipo: str, save_to_sheet: bool
) -> tuple[bool, str]:
    """Valida, normaliza y guarda una fuente en Config_Fuentes o en la sesión actual."""
    clean_name = clean_text(nombre)
    if not clean_name:
        return False, "El nombre del organismo o medio es obligatorio."

    try:
        norm_dom = normalize_domain(dominio_raw)
    except ValueError as exc:
        return False, str(exc)

    resolved_tipo = tipo if tipo in SOURCE_TYPES else (
        SOURCE_TYPE_OFFICIAL if ".gob.ar" in norm_dom else SOURCE_TYPE_MEDIA
    )

    if save_to_sheet:
        service: GoogleWorkspaceService | None = st.session_state.get("gws_service")
        sheet_status = st.session_state.get("sheet_status")
        if service is None or not sheet_status or not sheet_status.get("is_ready"):
            return (
                False,
                "Para guardar en Config_Fuentes primero conectá y validá el Sheet General en la barra lateral.",
            )
        added, msg, _ = service.add_source_to_sheet(
            sheet_id=st.session_state["sheet_id"],
            nombre=clean_name,
            dominio=norm_dom,
            tipo=resolved_tipo,
        )
        if added:
            st.session_state["sheet_sources"] = service.get_sources(
                st.session_state["sheet_id"]
            )
        return added, msg

    # Guardar solo en la sesión actual
    active_domains = {s["Dominio"] for s in _get_combined_sources()}
    if norm_dom in active_domains:
        return False, f"El dominio '{norm_dom}' ya se encuentra cargado."

    st.session_state["session_sources"].append(
        {
            "Organismo/Medio": clean_name,
            "Dominio": norm_dom,
            "Tipo": resolved_tipo,
        }
    )
    return True, f"Fuente temporal '{clean_name}' ({norm_dom}) agregada a tu sesión actual."


def render_sources_tab() -> None:
    st.subheader("🌐 Cargar Fuentes de Búsqueda")
    st.caption(
        "Sumá nuevos sitios oficiales (.gob.ar) o medios de comunicación. "
        "Podés guardarlos en el Sheet compartido para todo el equipo o usarlos solo en tu sesión."
    )

    # Mostrar mensajes de feedback acumulados tras st.rerun()
    if st.session_state["sources_feedback"]:
        for level, msg in st.session_state["sources_feedback"]:
            if level == "success":
                st.success(msg)
            elif level == "warning":
                st.warning(msg)
            else:
                st.error(msg)
        st.session_state["sources_feedback"] = []

    sheet_ready = bool(
        st.session_state.get("sheet_status")
        and st.session_state["sheet_status"].get("is_ready")
    )

    col_ind, col_bulk = st.columns(2)

    # 1. Formulario individual
    with col_ind:
        st.markdown("### ➕ Carga individual")
        with st.form("form_add_source", clear_on_submit=True):
            nombre = st.text_input(
                "Nombre del Organismo o Medio",
                placeholder="Ej: Ministerio de Economía",
            )
            dominio = st.text_input(
                "Dominio o URL",
                placeholder="Ej: https://www.argentina.gob.ar/economia o ambito.com",
            )
            tipo = st.selectbox("Tipo de fuente", options=SOURCE_TYPES)
            alcance = st.radio(
                "Alcance",
                options=[
                    "Guardar en el Sheet compartido (Config_Fuentes)",
                    "Usar solo en mi sesión actual",
                ],
                index=0 if sheet_ready else 1,
            )
            submitted = st.form_submit_button("Agregar fuente", type="primary")

        if submitted:
            save_sheet = alcance.startswith("Guardar en el Sheet")
            try:
                ok, msg = _add_single_source(nombre, dominio, tipo, save_sheet)
                st.session_state["sources_feedback"] = [
                    ("success" if ok else "warning", msg)
                ]
            except Exception as exc:
                st.session_state["sources_feedback"] = [
                    ("error", f"Error al agregar fuente: {exc}")
                ]
            st.rerun()

    # 2. Carga masiva opcional
    with col_bulk:
        st.markdown("### 📥 Carga masiva (opcional)")
        with st.form("form_bulk_sources", clear_on_submit=True):
            bulk_text = st.text_area(
                "Pegá una fuente por línea con formato: Nombre, dominio",
                height=175,
                placeholder=(
                    "Ministerio de Educación, https://www.argentina.gob.ar/educacion\n"
                    "Ámbito Financiero, ambito.com\n"
                    "Boletín Oficial, boletinoficial.gob.ar"
                ),
            )
            bulk_alcance = st.radio(
                "Alcance de carga masiva",
                options=[
                    "Guardar en el Sheet compartido (Config_Fuentes)",
                    "Usar solo en mi sesión actual",
                ],
                index=0 if sheet_ready else 1,
                key="bulk_scope",
            )
            bulk_submitted = st.form_submit_button("Procesar carga masiva")

        if bulk_submitted:
            save_sheet = bulk_alcance.startswith("Guardar en el Sheet")
            lines = [ln.strip() for ln in bulk_text.splitlines() if ln.strip()]
            feedback: list[tuple[str, str]] = []
            added_count = 0
            skipped_count = 0

            if not lines:
                feedback.append(("warning", "No ingresaste ninguna línea para procesar."))
            else:
                for line_num, line in enumerate(lines, start=1):
                    if "," not in line:
                        skipped_count += 1
                        feedback.append(
                            (
                                "warning",
                                f"Línea {line_num} omitida (falta coma separadora): '{line}'",
                            )
                        )
                        continue
                    part_name, part_dom = line.split(",", 1)
                    inferred_type = (
                        SOURCE_TYPE_OFFICIAL
                        if ".gob.ar" in part_dom.lower()
                        else SOURCE_TYPE_MEDIA
                    )
                    try:
                        ok, msg = _add_single_source(
                            part_name, part_dom, inferred_type, save_sheet
                        )
                        if ok:
                            added_count += 1
                        else:
                            skipped_count += 1
                            feedback.append(("warning", f"Línea {line_num}: {msg}"))
                    except Exception as exc:
                        skipped_count += 1
                        feedback.append(("error", f"Línea {line_num}: {exc}"))

                feedback.insert(
                    0,
                    (
                        "success" if added_count > 0 else "warning",
                        f"Carga masiva finalizada: {added_count} fuente(s) agregada(s), {skipped_count} omitida(s).",
                    ),
                )

            st.session_state["sources_feedback"] = feedback
            st.rerun()

    # 3. Tabla de fuentes activas
    st.divider()
    st.markdown("### 📑 Fuentes activas en esta sesión")
    combined = _get_combined_sources()
    if combined:
        df_sources = pd.DataFrame(
            combined, columns=["Organismo/Medio", "Dominio", "Tipo", "Origen"]
        )
        st.dataframe(df_sources, use_container_width=True, hide_index=True)
    else:
        st.info("No hay fuentes cargadas todavía.")


# ----------------------------------------------------------------------
# Punto de entrada principal
# ----------------------------------------------------------------------
def main() -> None:
    _init_session_state()

    st.title("🇦🇷 Monitor de Medios y Organismos Argentinos")
    st.caption(
        "Herramienta gratuita de rastreo en sitios oficiales (.gob.ar) y medios argentinos "
        "con corte histórico al 10/12/2023 e integración con Google Workspace."
    )

    render_sidebar()

    tab_search, tab_sources = st.tabs(["🔎 Búsqueda y Curación", "🌐 Cargar Fuentes"])
    with tab_search:
        render_search_tab()
    with tab_sources:
        render_sources_tab()


if __name__ == "__main__":
    main()
