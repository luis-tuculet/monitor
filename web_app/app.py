"""Monitor de Medios y Organismos Oficiales — Aplicación Web Multiusuario / Multiproyecto."""

from __future__ import annotations

import base64
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from config import (
    ALLOWED_DOMAINS,
    APP_TITLE,
    CUTOFF_DATE,
    DATABASE_PATH,
    DEFAULT_ENABLED_ENGINES,
    DEFAULT_SOURCES,
    DEV_AUTH_BYPASS,
    ENGINE_LABELS,
    GLOBAL_ROLES,
    OAUTH_REDIRECT_URI,
    PROJECT_ROLES,
    RESULT_COLUMNS,
    ROLE_ADMIN,
    ROLE_DIRECTOR,
    ROLE_LABELS,
    ROLE_USER,
    SOURCE_TYPE_MEDIA,
    SOURCE_TYPE_OFFICIAL,
    SOURCE_TYPES,
)
from engines.argentina_gob import search_argentina_gob
from engines.bing_news import search_bing_news
from engines.custom_search import search_custom_search
from engines.gdelt import search_gdelt
from engines.google_news import search_google_news
from services.auth import (
    build_google_login_url,
    exchange_code_and_authorize,
    is_web_oauth_configured,
)
from services.database import DatabaseService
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

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
UNM_LOGO_PATH = ASSETS_DIR / "unm_logo.png"
FOOTER_TEXT = (
    "Desarrollado por la Dirección de Entornos Virtuales - "
    "Secretaría de Tecnologías de la Información y Comunicaciones"
)

