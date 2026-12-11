"""Autenticación Google OAuth 2.0 Web con validación de dominio UNM, CSRF state y Whitelist."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

import requests
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from config import (
    ALLOWED_DOMAINS,
    APP_SECRET_KEY,
    GOOGLE_OAUTH_CLIENT_ID,
    GOOGLE_OAUTH_CLIENT_SECRET,
    GOOGLE_SCOPES,
    OAUTH_REDIRECT_URI,
)
from services.database import DatabaseService, validate_unm_email

_USED_NONCES: set[str] = set()
_STATE_TTL_SECONDS: int = 600


def is_web_oauth_configured() -> bool:
    """Verifica si las credenciales OAuth 2.0 Web están configuradas en el entorno."""
    return bool(GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET and OAUTH_REDIRECT_URI)


def _build_client_config() -> dict[str, Any]:
    return {
        "web": {
            "client_id": GOOGLE_OAUTH_CLIENT_ID,
            "client_secret": GOOGLE_OAUTH_CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [OAUTH_REDIRECT_URI],
        }
    }


def generate_signed_state() -> str:
    """Genera un parámetro CSRF `state` firmado con HMAC-SHA256 y timestamp."""
    ts = str(int(time.time()))
    nonce = secrets.token_urlsafe(16)
    payload = f"{ts}.{nonce}"
    sig = hmac.new(
        APP_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{sig}"


def verify_signed_state(state: str) -> bool:
    """Valida firma HMAC, vigencia (10 min) y uso único del parámetro CSRF `state`."""
    if not state or state.count(".") != 2:
        return False
    ts_str, nonce, sig = state.split(".", 2)
    try:
        ts = int(ts_str)
    except ValueError:
        return False
    if abs(int(time.time()) - ts) > _STATE_TTL_SECONDS:
        return False

    payload = f"{ts_str}.{nonce}"
    expected = hmac.new(
        APP_SECRET_KEY.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False

    if nonce in _USED_NONCES:
        return False
    _USED_NONCES.add(nonce)
    if len(_USED_NONCES) > 2000:
        _USED_NONCES.clear()
    return True


def build_google_login_url() -> str:
    """Construye la URL de autorización Google OAuth 2.0 Web."""
    if not is_web_oauth_configured():
        raise RuntimeError(
            "Faltan GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET o OAUTH_REDIRECT_URI."
        )
    flow = Flow.from_client_config(
        _build_client_config(),
        scopes=GOOGLE_SCOPES,
        redirect_uri=OAUTH_REDIRECT_URI,
    )
    state = generate_signed_state()
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="select_account",
        state=state,
    )
    return auth_url


def exchange_code_and_authorize(
    code: str, state: str, db: DatabaseService
) -> tuple[dict[str, Any], Credentials]:
    """Intercambia el `code` OAuth, verifica dominio UNM y valida la whitelist en DB.

    Retorna `(user_record, google_credentials)` aislados para la sesión del usuario.
    """
    if not verify_signed_state(state):
        raise PermissionError("Token de seguridad (state) inválido o expirado. Intentá ingresar nuevamente.")

    flow = Flow.from_client_config(
        _build_client_config(),
        scopes=GOOGLE_SCOPES,
        redirect_uri=OAUTH_REDIRECT_URI,
    )
    flow.fetch_token(code=code)
    creds: Credentials = flow.credentials

    # Consultar identidad verificada del usuario en Google
    resp = requests.get(
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {creds.token}"},
        timeout=15,
    )
    resp.raise_for_status()
    info = resp.json()

    raw_email = str(info.get("email", "")).strip().lower()
    verified = bool(info.get("verified_email", False))
    full_name = str(info.get("name", "")).strip()

    if not verified or not raw_email:
        raise PermissionError("La cuenta de Google no posee un correo electrónico verificado.")

    # Capa 1: Validación estricta de dominio institucional UNM
    try:
        email = validate_unm_email(raw_email)
    except ValueError as exc:
        db.log_event(raw_email or "unknown", "login_rejected_domain", str(exc))
        allowed_str = ", ".join(f"@{d}" for d in ALLOWED_DOMAINS)
        raise PermissionError(
            f"Acceso denegado: la cuenta '{raw_email}' no pertenece a los dominios habilitados ({allowed_str})."
        ) from exc

    # Capa 2: Validación estricta contra Whitelist administrada en DB
    user = db.get_user_by_email(email)
    if not user or not user.get("is_active"):
        db.log_event(email, "login_rejected_whitelist", "Usuario no habilitado en whitelist")
        raise PermissionError(
            f"La cuenta '{email}' pertenece a la UNM pero aún no fue habilitada por un Administrador. "
            "Solicitá el alta previa en el panel de administración."
        )

    db.update_user_name_on_login(email, full_name)
    user = db.get_user_by_email(email) or user
    db.log_event(email, "login_success", f"role={user['global_role']}")
    return user, creds