st.set_page_config(
    page_title=f"{APP_TITLE} | UNM",
    page_icon=str(UNM_LOGO_PATH) if UNM_LOGO_PATH.exists() else "📰",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_data(show_spinner=False)
def _get_unm_logo_b64() -> str:
    if not UNM_LOGO_PATH.exists():
        return ""
    return base64.b64encode(UNM_LOGO_PATH.read_bytes()).decode("ascii")


def _inject_unm_base_styles(is_login: bool = False) -> None:
    """Aplica la paleta institucional y tipografía de unm.edu.ar (Montserrat + Roboto)."""
    login_only_css = ""
    if is_login:
        login_only_css = """
        [data-testid="stSidebar"],
        [data-testid="collapsedControl"],
        header[data-testid="stHeader"],
        #MainMenu,
        footer {
            display: none !important;
        }
        .stApp {
            background:
                radial-gradient(circle at 12% 10%, rgba(57, 79, 160, 0.12) 0%, transparent 42%),
                radial-gradient(circle at 88% 85%, rgba(110, 193, 228, 0.16) 0%, transparent 45%),
                linear-gradient(180deg, #F4F7FB 0%, #EAF0F7 100%) !important;
        }
        .block-container {
            padding-top: 2.2rem !important;
            padding-bottom: 1.5rem !important;
            max-width: 1120px !important;
        }
        """

    st.markdown(
        f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@600;700;800&family=Roboto:wght@400;500;600&display=swap');

        html, body, [class*="css"] {{
            font-family: 'Roboto', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            color: #0F172A;
        }}
        h1, h2, h3, .unm-brand-name, .unm-app-title {{
            font-family: 'Montserrat', 'Roboto', sans-serif !important;
        }}
        {login_only_css}

        /* Tarjeta principal de Login */
        .unm-login-shell {{
            background: #FFFFFF;
            border-radius: 18px;
            border: 1px solid rgba(10, 48, 86, 0.12);
            box-shadow: 0 22px 55px rgba(10, 36, 71, 0.12), 0 4px 12px rgba(10, 36, 71, 0.05);
            overflow: hidden;
            margin-bottom: 1.15rem;
        }}
        .unm-top-accent {{
            height: 7px;
            background: linear-gradient(90deg, #0A2447 0%, #0A3056 42%, #394FA0 76%, #6EC1E4 100%);
        }}
        .unm-login-body {{
            padding: 2.2rem 2.4rem 2rem 2.4rem;
        }}
        .unm-brand-row {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 14px;
            padding-bottom: 1.35rem;
            margin-bottom: 1.45rem;
            border-bottom: 1px solid #E6ECF3;
        }}
        .unm-brand-logo {{
            height: 52px;
            width: auto;
            flex-shrink: 0;
            display: block;
        }}
        .unm-brand-name {{
            font-size: clamp(1.05rem, 1.85vw, 1.38rem);
            font-weight: 700;
            color: #0A2447;
            letter-spacing: -0.015em;
            white-space: nowrap;
            line-height: 1.1;
            margin: 0;
        }}
        .unm-badge-wrap {{
            text-align: center;
            margin-bottom: 0.75rem;
        }}
        .unm-badge {{
            display: inline-block;
            background: rgba(10, 48, 86, 0.08);
            color: #0A3056;
            border: 1px solid rgba(57, 79, 160, 0.22);
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.09em;
            text-transform: uppercase;
            padding: 0.3rem 0.8rem;
            border-radius: 999px;
        }}
        .unm-app-title {{
            text-align: center;
            font-size: 1.65rem;
            font-weight: 800;
            color: #0A2447;
            line-height: 1.25;
            margin: 0 0 0.65rem 0;
        }}
        .unm-subtitle {{
            text-align: center;
            color: #54595F;
            font-size: 0.94rem;
            line-height: 1.55;
            margin: 0 auto 1.25rem auto;
            max-width: 460px;
        }}
        .unm-domains-row {{
            display: flex;
            flex-wrap: wrap;
            justify-content: center;
            gap: 8px;
            margin-bottom: 1.55rem;
        }}
        .unm-domain-chip {{
            background: #F4F7FB;
            color: #0A3056;
            border: 1px solid #D5E0EE;
            font-size: 0.8rem;
            font-weight: 500;
            padding: 0.26rem 0.68rem;
            border-radius: 999px;
            font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        }}
        .unm-google-btn {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 12px;
            width: 100%;
            background: linear-gradient(135deg, #0A2447 0%, #0A3056 55%, #394FA0 100%);
            color: #FFFFFF !important;
            text-decoration: none !important;
            font-family: 'Montserrat', 'Roboto', sans-serif;
            font-weight: 600;
            font-size: 0.96rem;
            padding: 0.88rem 1.25rem;
            border-radius: 10px;
            border: 1px solid #0A2447;
            box-shadow: 0 8px 20px rgba(10, 36, 71, 0.22);
            transition: transform 0.16s ease, box-shadow 0.16s ease, filter 0.16s ease;
            box-sizing: border-box;
        }}
        .unm-google-btn:hover {{
            transform: translateY(-1px);
            box-shadow: 0 12px 26px rgba(10, 36, 71, 0.30);
            filter: brightness(1.06);
            color: #FFFFFF !important;
        }}
        .unm-google-icon {{
            background: #FFFFFF;
            border-radius: 50%;
            width: 24px;
            height: 24px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
        }}
        .unm-oauth-notice {{
            background: #F8FAFC;
            border: 1px dashed #CBD5E1;
            border-left: 4px solid #394FA0;
            border-radius: 10px;
            padding: 0.85rem 1rem;
            color: #475569;
            font-size: 0.86rem;
            line-height: 1.45;
        }}
        .unm-dev-banner {{
            background: rgba(10, 48, 86, 0.04);
            border: 1px solid rgba(57, 79, 160, 0.22);
            border-radius: 12px;
            padding: 0.75rem 1rem;
            margin-bottom: 0.75rem;
            font-size: 0.84rem;
            color: #0A3056;
        }}
        .block-container {{
            padding-bottom: 3.4rem !important;
        }}
        [data-testid="stSidebar"] > div:first-child {{
            padding-bottom: 3rem !important;
        }}
        .unm-footer {{
            position: fixed;
            left: 0;
            right: 0;
            bottom: 0;
            width: 100%;
            z-index: 999999;
            background: linear-gradient(90deg, #0A2447 0%, #0A3056 58%, #394FA0 100%);
            border-top: 2px solid #6EC1E4;
            box-shadow: 0 -2px 10px rgba(10, 36, 71, 0.20);
            text-align: center;
            color: #F8FAFC;
            font-family: 'Roboto', sans-serif;
            font-size: 0.78rem;
            font-weight: 500;
            letter-spacing: 0.015em;
            line-height: 1.35;
            padding: 0.48rem 1rem;
            box-sizing: border-box;
        }}
        .unm-footer strong {{
            color: #FFFFFF;
            font-weight: 600;
        }}
        .unm-sidebar-brand {{
            display: flex;
            align-items: center;
            gap: 10px;
            padding: 0.35rem 0 0.85rem 0;
            margin-bottom: 0.75rem;
            border-bottom: 2px solid #0A3056;
        }}
        .unm-sidebar-brand img {{
            height: 32px;
            width: auto;
            flex-shrink: 0;
        }}
        .unm-sidebar-brand span {{
            font-family: 'Montserrat', sans-serif;
            font-size: 0.8rem;
            font-weight: 700;
            color: #0A2447;
            white-space: nowrap;
            line-height: 1.1;
        }}
        /* Botones primarios Streamlit alineados a UNM */
        .stButton > button[kind="primary"] {{
            background-color: #0A3056 !important;
            border-color: #0A3056 !important;
            color: #FFFFFF !important;
            font-weight: 600;
            border-radius: 8px;
        }}
        .stButton > button[kind="primary"]:hover {{
            background-color: #394FA0 !important;
            border-color: #394FA0 !important;
        }}
        /* Dashboard de Administración de Plataforma */
        .unm-kpi-card {{
            background: #FFFFFF;
            border: 1px solid rgba(10, 48, 86, 0.12);
            border-top: 4px solid #0A3056;
            border-radius: 12px;
            padding: 1rem 1.1rem;
            box-shadow: 0 4px 14px rgba(10, 36, 71, 0.06);
            min-height: 108px;
        }}
        .unm-kpi-card.accent-cobalt {{
            border-top-color: #394FA0;
        }}
        .unm-kpi-card.accent-sky {{
            border-top-color: #6EC1E4;
        }}
        .unm-kpi-label {{
            font-size: 0.74rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: #54595F;
            margin-bottom: 0.35rem;
        }}
        .unm-kpi-val {{
            font-family: 'Montserrat', sans-serif;
            font-size: 1.65rem;
            font-weight: 800;
            color: #0A2447;
            line-height: 1.15;
            margin-bottom: 0.25rem;
        }}
        .unm-kpi-sub {{
            font-size: 0.78rem;
            color: #64748B;
            line-height: 1.3;
        }}
        .unm-admin-banner {{
            background: linear-gradient(90deg, rgba(10, 36, 71, 0.07) 0%, rgba(57, 79, 160, 0.08) 100%);
            border: 1px solid rgba(10, 48, 86, 0.20);
            border-left: 5px solid #0A3056;
            border-radius: 10px;
            padding: 0.7rem 1rem;
            margin-bottom: 0.85rem;
            color: #0A2447;
            font-size: 0.9rem;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


@st.cache_resource
def _get_db() -> DatabaseService:
    return DatabaseService()


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "current_user": None,
        "google_creds": None,
        "auth_error": "",
        "admin_view": "dashboard",
        "active_project_id": None,
        "project_sheet_status": None,
        "project_sheet_sources": [],
        "project_existing_links": set(),
        "session_sources": [],
        "search_results_df": pd.DataFrame(columns=RESULT_COLUMNS),
        "search_warnings": [],
        "last_keyword": "",
        "sources_feedback": [],
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _clear_project_runtime_cache() -> None:
    """Limpia resultados y cachés del proyecto al cambiar de proyecto para evitar mezclar datos."""
    st.session_state["project_sheet_status"] = None
    st.session_state["project_sheet_sources"] = []
    st.session_state["project_existing_links"] = set()
    st.session_state["session_sources"] = []
    st.session_state["search_results_df"] = pd.DataFrame(columns=RESULT_COLUMNS)
    st.session_state["search_warnings"] = []


def _get_gws_service() -> GoogleWorkspaceService | None:
    creds = st.session_state.get("google_creds")
    if creds is None:
        return None
    try:
        return GoogleWorkspaceService(creds)
    except Exception:
        return None


def _sync_project_sheet_cache(project: dict[str, Any]) -> None:
    """Valida y carga fuentes + links existentes del Sheet del proyecto activo."""
    sheet_id = project.get("sheet_id", "").strip()
    service = _get_gws_service()
    if not sheet_id or service is None:
        st.session_state["project_sheet_status"] = None
        st.session_state["project_sheet_sources"] = []
        st.session_state["project_existing_links"] = set()
        return

    try:
        status = service.validate_sheet(sheet_id)
        st.session_state["project_sheet_status"] = status
        if status["is_ready"]:
            st.session_state["project_sheet_sources"] = service.get_sources(sheet_id)
            st.session_state["project_existing_links"] = service.get_existing_links(sheet_id)
        else:
            st.session_state["project_sheet_sources"] = []
            st.session_state["project_existing_links"] = set()
    except Exception as exc:
        st.session_state["project_sheet_status"] = {"is_ready": False, "error": str(exc)}
        st.session_state["project_sheet_sources"] = []
        st.session_state["project_existing_links"] = set()


def _get_combined_sources() -> list[dict[str, str]]:
    combined: list[dict[str, str]] = []
    seen: set[str] = set()

    status = st.session_state.get("project_sheet_status")
    if status and status.get("is_ready"):
        base_sources = st.session_state["project_sheet_sources"]
        origin_label = "Sheet del proyecto"
    else:
        base_sources = DEFAULT_SOURCES
        origin_label = "Por defecto"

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


# ----------------------------------------------------------------------
# Pantalla de Acceso Institucional (OAuth 2.0 Web + Whitelist UNM)
# ----------------------------------------------------------------------
def _handle_oauth_callback(db: DatabaseService) -> None:
    params = st.query_params
    if "error" in params:
        st.session_state["auth_error"] = f"Autenticación cancelada o rechazada por Google: {params['error']}"
        st.query_params.clear()
        st.rerun()

    if "code" in params and "state" in params:
        code = str(params["code"])
        state = str(params["state"])
        st.query_params.clear()
        try:
            user, creds = exchange_code_and_authorize(code, state, db)
            st.session_state["current_user"] = user
            st.session_state["google_creds"] = creds
            st.session_state["auth_error"] = ""
        except Exception as exc:
            st.session_state["current_user"] = None
            st.session_state["google_creds"] = None
            st.session_state["auth_error"] = str(exc)
        st.rerun()


def render_login_screen(db: DatabaseService) -> None:
    _inject_unm_base_styles(is_login=True)
    logo_b64 = _get_unm_logo_b64()
    logo_img_html = (
        f'<img class="unm-brand-logo" src="data:image/png;base64,{logo_b64}" '
        f'alt="Logo Universidad Nacional de Moreno" />'
        if logo_b64
        else ""
    )
    domain_chips_html = "".join(
        f'<span class="unm-domain-chip">@{d}</span>' for d in ALLOWED_DOMAINS
    )

    google_svg = (
        '<svg width="14" height="14" viewBox="0 0 48 48" aria-hidden="true">'
        '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>'
        '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>'
        '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>'
        '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>'
        "</svg>"
    )

    oauth_cta_html = ""
    if is_web_oauth_configured():
        try:
            login_url = build_google_login_url()
            oauth_cta_html = (
                f'<a class="unm-google-btn" href="{login_url}" target="_self">'
                f'<span class="unm-google-icon">{google_svg}</span>'
                f'<span>Ingresar con cuenta Google UNM</span>'
                f"</a>"
            )
        except Exception as exc:
            oauth_cta_html = (
                f'<div class="unm-oauth-notice">'
                f"<strong>Error al preparar OAuth Google:</strong> {exc}"
                f"</div>"
            )
    else:
        oauth_cta_html = (
            '<div class="unm-oauth-notice">'
            "<strong>Autenticación Google OAuth 2.0 Web pendiente:</strong> "
            "completá <code>GOOGLE_OAUTH_CLIENT_ID</code>, <code>GOOGLE_OAUTH_CLIENT_SECRET</code> "
            "y <code>OAUTH_REDIRECT_URI</code> en <code>.env</code> para habilitar el botón institucional."
            "</div>"
        )

    _, center_col, _ = st.columns([1.15, 2.3, 1.15])
    with center_col:
        st.markdown(
            f"""
            <div class="unm-login-shell">
                <div class="unm-top-accent"></div>
                <div class="unm-login-body">
                    <div class="unm-brand-row">
                        {logo_img_html}
                        <span class="unm-brand-name">Universidad Nacional de Moreno</span>
                    </div>
                    <div class="unm-badge-wrap">
                        <span class="unm-badge">Acceso Institucional Restringido</span>
                    </div>
                    <h1 class="unm-app-title">{APP_TITLE}</h1>
                    <p class="unm-subtitle">
                        Plataforma multiusuario de relevamiento y curación de publicaciones oficiales y medios.
                        Reservada a miembros previamente habilitados con correo institucional:
                    </p>
                    <div class="unm-domains-row">
                        {domain_chips_html}
                    </div>
                    {oauth_cta_html}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if st.session_state["auth_error"]:
            st.error(st.session_state["auth_error"])

        # Modo opcional exclusivo para servidor de desarrollo interno sin HTTPS
        if DEV_AUTH_BYPASS:
            with st.expander("🛠️ Acceso de pruebas (Modo Desarrollo local)", expanded=True):
                st.markdown(
                    '<div class="unm-dev-banner">'
                    "<strong>DEV_AUTH_BYPASS=true</strong> — Solo para pruebas locales. "
                    "Desactivar antes de desplegar en producción."
                    "</div>",
                    unsafe_allow_html=True,
                )
                users = db.list_users(only_active=True)
                if not users:
                    st.warning(
                        "No hay usuarios activos en la base de datos. Definí `SUPERADMIN_EMAIL` en `.env`."
                    )
                else:
                    options = {
                        f"{u['email']} ({ROLE_LABELS.get(u['global_role'], u['global_role'])})": u
                        for u in users
                    }
                    selected_lbl = st.selectbox(
                        "Simular ingreso como usuario habilitado:",
                        list(options.keys()),
                    )
                    if st.button(
                        "Ingresar al sistema",
                        type="primary",
                        use_container_width=True,
                    ):
                        chosen = options[selected_lbl]
                        st.session_state["current_user"] = chosen
                        st.session_state["google_creds"] = None
                        st.session_state["auth_error"] = ""
                        db.log_event(
                            chosen["email"],
                            "dev_bypass_login",
                            f"role={chosen['global_role']}",
                        )
                        st.rerun()

    st.markdown(
        f'<div class="unm-footer">{FOOTER_TEXT}</div>',
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------------
# Barra lateral: Perfil, Selector de Proyecto y Creación (Admin/Director)
# ----------------------------------------------------------------------
def render_sidebar(
    db: DatabaseService, user: dict[str, Any], projects: list[dict[str, Any]]
) -> dict[str, Any] | None:
    with st.sidebar:
        logo_b64 = _get_unm_logo_b64()
        if logo_b64:
            st.markdown(
                f"""
                <div class="unm-sidebar-brand">
                    <img src="data:image/png;base64,{logo_b64}" alt="UNM" />
                    <span>Universidad Nacional de Moreno</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
        st.markdown(f"#### {APP_TITLE}")
        st.success(
            f"**{user.get('full_name') or user['email']}**\n\n"
            f"`{user['email']}`\n\n"
            f"Rol: **{ROLE_LABELS.get(user['global_role'], user['global_role'])}**"
        )

        if st.button("Cerrar sesión", use_container_width=True):
            db.log_event(user["email"], "logout")
            for k in list(st.session_state.keys()):
                del st.session_state[k]
            st.rerun()

        st.divider()
        is_admin = user["global_role"] == ROLE_ADMIN
        active_project: dict[str, Any] | None = None

        if is_admin:
            st.subheader("🛡️ Administración")
            in_dashboard = st.session_state.get("admin_view", "dashboard") == "dashboard"
            if st.button(
                "📊 Dashboard de Plataforma",
                type="primary" if in_dashboard else "secondary",
                use_container_width=True,
            ):
                st.session_state["admin_view"] = "dashboard"
                st.rerun()

            st.divider()
            st.subheader("📂 Entrar a un Proyecto")
            if not projects:
                st.caption("Aún no hay proyectos activos creados.")
            else:
                proj_map = {p["id"]: p for p in projects}
                proj_ids = list(proj_map.keys())
                current_pid = st.session_state.get("active_project_id")
                default_idx = proj_ids.index(current_pid) if current_pid in proj_ids else 0

                selected_pid = st.selectbox(
                    "Proyecto",
                    options=proj_ids,
                    index=default_idx,
                    format_func=lambda pid: proj_map[pid]["name"],
                    key="admin_sidebar_project_select",
                )

                if st.button(
                    "🚀 Ingresar al proyecto" if in_dashboard or selected_pid != current_pid else "📂 Proyecto activo",
                    type="secondary" if in_dashboard else "primary",
                    use_container_width=True,
                ):
                    if selected_pid != current_pid:
                        st.session_state["active_project_id"] = selected_pid
                        _clear_project_runtime_cache()
                    st.session_state["admin_view"] = "project"
                    _sync_project_sheet_cache(proj_map[selected_pid])
                    st.rerun()

                if not in_dashboard and current_pid in proj_map:
                    active_project = proj_map[current_pid]
                    if st.session_state["project_sheet_status"] is None and active_project.get("sheet_id"):
                        _sync_project_sheet_cache(active_project)

                    if active_project.get("description"):
                        st.caption(active_project["description"])

                    status = st.session_state.get("project_sheet_status")
                    if active_project.get("sheet_id"):
                        if status and status.get("is_ready"):
                            st.caption(
                                f"✅ Sheet vinculado: **{status['title']}** "
                                f"({len(st.session_state['project_sheet_sources'])} fuentes, "
                                f"{len(st.session_state['project_existing_links'])} links)"
                            )
                        elif st.session_state.get("google_creds") is None:
                            st.caption("ℹ️ Sheet configurado (requiere login Google OAuth para leer/escribir).")
                        elif status and status.get("error"):
                            st.warning(f"Error de acceso al Sheet: {status['error']}")
                        else:
                            st.warning("El Sheet del proyecto necesita inicialización de pestañas.")
                    else:
                        st.caption("⚠️ Sin Google Sheet configurado.")

                    links_md: list[str] = []
                    if active_project.get("sheet_url"):
                        links_md.append(f"[📊 Abrir Sheet]({active_project['sheet_url']})")
                    if active_project.get("drive_folder_url"):
                        links_md.append(f"[📁 Abrir Drive]({active_project['drive_folder_url']})")
                    if links_md:
                        st.markdown(" · ".join(links_md))
        else:
            st.subheader("📂 Proyecto Activo")
            if not projects:
                st.warning("Todavía no tenés proyectos asignados.")
            else:
                proj_map = {p["id"]: p for p in projects}
                proj_ids = list(proj_map.keys())
                current_pid = st.session_state.get("active_project_id")
                default_idx = proj_ids.index(current_pid) if current_pid in proj_ids else 0

                selected_pid = st.selectbox(
                    "Seleccioná tu proyecto de trabajo",
                    options=proj_ids,
                    index=default_idx,
                    format_func=lambda pid: proj_map[pid]["name"],
                )

                if selected_pid != current_pid:
                    st.session_state["active_project_id"] = selected_pid
                    _clear_project_runtime_cache()
                    active_project = proj_map[selected_pid]
                    _sync_project_sheet_cache(active_project)
                    st.rerun()

                active_project = proj_map[selected_pid]

                if st.session_state["project_sheet_status"] is None and active_project.get("sheet_id"):
                    _sync_project_sheet_cache(active_project)

                if active_project.get("description"):
                    st.caption(active_project["description"])

                status = st.session_state.get("project_sheet_status")
                if active_project.get("sheet_id"):
                    if status and status.get("is_ready"):
                        st.caption(
                            f"✅ Sheet vinculado: **{status['title']}** "
                            f"({len(st.session_state['project_sheet_sources'])} fuentes, "
                            f"{len(st.session_state['project_existing_links'])} links)"
                        )
                    elif st.session_state.get("google_creds") is None:
                        st.caption("ℹ️ Sheet configurado (requiere login Google OAuth para leer/escribir).")
                    elif status and status.get("error"):
                        st.warning(f"Error de acceso al Sheet: {status['error']}")
                    else:
                        st.warning("El Sheet del proyecto necesita inicialización de pestañas.")
                else:
                    st.warning("Este proyecto aún no tiene un Google Sheet configurado.")

                if active_project.get("drive_folder_id"):
                    st.caption("📁 Carpeta de Drive del proyecto configurada.")

                links_md = []
                if active_project.get("sheet_url"):
                    links_md.append(f"[📊 Abrir / compartir Sheet]({active_project['sheet_url']})")
                if active_project.get("drive_folder_url"):
                    links_md.append(f"[📁 Abrir / compartir Drive]({active_project['drive_folder_url']})")
                if links_md:
                    st.markdown(" · ".join(links_md))

        # Creación rápida de proyectos para Administrador o Director de Proyecto
        if user["global_role"] in (ROLE_ADMIN, ROLE_DIRECTOR):
            st.divider()
            with st.expander("➕ Crear nuevo proyecto"):
                with st.form("form_create_project", clear_on_submit=True):
                    new_name = st.text_input("Nombre del proyecto", placeholder="Ej: Políticas Alimentarias 2026")
                    new_desc = st.text_area("Descripción breve", height=70)
                    new_sheet_url = st.text_input("URL del Google Sheet (opcional)")
                    new_folder_url = st.text_input("URL Carpeta Drive Compartido (opcional)")
                    submitted = st.form_submit_button("Crear proyecto", type="primary")

                if submitted:
                    try:
                        sid = extract_sheet_id(new_sheet_url) if new_sheet_url.strip() else ""
                        fid = extract_folder_id(new_folder_url) if new_folder_url.strip() else ""
                        created = db.create_project(
                            actor_email=user["email"],
                            name=new_name,
                            description=new_desc,
                            sheet_url=new_sheet_url,
                            sheet_id=sid,
                            drive_folder_url=new_folder_url,
                            drive_folder_id=fid,
                        )
                        st.session_state["active_project_id"] = created["id"]
                        _clear_project_runtime_cache()
                        if is_admin:
                            st.session_state["admin_view"] = "project"
                        st.success(f"Proyecto '{created['name']}' creado.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"No se pudo crear el proyecto: {exc}")

        return active_project


# ----------------------------------------------------------------------
# Pestaña 1: Búsqueda y Curación (Motores ocultos para usuarios)
# ----------------------------------------------------------------------
def render_search_tab(
    db: DatabaseService, user: dict[str, Any], project: dict[str, Any]
) -> None:
    st.subheader(f"Búsqueda y Curación — {project['name']}")
    st.caption(
        f"Corte histórico estricto: **{CUTOFF_DATE.strftime('%d/%m/%Y')}** "
        "(se descarta automáticamente cualquier publicación anterior)."
    )

    combined_sources = _get_combined_sources()
    source_labels = [f"{s['Organismo/Medio']} ({s['Dominio']})" for s in combined_sources]
    label_to_source = dict(zip(source_labels, combined_sources))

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

    col_kw, col_dates = st.columns([2, 1])
    with col_kw:
        keyword = st.text_input(
            "Palabras clave",
            value=st.session_state["last_keyword"],
            placeholder='Ej: "presupuesto universitario" OR "comedores comunitarios"',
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

    selected_labels = st.multiselect(
        "Medios y Organismos a consultar",
        options=source_labels,
        default=default_selection,
    )

    # Motores configurados en el proyecto (NO visibles en esta vista para el rol Usuario)
    enabled_engines: dict[str, bool] = project.get("enabled_engines", {})
    is_manager = db.can_manage_project(user, project["id"])
    if is_manager:
        active_names = [
            ENGINE_LABELS[k] for k, v in enabled_engines.items() if v and k in ENGINE_LABELS
        ]
        st.caption(
            f"🔧 Motores activos del proyecto (visible solo para Administración/Dirección): "
            f"{', '.join(active_names) if active_names else 'Ninguno'}"
        )

    if st.button("🚀 Ejecutar Búsqueda", type="primary"):
        if not clean_text(keyword):
            st.error("Ingresá al menos una palabra clave antes de buscar.")
        elif not selected_labels:
            st.error("Seleccioná al menos un medio u organismo.")
        elif not any(enabled_engines.values()):
            st.error(
                "Este proyecto no tiene motores de búsqueda habilitados. "
                "Solicitá al Director del Proyecto que los active en Configuración del Proyecto."
            )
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
            progress_bar = st.progress(0, text="Buscando publicaciones...")

            try:
                def _cb(cur: int, tot: int, msg: str) -> None:
                    pct = min(int((cur / max(tot, 1)) * 100), 100)
                    label = msg if is_manager else f"Buscando publicaciones ({pct}%)..."
                    progress_bar.progress(pct, text=label)

                if enabled_engines.get("argentina_gob"):
                    res, warn = search_argentina_gob(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if enabled_engines.get("bing_news"):
                    res, warn = search_bing_news(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if enabled_engines.get("gdelt"):
                    res, warn = search_gdelt(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if enabled_engines.get("google_news"):
                    res, warn = search_google_news(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        progress_callback=_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                if (
                    enabled_engines.get("custom_search")
                    and project.get("cse_api_key")
                    and project.get("cse_cx")
                ):
                    res, warn = search_custom_search(
                        keyword=keyword,
                        sources=selected_sources,
                        start_date=start_dt,
                        end_date=end_dt,
                        api_key=project["cse_api_key"],
                        cx=project["cse_cx"],
                        progress_callback=_cb,
                    )
                    raw_results.extend(res)
                    warnings.extend(warn)

                progress_bar.progress(100, text="Normalizando y deduplicando resultados...")
                df_clean = normalize_and_deduplicate(raw_results, min_date=start_dt, max_date=end_dt)
                st.session_state["search_results_df"] = df_clean
                st.session_state["search_warnings"] = warnings if is_manager else []
                db.log_event(
                    user["email"],
                    "search_executed",
                    f"keyword='{keyword[:80]}', results={len(df_clean)}",
                    project_id=project["id"],
                )
            except Exception as exc:
                st.error(f"Error durante la búsqueda: {exc}")
            finally:
                progress_bar.empty()

    # Solo Admin/Director ven avisos técnicos internos de los motores
    if is_manager and st.session_state["search_warnings"]:
        with st.expander(f"⚠️ Avisos técnicos ({len(st.session_state['search_warnings'])})", expanded=False):
            for w in st.session_state["search_warnings"]:
                st.warning(w)

    df_results: pd.DataFrame = st.session_state["search_results_df"]
    if df_results.empty:
        st.info("Ejecutá una búsqueda para visualizar y curar resultados.")
        return

    st.divider()
    st.subheader("Previsualización y Selección")

    existing_links: set[str] = st.session_state.get("project_existing_links") or set()
    sheet_ready = bool(
        st.session_state.get("project_sheet_status")
        and st.session_state["project_sheet_status"].get("is_ready")
    )

    if sheet_ready:
        already_in_sheet = sum(
            1 for link in df_results["Link"] if normalize_url(link) in existing_links
        )
        m1, m2, m3 = st.columns(3)
        m1.metric("Resultados encontrados", len(df_results))
        m2.metric("Nuevos para el Sheet del proyecto", len(df_results) - already_in_sheet)
        m3.metric("Ya registrados en el proyecto", already_in_sheet)
    else:
        st.metric("Resultados encontrados (deduplicados)", len(df_results))

    editor_df = df_results.copy()
    editor_df.insert(0, "Seleccionar", True)

    edited_df = st.data_editor(
        editor_df,
        use_container_width=True,
        hide_index=True,
        num_rows="fixed",
        column_config={
            "Seleccionar": st.column_config.CheckboxColumn("Seleccionar", default=True, width="small"),
            "Fecha de Publicación": st.column_config.TextColumn("Fecha de Publicación", disabled=True, width="small"),
            "Título": st.column_config.TextColumn("Título", disabled=True, width="large"),
            "Organismo/Medio": st.column_config.TextColumn("Organismo/Medio", disabled=True, width="medium"),
            "Link": st.column_config.LinkColumn("Link", disabled=True, width="medium"),
        },
        key=f"results_editor_{project['id']}",
    )

    selected_rows = edited_df[edited_df["Seleccionar"] == True][RESULT_COLUMNS].copy()  # noqa: E712
    st.caption(f"Filas seleccionadas: **{len(selected_rows)}** de {len(edited_df)}")

    csv_bytes = selected_rows.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "⬇️ Descargar selección como CSV",
        data=csv_bytes,
        file_name=f"{project['name'].lower().replace(' ', '_')}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
        mime="text/csv",
        disabled=selected_rows.empty,
    )

    st.divider()
    st.subheader(f"Exportar y Compartir — {project['name']}")

    ws_links: list[str] = []
    if project.get("sheet_url"):
        ws_links.append(f"[📊 Abrir / compartir Sheet del proyecto]({project['sheet_url']})")
    if project.get("drive_folder_url"):
        ws_links.append(f"[📁 Abrir / compartir carpeta Drive del proyecto]({project['drive_folder_url']})")
    if ws_links:
        st.markdown(" &nbsp;|&nbsp; ".join(ws_links))

    service = _get_gws_service()
    if service is None:
        st.info("Iniciá sesión mediante Google OAuth 2.0 para exportar directamente a Google Sheets y Drive.")
        return

    option = st.radio(
        "Destino de exportación (vinculado al proyecto activo):",
        options=[
            f"Volcar al Sheet general del proyecto ({project['name']})",
            f"Crear nuevo Sheet en la carpeta Drive del proyecto ({project['name']})",
            "Crear nuevo Sheet en mi Drive personal",
        ],
        index=0,
    )

    default_export_name = (
        f"{project['name']} - {clean_text(st.session_state['last_keyword'])[:35]} - "
        f"{datetime.now().strftime('%Y-%m-%d')}"
    )

    if option.startswith("Volcar al Sheet"):
        if not sheet_ready:
            st.warning(
                "El Google Sheet de este proyecto no está configurado o inicializado. "
                "Contactá al Director del Proyecto."
            )
        if st.button("✅ Volcar al Sheet del proyecto", type="primary", disabled=not sheet_ready):
            if selected_rows.empty:
                st.warning("No hay filas seleccionadas.")
            else:
                try:
                    with st.spinner("Verificando duplicados y volcando al Sheet del proyecto..."):
                        nuevos, duplicados = service.append_results_to_general_sheet(
                            sheet_id=project["sheet_id"], records=selected_rows
                        )
                        st.session_state["project_existing_links"] = service.get_existing_links(
                            project["sheet_id"]
                        )
                    db.log_event(
                        user["email"],
                        "export_project_sheet",
                        f"nuevos={nuevos}, duplicados={duplicados}",
                        project_id=project["id"],
                    )
                    st.success(
                        f"Se agregaron {nuevos} registros nuevos. Se omitieron {duplicados} duplicados."
                    )
                except Exception as exc:
                    st.error(f"Error al volcar al Sheet del proyecto: {exc}")

    elif option.startswith("Crear nuevo Sheet en la carpeta Drive"):
        folder_id = project.get("drive_folder_id", "")
        if not folder_id:
            st.warning("El Director del Proyecto aún no configuró la carpeta de Drive compartida.")
        file_name = st.text_input("Nombre del nuevo Google Sheet", value=default_export_name, key="exp_proj_drive")
        if st.button("✅ Crear Sheet en Drive del proyecto", type="primary", disabled=not bool(folder_id)):
            if selected_rows.empty:
                st.warning("No hay filas seleccionadas.")
            else:
                try:
                    with st.spinner("Creando Google Sheet en la carpeta del proyecto..."):
                        created = service.create_spreadsheet_with_results(
                            title=file_name, records=selected_rows, folder_id=folder_id
                        )
                    db.log_event(
                        user["email"],
                        "export_project_drive",
                        f"file={created['name']}, rows={len(selected_rows)}",
                        project_id=project["id"],
                    )
                    st.success(f"Sheet creado en el Drive del proyecto: [{created['name']}]({created['url']})")
                except Exception as exc:
                    st.error(f"Error al crear el Sheet: {exc}")

    else:
        file_name = st.text_input("Nombre del nuevo Google Sheet (Drive personal)", value=default_export_name, key="exp_personal")
        if st.button("✅ Crear Sheet en mi Drive personal", type="primary"):
            if selected_rows.empty:
                st.warning("No hay filas seleccionadas.")
            else:
                try:
                    with st.spinner("Creando Google Sheet en tu Drive personal..."):
                        created = service.create_spreadsheet_with_results(
                            title=file_name, records=selected_rows, folder_id=None
                        )
                    db.log_event(
                        user["email"],
                        "export_personal_drive",
                        f"file={created['name']}, rows={len(selected_rows)}",
                        project_id=project["id"],
                    )
                    st.success(f"Sheet creado en tu Drive personal: [{created['name']}]({created['url']})")
                except Exception as exc:
                    st.error(f"Error al crear el Sheet: {exc}")


# ----------------------------------------------------------------------
# Pestaña 2: Cargar Fuentes (del proyecto o de sesión)
# ----------------------------------------------------------------------
def _add_single_source(
    project: dict[str, Any], nombre: str, dominio_raw: str, tipo: str, save_to_sheet: bool
) -> tuple[bool, str]:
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
        service = _get_gws_service()
        status = st.session_state.get("project_sheet_status")
        if service is None or not status or not status.get("is_ready"):
            return False, "El Google Sheet del proyecto no está disponible para escritura."
        added, msg, _ = service.add_source_to_sheet(
            sheet_id=project["sheet_id"],
            nombre=clean_name,
            dominio=norm_dom,
            tipo=resolved_tipo,
        )
        if added:
            st.session_state["project_sheet_sources"] = service.get_sources(project["sheet_id"])
        return added, msg

    active_domains = {s["Dominio"] for s in _get_combined_sources()}
    if norm_dom in active_domains:
        return False, f"El dominio '{norm_dom}' ya está cargado."

    st.session_state["session_sources"].append(
        {"Organismo/Medio": clean_name, "Dominio": norm_dom, "Tipo": resolved_tipo}
    )
    return True, f"Fuente temporal '{clean_name}' ({norm_dom}) agregada a tu sesión."


def render_sources_tab(project: dict[str, Any]) -> None:
    st.subheader(f"Cargar Fuentes — {project['name']}")

    if st.session_state["sources_feedback"]:
        for level, msg in st.session_state["sources_feedback"]:
            getattr(st, level if level in {"success", "warning", "error"} else "info")(msg)
        st.session_state["sources_feedback"] = []

    sheet_ready = bool(
        st.session_state.get("project_sheet_status")
        and st.session_state["project_sheet_status"].get("is_ready")
    )

    col_ind, col_bulk = st.columns(2)
    with col_ind:
        st.markdown("#### Carga individual")
        with st.form("web_form_add_source", clear_on_submit=True):
            nombre = st.text_input("Nombre del Organismo o Medio", placeholder="Ej: Ministerio de Economía")
            dominio = st.text_input("Dominio o URL", placeholder="Ej: https://www.argentina.gob.ar/economia")
            tipo = st.selectbox("Tipo de fuente", options=SOURCE_TYPES)
            alcance = st.radio(
                "Alcance",
                options=[
                    "Guardar en el Sheet del proyecto (Config_Fuentes)",
                    "Usar solo en mi sesión actual",
                ],
                index=0 if sheet_ready else 1,
            )
            submitted = st.form_submit_button("Agregar fuente", type="primary")

        if submitted:
            ok, msg = _add_single_source(
                project, nombre, dominio, tipo, alcance.startswith("Guardar")
            )
            st.session_state["sources_feedback"] = [("success" if ok else "warning", msg)]
            st.rerun()

    with col_bulk:
        st.markdown("#### Carga masiva (Nombre, dominio)")
        with st.form("web_form_bulk_sources", clear_on_submit=True):
            bulk_text = st.text_area("Una fuente por línea", height=175)
            bulk_scope = st.radio(
                "Alcance de carga masiva",
                options=[
                    "Guardar en el Sheet del proyecto (Config_Fuentes)",
                    "Usar solo en mi sesión actual",
                ],
                index=0 if sheet_ready else 1,
                key="web_bulk_scope",
            )
            bulk_sub = st.form_submit_button("Procesar carga masiva")

        if bulk_sub:
            save_sheet = bulk_scope.startswith("Guardar")
            lines = [ln.strip() for ln in bulk_text.splitlines() if ln.strip()]
            fb: list[tuple[str, str]] = []
            added_c, skipped_c = 0, 0
            for idx, ln in enumerate(lines, start=1):
                if "," not in ln:
                    skipped_c += 1
                    fb.append(("warning", f"Línea {idx} omitida (falta coma): '{ln}'"))
                    continue
                p_name, p_dom = ln.split(",", 1)
                inferred = SOURCE_TYPE_OFFICIAL if ".gob.ar" in p_dom.lower() else SOURCE_TYPE_MEDIA
                ok, msg = _add_single_source(project, p_name, p_dom, inferred, save_sheet)
                if ok:
                    added_c += 1
                else:
                    skipped_c += 1
                    fb.append(("warning", f"Línea {idx}: {msg}"))
            fb.insert(0, ("success" if added_c else "warning", f"Agregadas: {added_c}. Omitidas: {skipped_c}."))
            st.session_state["sources_feedback"] = fb
            st.rerun()

    st.divider()
    st.markdown("#### Fuentes activas en este proyecto")
    combined = _get_combined_sources()
    if combined:
        st.dataframe(
            pd.DataFrame(combined, columns=["Organismo/Medio", "Dominio", "Tipo", "Origen"]),
            use_container_width=True,
            hide_index=True,
        )


# ----------------------------------------------------------------------
# Pestaña 3: Configuración del Proyecto (Solo Admin / Director del Proyecto)
# ----------------------------------------------------------------------
def render_project_settings_tab(
    db: DatabaseService, user: dict[str, Any], project: dict[str, Any]
) -> None:
    st.subheader(f"Configuración del Proyecto — {project['name']}")
    st.caption(
        "Solo el Director de Proyecto y el Administrador pueden modificar el Sheet/Drive vinculado, "
        "los motores gratuitos habilitados y gestionar los miembros del proyecto."
    )

    col_cfg, col_members = st.columns([3, 2])

    with col_cfg:
        st.markdown("#### Google Workspace y Motores de Búsqueda")
        with st.form("form_project_settings"):
            desc = st.text_area("Descripción del proyecto", value=project.get("description", ""), height=70)
            sheet_url = st.text_input(
                "Enlace del Google Sheet del proyecto",
                value=project.get("sheet_url", ""),
                placeholder="https://docs.google.com/spreadsheets/d/...",
            )
            folder_url = st.text_input(
                "Enlace de la Carpeta de Drive Compartida del proyecto",
                value=project.get("drive_folder_url", ""),
                placeholder="https://drive.google.com/drive/folders/...",
            )

            st.markdown("**Motores de búsqueda habilitados (ocultos para Investigadores):**")
            cur_engines = project.get("enabled_engines", {})
            new_engines: dict[str, bool] = {}
            for eng_key, eng_label in ENGINE_LABELS.items():
                new_engines[eng_key] = st.checkbox(
                    eng_label, value=bool(cur_engines.get(eng_key, False)), key=f"eng_{project['id']}_{eng_key}"
                )

            with st.expander("Claves opcionales Google Custom Search (.gob.ar)"):
                cse_key = st.text_input("GOOGLE_CSE_API_KEY", value=project.get("cse_api_key", ""), type="password")
                cse_cx = st.text_input("GOOGLE_CSE_CX", value=project.get("cse_cx", ""))

            save_btn = st.form_submit_button("💾 Guardar configuración del proyecto", type="primary")

        if save_btn:
            try:
                sid = extract_sheet_id(sheet_url) if sheet_url.strip() else ""
                fid = extract_folder_id(folder_url) if folder_url.strip() else ""
                updated = db.update_project_config(
                    actor_email=user["email"],
                    project_id=project["id"],
                    sheet_url=sheet_url,
                    sheet_id=sid,
                    drive_folder_url=folder_url,
                    drive_folder_id=fid,
                    enabled_engines=new_engines,
                    cse_api_key=cse_key,
                    cse_cx=cse_cx,
                    description=desc,
                )
                _sync_project_sheet_cache(updated)
                st.success("Configuración del proyecto actualizada correctamente.")
                st.rerun()
            except Exception as exc:
                st.error(f"Error al guardar configuración: {exc}")

        # Botón para inicializar pestañas del Sheet si faltan
        status = st.session_state.get("project_sheet_status")
        service = _get_gws_service()
        if service and project.get("sheet_id") and status and status.get("can_edit") and status.get("missing_tabs"):
            st.warning(f"Faltan pestañas en el Sheet: {', '.join(status['missing_tabs'])}")
            if st.button("🛠️ Inicializar pestañas del Sheet del proyecto"):
                try:
                    created_tabs = service.initialize_sheet_structure(project["sheet_id"])
                    _sync_project_sheet_cache(project)
                    st.success(f"Pestañas inicializadas: {', '.join(created_tabs)}")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Error al inicializar el Sheet: {exc}")

    with col_members:
        st.markdown("#### Miembros del Proyecto")
        is_global_admin = user["global_role"] == ROLE_ADMIN
        all_active_users = db.list_users(only_active=True)
        existing_members = db.list_project_members(project["id"])
        existing_ids = {m["user_id"] for m in existing_members}
        invitable_existing = [u for u in all_active_users if u["id"] not in existing_ids]

        # Formulario principal: invitar por correo institucional UNM (o seleccionar existente)
        st.markdown(
            "##### Invitar miembro" if is_global_admin else "##### Invitar Investigador al proyecto"
        )
        with st.form("form_invite_member_email", clear_on_submit=True):
            allowed_hint = ", ".join(f"@{d}" for d in ALLOWED_DOMAINS)
            invite_email = st.text_input(
                "Correo institucional UNM",
                placeholder="investigador@docentes.unm.edu.ar",
                help=f"Dominios permitidos: {allowed_hint}",
            )
            invite_name = st.text_input(
                "Nombre y Apellido (opcional)",
                placeholder="Ej: María Pérez",
            )
            if is_global_admin:
                p_role = st.selectbox(
                    "Rol en este proyecto",
                    options=list(PROJECT_ROLES),
                    format_func=lambda r: ROLE_LABELS[r],
                    index=1,
                )
            else:
                p_role = ROLE_USER
                st.caption("Rol asignado en el proyecto: **Investigador**")

            inv_btn = st.form_submit_button("➕ Invitar al proyecto", type="primary")

        if inv_btn:
            try:
                invited = db.add_project_member(
                    actor_email=user["email"],
                    project_id=project["id"],
                    member_email=invite_email,
                    project_role=p_role,
                    full_name=invite_name,
                )
                st.success(
                    f"Se invitó a **{invited['email']}** al proyecto con rol **{ROLE_LABELS[p_role]}**."
                )
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

        if invitable_existing:
            with st.expander("O seleccionar un usuario ya registrado en el sistema"):
                with st.form("form_invite_existing_member"):
                    selected_email = st.selectbox(
                        "Usuario registrado",
                        options=[u["email"] for u in invitable_existing],
                        format_func=lambda em: next(
                            f"{u['email']} ({u['full_name'] or ROLE_LABELS.get(u['global_role'], u['global_role'])})"
                            for u in invitable_existing
                            if u["email"] == em
                        ),
                    )
                    if is_global_admin:
                        p_role_ex = st.selectbox(
                            "Rol en este proyecto",
                            options=list(PROJECT_ROLES),
                            format_func=lambda r: ROLE_LABELS[r],
                            index=1,
                            key="role_existing_invite",
                        )
                    else:
                        p_role_ex = ROLE_USER
                        st.caption("Rol asignado: **Investigador**")
                    inv_ex_btn = st.form_submit_button("Agregar usuario existente")

                if inv_ex_btn:
                    try:
                        db.add_project_member(
                            actor_email=user["email"],
                            project_id=project["id"],
                            member_email=selected_email,
                            project_role=p_role_ex,
                        )
                        st.success(
                            f"Usuario {selected_email} agregado como {ROLE_LABELS[p_role_ex]}."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        if existing_members:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Correo": m["email"],
                            "Nombre": m["full_name"] or "-",
                            "Rol en Proyecto": ROLE_LABELS.get(m["project_role"], m["project_role"]),
                        }
                        for m in existing_members
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )

            removable = [
                m
                for m in existing_members
                if m["email"] != user["email"]
                and (is_global_admin or (m["project_role"] == ROLE_USER and m["global_role"] != ROLE_ADMIN))
            ]
            if removable:
                rem_map = {m["email"]: m["user_id"] for m in removable}
                rem_email = st.selectbox("Quitar miembro del proyecto", options=list(rem_map.keys()))
                if st.button("Quitar acceso", type="secondary"):
                    try:
                        db.remove_project_member(user["email"], project["id"], rem_map[rem_email])
                        st.success(f"Se quitó a {rem_email} del proyecto.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


# ----------------------------------------------------------------------
# Dashboard de Administración de Plataforma (Solo Rol Administrador)
# ----------------------------------------------------------------------
def render_admin_dashboard(db: DatabaseService, user: dict[str, Any]) -> None:
    st.title("Panel de Administración de Plataforma")
    st.caption(
        f"{APP_TITLE} · Gobierno centralizado de proyectos, usuarios institucionales UNM, "
        "auditoría y diagnóstico del sistema."
    )

    stats = db.get_platform_stats()
    oauth_ok = is_web_oauth_configured()

    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        st.markdown(
            f"""
            <div class="unm-kpi-card">
                <div class="unm-kpi-label">Proyectos Activos</div>
                <div class="unm-kpi-val">{stats['active_projects']}</div>
                <div class="unm-kpi-sub">{stats['projects_with_sheet']} con Sheet · {stats['projects_with_drive']} con Drive</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k2:
        st.markdown(
            f"""
            <div class="unm-kpi-card accent-cobalt">
                <div class="unm-kpi-label">Usuarios Whitelist</div>
                <div class="unm-kpi-val">{stats['active_users']}</div>
                <div class="unm-kpi-sub">{stats['suspended_users']} suspendidos · {stats['total_users']} totales</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k3:
        st.markdown(
            f"""
            <div class="unm-kpi-card accent-sky">
                <div class="unm-kpi-label">Distribución de Roles</div>
                <div class="unm-kpi-val">{stats['directors_count']} / {stats['researchers_count']}</div>
                <div class="unm-kpi-sub">{stats['admins_count']} Admin · {stats['directors_count']} Dir · {stats['researchers_count']} Inv</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k4:
        st.markdown(
            f"""
            <div class="unm-kpi-card">
                <div class="unm-kpi-label">Actividad Global</div>
                <div class="unm-kpi-val">{stats['total_searches']}</div>
                <div class="unm-kpi-sub">búsquedas · {stats['total_exports']} exportaciones</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k5:
        auth_state = "OAuth Web" if oauth_ok else "Modo Dev"
        auth_sub = "Google OAuth 2.0 activo" if oauth_ok else "DEV_AUTH_BYPASS activo"
        st.markdown(
            f"""
            <div class="unm-kpi-card accent-cobalt">
                <div class="unm-kpi-label">Autenticación</div>
                <div class="unm-kpi-val" style="font-size:1.3rem;padding-top:0.2rem;">{auth_state}</div>
                <div class="unm-kpi-sub">{auth_sub}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown("<div style='height:0.9rem;'></div>", unsafe_allow_html=True)

    tab_proj, tab_users, tab_audit, tab_sys = st.tabs(
        [
            "📂 Proyectos de la Plataforma",
            "👥 Usuarios y Roles (UNM)",
            "📜 Auditoría y Actividad",
            "⚙️ Estado del Sistema",
        ]
    )

    # --- TAB 1: PROYECTOS DE LA PLATAFORMA ---
    with tab_proj:
        all_projects = db.list_all_projects_summary()

        col_act, col_new = st.columns([3, 2])
        with col_act:
            st.markdown("#### Acceso y Gestión de Proyectos")
            if all_projects:
                proj_by_id = {p["id"]: p for p in all_projects}
                sel_pid = st.selectbox(
                    "Seleccioná un proyecto para ingresar o administrar",
                    options=list(proj_by_id.keys()),
                    format_func=lambda pid: (
                        f"{proj_by_id[pid]['name']} "
                        f"({'Activo' if proj_by_id[pid]['is_active'] else 'Archivado'})"
                    ),
                    key="admin_dash_proj_select",
                )
                chosen_proj = proj_by_id[sel_pid]

                b1, b2, b3 = st.columns([2, 1.5, 1.5])
                with b1:
                    if st.button(
                        "🚀 Ingresar al proyecto",
                        type="primary",
                        use_container_width=True,
                        disabled=not bool(chosen_proj["is_active"]),
                        help="Abre el proyecto con todos los permisos de Administrador (Búsqueda, Fuentes y Configuración).",
                    ):
                        st.session_state["active_project_id"] = chosen_proj["id"]
                        _clear_project_runtime_cache()
                        st.session_state["admin_view"] = "project"
                        _sync_project_sheet_cache(chosen_proj)
                        st.rerun()
                with b2:
                    if chosen_proj["is_active"]:
                        if st.button("📦 Archivar proyecto", use_container_width=True):
                            db.set_project_active(user["email"], chosen_proj["id"], False)
                            if st.session_state.get("active_project_id") == chosen_proj["id"]:
                                st.session_state["active_project_id"] = None
                            st.success(f"Proyecto '{chosen_proj['name']}' archivado.")
                            st.rerun()
                    else:
                        if st.button("♻️ Reactivar proyecto", use_container_width=True):
                            db.set_project_active(user["email"], chosen_proj["id"], True)
                            st.success(f"Proyecto '{chosen_proj['name']}' reactivado.")
                            st.rerun()
                with b3:
                    if chosen_proj.get("sheet_url"):
                        st.link_button("📊 Abrir Sheet", chosen_proj["sheet_url"], use_container_width=True)
            else:
                st.info("Todavía no hay proyectos creados en la plataforma.")

        with col_new:
            st.markdown("#### Alta rápida de Proyecto")
            with st.form("form_admin_create_project", clear_on_submit=True):
                p_name = st.text_input("Nombre del proyecto", placeholder="Ej: Observatorio Social 2026")
                p_desc = st.text_input("Descripción breve (opcional)")
                p_dir_email = st.text_input(
                    "Director de Proyecto inicial (opcional)",
                    placeholder="director@docentes.unm.edu.ar",
                    help="Si indicás un correo UNM activo, se lo asigna como Director de este proyecto.",
                )
                p_sheet = st.text_input("URL Google Sheet (opcional)")
                p_folder = st.text_input("URL Carpeta Drive (opcional)")
                create_sub = st.form_submit_button("➕ Crear proyecto", type="primary")

            if create_sub:
                try:
                    sid = extract_sheet_id(p_sheet) if p_sheet.strip() else ""
                    fid = extract_folder_id(p_folder) if p_folder.strip() else ""
                    created = db.create_project(
                        actor_email=user["email"],
                        name=p_name,
                        description=p_desc,
                        sheet_url=p_sheet,
                        sheet_id=sid,
                        drive_folder_url=p_folder,
                        drive_folder_id=fid,
                    )
                    if p_dir_email.strip():
                        db.add_project_member(
                            actor_email=user["email"],
                            project_id=created["id"],
                            member_email=p_dir_email.strip(),
                            project_role=ROLE_DIRECTOR,
                        )
                    st.success(f"Proyecto '{created['name']}' creado correctamente.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Error al crear el proyecto: {exc}")

        st.divider()
        st.markdown("#### Listado General de Proyectos")
        if all_projects:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Proyecto": p["name"],
                            "Estado": "Activo" if p["is_active"] else "Archivado",
                            "Directores": ", ".join(p["director_emails"]) or "-",
                            "Investigadores": p["researcher_count"],
                            "Sheet": "✅ Configurado" if p["sheet_id"] else "⚠️ Pendiente",
                            "Drive": "✅ Configurado" if p["drive_folder_id"] else "⚠️ Pendiente",
                            "Motores": f"{p['enabled_engines_count']}/{len(ENGINE_LABELS)}",
                            "Actualizado": p["updated_at"],
                        }
                        for p in all_projects
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )

    # --- TAB 2: USUARIOS Y ROLES (WHITELIST UNM) ---
    with tab_users:
        allowed_str = ", ".join(f"@{d}" for d in ALLOWED_DOMAINS)
        st.caption(f"Gestión centralizada de accesos institucionales ({allowed_str}) y roles globales.")

        col_form, col_list = st.columns([2, 3.2])
        with col_form:
            st.markdown("#### Alta / Edición de Usuario")
            with st.form("form_admin_user", clear_on_submit=True):
                email_in = st.text_input("Correo institucional UNM", placeholder="usuario@unm.edu.ar")
                name_in = st.text_input("Nombre y Apellido (opcional)")
                role_in = st.selectbox(
                    "Rol global",
                    options=list(GLOBAL_ROLES),
                    format_func=lambda r: ROLE_LABELS[r],
                    index=2,
                )
                active_in = st.checkbox("Usuario habilitado (activo)", value=True)
                sub = st.form_submit_button("💾 Guardar usuario", type="primary")

            if sub:
                try:
                    saved = db.upsert_user(
                        actor_email=user["email"],
                        email=email_in,
                        full_name=name_in,
                        global_role=role_in,
                        is_active=active_in,
                    )
                    st.success(
                        f"Usuario '{saved['email']}' guardado como {ROLE_LABELS[saved['global_role']]} "
                        f"({'Activo' if saved['is_active'] else 'Suspendido'})."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        with col_list:
            st.markdown("#### Directorio de Usuarios UNM")
            users_all = db.list_users_with_project_counts(only_active=False)

            f1, f2, f3 = st.columns([2, 1.3, 1.2])
            with f1:
                q_user = st.text_input("Buscar por correo o nombre", placeholder="Filtrar...", key="admin_q_user")
            with f2:
                role_filter = st.selectbox(
                    "Rol",
                    options=["all", *GLOBAL_ROLES],
                    format_func=lambda r: "Todos los roles" if r == "all" else ROLE_LABELS[r],
                    key="admin_role_filter",
                )
            with f3:
                state_filter = st.selectbox(
                    "Estado",
                    options=["all", "active", "suspended"],
                    format_func=lambda s: {"all": "Todos", "active": "Activos", "suspended": "Suspendidos"}[s],
                    key="admin_state_filter",
                )

            filtered_users = [
                u
                for u in users_all
                if (role_filter == "all" or u["global_role"] == role_filter)
                and (
                    state_filter == "all"
                    or (state_filter == "active" and u["is_active"])
                    or (state_filter == "suspended" and not u["is_active"])
                )
                and (
                    not q_user.strip()
                    or q_user.strip().lower() in u["email"].lower()
                    or q_user.strip().lower() in (u["full_name"] or "").lower()
                )
            ]

            if filtered_users:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Correo": u["email"],
                                "Nombre": u["full_name"] or "-",
                                "Rol Global": ROLE_LABELS.get(u["global_role"], u["global_role"]),
                                "Proyectos": u["project_count"],
                                "Estado": "Activo" if u["is_active"] else "Suspendido",
                                "Alta": u["created_at"],
                            }
                            for u in filtered_users
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.info("No hay usuarios que coincidan con los filtros aplicados.")

    # --- TAB 3: AUDITORÍA Y ACTIVIDAD ---
    with tab_audit:
        st.markdown("#### Registro de Auditoría Global")
        logs = db.list_audit_logs(limit=200)
        if logs:
            df_logs = pd.DataFrame(logs)
            af1, af2, af3 = st.columns(3)
            with af1:
                actions = ["Todas"] + sorted(df_logs["action"].unique().tolist())
                sel_action = st.selectbox("Filtrar por acción", actions, key="audit_action_f")
            with af2:
                proj_names = ["Todos"] + sorted(df_logs["project_name"].unique().tolist())
                sel_proj = st.selectbox("Filtrar por proyecto", proj_names, key="audit_proj_f")
            with af3:
                users_in_log = ["Todos"] + sorted(df_logs["user_email"].unique().tolist())
                sel_user = st.selectbox("Filtrar por usuario", users_in_log, key="audit_user_f")

            view_logs = df_logs.copy()
            if sel_action != "Todas":
                view_logs = view_logs[view_logs["action"] == sel_action]
            if sel_proj != "Todos":
                view_logs = view_logs[view_logs["project_name"] == sel_proj]
            if sel_user != "Todos":
                view_logs = view_logs[view_logs["user_email"] == sel_user]

            st.dataframe(
                view_logs[["created_at", "user_email", "project_name", "action", "details"]],
                use_container_width=True,
                hide_index=True,
            )
            st.download_button(
                "⬇️ Exportar auditoría (CSV)",
                data=view_logs.to_csv(index=False).encode("utf-8-sig"),
                file_name=f"auditoria_plataforma_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
                mime="text/csv",
            )
        else:
            st.info("Sin eventos registrados todavía.")

    # --- TAB 4: ESTADO DEL SISTEMA ---
    with tab_sys:
        st.markdown("#### Configuración y Diagnóstico de la Plataforma")
        db_file = Path(DATABASE_PATH)
        db_size_kb = round(db_file.stat().st_size / 1024, 1) if db_file.exists() else 0.0

        c_sys1, c_sys2 = st.columns(2)
        with c_sys1:
            st.markdown("**Seguridad y Acceso**")
            st.table(
                pd.DataFrame(
                    [
                        {"Parámetro": "Nombre de la plataforma", "Valor": APP_TITLE},
                        {"Parámetro": "Dominios UNM permitidos", "Valor": ", ".join(f"@{d}" for d in ALLOWED_DOMAINS)},
                        {"Parámetro": "Google OAuth 2.0 Web", "Valor": "Configurado ✅" if oauth_ok else "Pendiente ⚠️"},
                        {"Parámetro": "Redirect URI OAuth", "Valor": OAUTH_REDIRECT_URI},
                        {"Parámetro": "Modo Desarrollo (DEV_AUTH_BYPASS)", "Valor": "ACTIVO ⚠️" if DEV_AUTH_BYPASS else "Desactivado ✅"},
                    ]
                )
            )
        with c_sys2:
            st.markdown("**Datos y Motores por Defecto**")
            st.table(
                pd.DataFrame(
                    [
                        {"Parámetro": "Corte histórico estricto", "Valor": CUTOFF_DATE.strftime("%d/%m/%Y")},
                        {"Parámetro": "Base de datos SQLite", "Valor": str(db_file)},
                        {"Parámetro": "Tamaño de la base", "Valor": f"{db_size_kb} KB"},
                        {"Parámetro": "Eventos de auditoría", "Valor": str(stats["total_events"])},
                        {
                            "Parámetro": "Motores activos por defecto",
                            "Valor": ", ".join(
                                k for k, v in DEFAULT_ENABLED_ENGINES.items() if v
                            ),
                        },
                    ]
                )
            )


# ----------------------------------------------------------------------
# Punto de entrada principal
# ----------------------------------------------------------------------
def main() -> None:
    _init_session_state()
    db = _get_db()
    _handle_oauth_callback(db)

    # Revalidación estricta contra DB en cada ejecución (si un Admin revoca acceso, se expulsa en el acto)
    session_user = st.session_state.get("current_user")
    if session_user:
        fresh_user = db.get_user_by_email(session_user["email"])
        if not fresh_user or not fresh_user.get("is_active"):
            st.session_state["current_user"] = None
            st.session_state["google_creds"] = None
            st.session_state["auth_error"] = "Tu cuenta fue deshabilitada por un Administrador."
            st.rerun()
        st.session_state["current_user"] = fresh_user
        session_user = fresh_user

    if not session_user:
        render_login_screen(db)
        return

    _inject_unm_base_styles(is_login=False)
    projects = db.get_projects_for_user(session_user)
    active_project = render_sidebar(db, session_user, projects)
    is_admin = session_user["global_role"] == ROLE_ADMIN

    # Vista por defecto del Administrador: Dashboard de Plataforma
    if is_admin and (st.session_state.get("admin_view", "dashboard") == "dashboard" or not active_project):
        render_admin_dashboard(db, session_user)
        st.markdown(
            f'<div class="unm-footer">{FOOTER_TEXT}</div>',
            unsafe_allow_html=True,
        )
        return

    # Si el Administrador ingresó a un proyecto específico, mostrar barra de contexto + botón de regreso
    if is_admin and active_project:
        b_col1, b_col2 = st.columns([4, 1.4])
        with b_col1:
            st.markdown(
                f'<div class="unm-admin-banner">'
                f"🛡️ <strong>Modo Administrador dentro del proyecto:</strong> {active_project['name']} "
                f"— Tenés acceso total para buscar, curar fuentes y modificar la configuración del proyecto."
                f"</div>",
                unsafe_allow_html=True,
            )
        with b_col2:
            if st.button("← Volver al Dashboard", use_container_width=True):
                st.session_state["admin_view"] = "dashboard"
                st.rerun()

    st.title(APP_TITLE)

    can_manage_active = bool(
        active_project and db.can_manage_project(session_user, active_project["id"])
    )

    tab_labels: list[str] = []
    if active_project:
        tab_labels.extend(["🔎 Búsqueda y Curación", "🌐 Cargar Fuentes"])
        if can_manage_active:
            tab_labels.append("⚙️ Configuración del Proyecto")

    if not tab_labels:
        st.info(
            "Aún no pertenecés a ningún proyecto activo. Solicitá al Director de Proyecto "
            "que te invite a tu proyecto de investigación."
        )
        st.markdown(
            f'<div class="unm-footer">{FOOTER_TEXT}</div>',
            unsafe_allow_html=True,
        )
        return

    tabs = st.tabs(tab_labels)
    tab_idx = 0
    if active_project:
        with tabs[tab_idx]:
            render_search_tab(db, session_user, active_project)
        tab_idx += 1

        with tabs[tab_idx]:
            render_sources_tab(active_project)
        tab_idx += 1

        if can_manage_active:
            with tabs[tab_idx]:
                render_project_settings_tab(db, session_user, active_project)
            tab_idx += 1

    st.markdown(
        f'<div class="unm-footer">{FOOTER_TEXT}</div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
