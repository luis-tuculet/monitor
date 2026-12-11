"""Capa de persistencia SQLite (WAL) con modelo RBAC multiusuario y multiproyecto."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from config import (
    ALLOWED_DOMAINS,
    DATABASE_PATH,
    DEFAULT_ENABLED_ENGINES,
    GLOBAL_ROLES,
    PROJECT_ROLES,
    ROLE_ADMIN,
    ROLE_DIRECTOR,
    ROLE_USER,
    SUPERADMIN_EMAIL,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def validate_unm_email(email: str) -> str:
    """Normaliza y valida que el correo pertenezca a los dominios institucionales permitidos."""
    clean = (email or "").strip().lower()
    if "@" not in clean or clean.count("@") != 1:
        raise ValueError(f"Correo electrónico inválido: '{email}'.")
    local, domain = clean.split("@", 1)
    if not local or domain not in ALLOWED_DOMAINS:
        allowed_str = ", ".join(f"@{d}" for d in ALLOWED_DOMAINS)
        raise ValueError(
            f"El dominio '@{domain}' no está autorizado. "
            f"Solo se permiten cuentas institucionales: {allowed_str}."
        )
    return clean


class DatabaseService:
    """Gestor de base de datos SQLite en modo WAL para usuarios, proyectos y auditoría."""

    def __init__(self, db_path: str = DATABASE_PATH) -> None:
        self.db_path = db_path
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Crea las tablas si no existen y registra el SUPERADMIN_EMAIL inicial si está configurado."""
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL DEFAULT '',
                    global_role TEXT NOT NULL CHECK(global_role IN ('admin', 'director', 'user')),
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL DEFAULT 'system'
                );

                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    sheet_url TEXT NOT NULL DEFAULT '',
                    sheet_id TEXT NOT NULL DEFAULT '',
                    drive_folder_url TEXT NOT NULL DEFAULT '',
                    drive_folder_id TEXT NOT NULL DEFAULT '',
                    enabled_engines_json TEXT NOT NULL,
                    cse_api_key TEXT NOT NULL DEFAULT '',
                    cse_cx TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS project_members (
                    project_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    project_role TEXT NOT NULL CHECK(project_role IN ('director', 'user')),
                    added_by TEXT NOT NULL,
                    added_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, user_id),
                    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_email TEXT NOT NULL,
                    project_id INTEGER,
                    action TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

            # Bootstrap automático del Superadministrador inicial desde .env
            if SUPERADMIN_EMAIL:
                try:
                    valid_admin = validate_unm_email(SUPERADMIN_EMAIL)
                    conn.execute(
                        """
                        INSERT INTO users (email, full_name, global_role, is_active, created_at, created_by)
                        VALUES (?, ?, 'admin', 1, ?, 'env_bootstrap')
                        ON CONFLICT(email) DO UPDATE SET global_role='admin', is_active=1
                        """,
                        (valid_admin, "Administrador Inicial", _utc_now()),
                    )
                except ValueError:
                    pass

    # ------------------------------------------------------------------
    # Auditoría
    # ------------------------------------------------------------------
    def log_event(
        self,
        user_email: str,
        action: str,
        details: str = "",
        project_id: int | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (user_email, project_id, action, details, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_email.lower(), project_id, action, details[:500], _utc_now()),
            )

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.created_at, a.user_email, COALESCE(p.name, '-') AS project_name,
                       a.action, a.details
                FROM audit_logs a
                LEFT JOIN projects p ON p.id = a.project_id
                ORDER BY a.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Usuarios (Whitelist UNM y Roles Globales)
    # ------------------------------------------------------------------
    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def list_users(self, only_active: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM users"
        if only_active:
            query += " WHERE is_active = 1"
        query += " ORDER BY global_role ASC, email ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(query).fetchall()]

    def upsert_user(
        self,
        actor_email: str,
        email: str,
        full_name: str,
        global_role: str,
        is_active: bool = True,
    ) -> dict[str, Any]:
        """Solo un Administrador activo puede dar de alta o modificar usuarios en la whitelist."""
        actor = self.get_user_by_email(actor_email)
        if not actor or not actor["is_active"] or actor["global_role"] != ROLE_ADMIN:
            raise PermissionError("Solo un Administrador puede gestionar la lista blanca de usuarios.")

        valid_email = validate_unm_email(email)
        if global_role not in GLOBAL_ROLES:
            raise ValueError(f"Rol global inválido: '{global_role}'.")

        existing = self.get_user_by_email(valid_email)
        if (
            existing
            and existing["global_role"] == ROLE_ADMIN
            and existing["is_active"]
            and (global_role != ROLE_ADMIN or not is_active)
        ):
            with self._connect() as conn:
                active_admins = conn.execute(
                    "SELECT COUNT(*) FROM users WHERE global_role = 'admin' AND is_active = 1"
                ).fetchone()[0]
            if active_admins <= 1:
                raise ValueError(
                    "No se puede suspender ni cambiar el rol del único Administrador activo de la plataforma."
                )

        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (email, full_name, global_role, is_active, created_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(email) DO UPDATE SET
                    full_name = CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE users.full_name END,
                    global_role = excluded.global_role,
                    is_active = excluded.is_active
                """,
                (valid_email, full_name.strip(), global_role, int(is_active), now, actor_email),
            )
            row = conn.execute("SELECT * FROM users WHERE email = ?", (valid_email,)).fetchone()

        self.log_event(
            actor_email,
            "user_upsert",
            f"email={valid_email}, role={global_role}, active={is_active}",
        )
        return dict(row)

    def update_user_name_on_login(self, email: str, full_name: str) -> None:
        if not full_name.strip():
            return
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET full_name = ? WHERE email = ? AND (full_name = '' OR full_name = 'Administrador Inicial')",
                (full_name.strip(), email.strip().lower()),
            )

    # ------------------------------------------------------------------
    # Proyectos y Membresías (Aislamiento Multiproyecto)
    # ------------------------------------------------------------------
    def _deserialize_project(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            engines = json.loads(d.get("enabled_engines_json") or "{}")
        except ValueError:
            engines = {}
        d["enabled_engines"] = {**DEFAULT_ENABLED_ENGINES, **engines}
        return d

    def create_project(
        self,
        actor_email: str,
        name: str,
        description: str = "",
        sheet_url: str = "",
        sheet_id: str = "",
        drive_folder_url: str = "",
        drive_folder_id: str = "",
    ) -> dict[str, Any]:
        """Crea un proyecto (permitido para `admin` y `director`) y asigna al creador como director."""
        actor = self.get_user_by_email(actor_email)
        if not actor or not actor["is_active"] or actor["global_role"] not in (ROLE_ADMIN, ROLE_DIRECTOR):
            raise PermissionError("Solo un Administrador o Director de Proyecto puede crear proyectos.")

        clean_name = name.strip()
        if not clean_name:
            raise ValueError("El nombre del proyecto no puede estar vacío.")

        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO projects (
                    name, description, sheet_url, sheet_id, drive_folder_url, drive_folder_id,
                    enabled_engines_json, created_by, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_name,
                    description.strip(),
                    sheet_url.strip(),
                    sheet_id.strip(),
                    drive_folder_url.strip(),
                    drive_folder_id.strip(),
                    json.dumps(DEFAULT_ENABLED_ENGINES),
                    actor["email"],
                    now,
                    now,
                ),
            )
            project_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO project_members (project_id, user_id, project_role, added_by, added_at)
                VALUES (?, ?, 'director', ?, ?)
                """,
                (project_id, actor["id"], actor["email"], now),
            )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()

        self.log_event(actor["email"], "project_create", f"name={clean_name}", project_id=project_id)
        return self._deserialize_project(row)

    def can_manage_project(self, user: dict[str, Any], project_id: int) -> bool:
        """Retorna True si el usuario es Admin global o Director de ese proyecto específico."""
        if not user or not user.get("is_active"):
            return False
        if user["global_role"] == ROLE_ADMIN:
            return True
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT project_role FROM project_members
                WHERE project_id = ? AND user_id = ?
                """,
                (project_id, user["id"]),
            ).fetchone()
            return bool(row and row["project_role"] == ROLE_DIRECTOR)

    def get_projects_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Devuelve únicamente los proyectos accesibles para el usuario (todos si es Admin)."""
        if not user or not user.get("is_active"):
            return []
        with self._connect() as conn:
            if user["global_role"] == ROLE_ADMIN:
                rows = conn.execute(
                    "SELECT *, 'admin' AS effective_role FROM projects WHERE is_active = 1 ORDER BY name ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT p.*, pm.project_role AS effective_role
                    FROM projects p
                    INNER JOIN project_members pm ON pm.project_id = p.id
                    WHERE pm.user_id = ? AND p.is_active = 1
                    ORDER BY p.name ASC
                    """,
                    (user["id"],),
                ).fetchall()
            return [self._deserialize_project(r) for r in rows]

    def get_project_by_id(self, project_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._deserialize_project(row) if row else None

    def update_project_config(
        self,
        actor_email: str,
        project_id: int,
        sheet_url: str,
        sheet_id: str,
        drive_folder_url: str,
        drive_folder_id: str,
        enabled_engines: dict[str, bool],
        cse_api_key: str = "",
        cse_cx: str = "",
        description: str | None = None,
    ) -> dict[str, Any]:
        """Actualiza Sheet, Carpeta Drive y motores habilitados del proyecto (solo Admin o Director del proyecto)."""
        actor = self.get_user_by_email(actor_email)
        if not actor or not self.can_manage_project(actor, project_id):
            raise PermissionError("No tenés permisos para configurar este proyecto.")

        merged_engines = {**DEFAULT_ENABLED_ENGINES, **enabled_engines}
        now = _utc_now()
        with self._connect() as conn:
            if description is not None:
                conn.execute(
                    """
                    UPDATE projects
                    SET description = ?, sheet_url = ?, sheet_id = ?,
                        drive_folder_url = ?, drive_folder_id = ?,
                        enabled_engines_json = ?, cse_api_key = ?, cse_cx = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        description.strip(),
                        sheet_url.strip(),
                        sheet_id.strip(),
                        drive_folder_url.strip(),
                        drive_folder_id.strip(),
                        json.dumps(merged_engines),
                        cse_api_key.strip(),
                        cse_cx.strip(),
                        now,
                        project_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE projects
                    SET sheet_url = ?, sheet_id = ?,
                        drive_folder_url = ?, drive_folder_id = ?,
                        enabled_engines_json = ?, cse_api_key = ?, cse_cx = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        sheet_url.strip(),
                        sheet_id.strip(),
                        drive_folder_url.strip(),
                        drive_folder_id.strip(),
                        json.dumps(merged_engines),
                        cse_api_key.strip(),
                        cse_cx.strip(),
                        now,
                        project_id,
                    ),
                )
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()

        self.log_event(
            actor["email"],
            "project_update_config",
            f"sheet_id={sheet_id}, folder_id={drive_folder_id}",
            project_id=project_id,
        )
        return self._deserialize_project(row)

    def list_project_members(self, project_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT u.id AS user_id, u.email, u.full_name, u.global_role, u.is_active,
                       pm.project_role, pm.added_by, pm.added_at
                FROM project_members pm
                INNER JOIN users u ON u.id = pm.user_id
                WHERE pm.project_id = ?
                ORDER BY pm.project_role ASC, u.email ASC
                """,
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_project_member(
        self,
        actor_email: str,
        project_id: int,
        member_email: str,
        project_role: str = ROLE_USER,
        full_name: str = "",
    ) -> dict[str, Any]:
        """Invita a un miembro institucional UNM a un proyecto.

        - Administrador: puede asignar rol de Director de Proyecto o Investigador.
        - Director de Proyecto: solo puede invitar con rol de Investigador.
        Si el correo UNM válido aún no existe en la base, se lo da de alta
        automáticamente como Investigador activo. Si estaba suspendido, solo
        un Administrador puede reactivarlo.
        """
        actor = self.get_user_by_email(actor_email)
        if not actor or not self.can_manage_project(actor, project_id):
            raise PermissionError("No tenés permisos para invitar miembros a este proyecto.")

        if project_role not in PROJECT_ROLES:
            raise ValueError(f"Rol de proyecto inválido: '{project_role}'.")

        if actor["global_role"] != ROLE_ADMIN and project_role != ROLE_USER:
            raise PermissionError(
                "Un Director de Proyecto solo puede invitar usuarios con rol de Investigador."
            )

        valid_email = validate_unm_email(member_email)
        target = self.get_user_by_email(valid_email)
        now = _utc_now()

        if target is None:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO users (email, full_name, global_role, is_active, created_at, created_by)
                    VALUES (?, ?, ?, 1, ?, ?)
                    """,
                    (valid_email, full_name.strip(), ROLE_USER, now, actor["email"]),
                )
                target = dict(
                    conn.execute("SELECT * FROM users WHERE email = ?", (valid_email,)).fetchone()
                )
            self.log_event(
                actor["email"],
                "user_invited",
                f"email={valid_email}, global_role={ROLE_USER}",
                project_id=project_id,
            )
        elif not target["is_active"]:
            raise ValueError(
                f"La cuenta '{valid_email}' se encuentra suspendida. "
                "Solo un Administrador puede reactivarla."
            )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO project_members (project_id, user_id, project_role, added_by, added_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, user_id) DO UPDATE SET project_role = excluded.project_role
                """,
                (project_id, target["id"], project_role, actor["email"], now),
            )

        self.log_event(
            actor["email"],
            "project_add_member",
            f"member={target['email']}, role={project_role}",
            project_id=project_id,
        )
        return target

    def remove_project_member(
        self, actor_email: str, project_id: int, user_id: int
    ) -> None:
        actor = self.get_user_by_email(actor_email)
        if not actor or not self.can_manage_project(actor, project_id):
            raise PermissionError("No tenés permisos para quitar miembros de este proyecto.")

        target = self.get_user_by_id(user_id)
        if actor["global_role"] != ROLE_ADMIN and target:
            with self._connect() as conn:
                mem = conn.execute(
                    "SELECT project_role FROM project_members WHERE project_id = ? AND user_id = ?",
                    (project_id, user_id),
                ).fetchone()
            if (mem and mem["project_role"] != ROLE_USER) or target["global_role"] == ROLE_ADMIN:
                raise PermissionError(
                    "Un Director de Proyecto solo puede quitar Investigadores del proyecto."
                )

        with self._connect() as conn:
            conn.execute(
                "DELETE FROM project_members WHERE project_id = ? AND user_id = ?",
                (project_id, user_id),
            )

        self.log_event(
            actor["email"],
            "project_remove_member",
            f"member={target['email'] if target else user_id}",
            project_id=project_id,
        )

    # ------------------------------------------------------------------
    # Analítica y Gestión Global de Plataforma (Solo Administrador)
    # ------------------------------------------------------------------
    def list_users_with_project_counts(self, only_active: bool = False) -> list[dict[str, Any]]:
        where = "WHERE u.is_active = 1" if only_active else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT u.*,
                       COUNT(DISTINCT CASE WHEN p.is_active = 1 THEN pm.project_id END) AS project_count
                FROM users u
                LEFT JOIN project_members pm ON pm.user_id = u.id
                LEFT JOIN projects p ON p.id = pm.project_id
                {where}
                GROUP BY u.id
                ORDER BY u.is_active DESC, u.global_role ASC, u.email ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_all_projects_summary(self) -> list[dict[str, Any]]:
        """Resumen completo de todos los proyectos (activos y archivados) para el Dashboard Admin."""
        with self._connect() as conn:
            projects = conn.execute(
                "SELECT * FROM projects ORDER BY is_active DESC, updated_at DESC, name ASC"
            ).fetchall()
            members = conn.execute(
                """
                SELECT pm.project_id, pm.project_role, u.email
                FROM project_members pm
                INNER JOIN users u ON u.id = pm.user_id
                WHERE u.is_active = 1
                ORDER BY u.email ASC
                """
            ).fetchall()

        by_proj: dict[int, list[dict[str, Any]]] = {}
        for m in members:
            by_proj.setdefault(m["project_id"], []).append(dict(m))

        result: list[dict[str, Any]] = []
        for row in projects:
            proj = self._deserialize_project(row)
            mems = by_proj.get(proj["id"], [])
            directors = [m["email"] for m in mems if m["project_role"] == ROLE_DIRECTOR]
            researchers = [m["email"] for m in mems if m["project_role"] == ROLE_USER]
            proj["member_count"] = len(mems)
            proj["director_emails"] = directors
            proj["researcher_count"] = len(researchers)
            proj["enabled_engines_count"] = sum(
                1 for v in proj.get("enabled_engines", {}).values() if v
            )
            result.append(proj)
        return result

    def set_project_active(
        self, actor_email: str, project_id: int, is_active: bool
    ) -> None:
        """Archiva o reactiva un proyecto (exclusivo de Administrador)."""
        actor = self.get_user_by_email(actor_email)
        if not actor or not actor["is_active"] or actor["global_role"] != ROLE_ADMIN:
            raise PermissionError("Solo un Administrador puede archivar o reactivar proyectos.")

        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET is_active = ?, updated_at = ? WHERE id = ?",
                (int(is_active), _utc_now(), project_id),
            )

        self.log_event(
            actor["email"],
            "project_reactivate" if is_active else "project_archive",
            f"is_active={int(is_active)}",
            project_id=project_id,
        )

    def get_platform_stats(self) -> dict[str, Any]:
        """Métricas agregadas para el Dashboard de Administración de Plataforma."""
        with self._connect() as conn:
            total_projects = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            active_projects = conn.execute(
                "SELECT COUNT(*) FROM projects WHERE is_active = 1"
            ).fetchone()[0]
            projects_with_sheet = conn.execute(
                "SELECT COUNT(*) FROM projects WHERE is_active = 1 AND sheet_id != ''"
            ).fetchone()[0]
            projects_with_drive = conn.execute(
                "SELECT COUNT(*) FROM projects WHERE is_active = 1 AND drive_folder_id != ''"
            ).fetchone()[0]

            total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            active_users = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_active = 1"
            ).fetchone()[0]
            suspended_users = total_users - active_users
            admins_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_active = 1 AND global_role = 'admin'"
            ).fetchone()[0]
            directors_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_active = 1 AND global_role = 'director'"
            ).fetchone()[0]
            researchers_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_active = 1 AND global_role = 'user'"
            ).fetchone()[0]

            total_searches = conn.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action = 'search_executed'"
            ).fetchone()[0]
            total_exports = conn.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action LIKE 'export_%'"
            ).fetchone()[0]
            total_events = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]

        return {
            "total_projects": total_projects,
            "active_projects": active_projects,
            "archived_projects": total_projects - active_projects,
            "projects_with_sheet": projects_with_sheet,
            "projects_with_drive": projects_with_drive,
            "total_users": total_users,
            "active_users": active_users,
            "suspended_users": suspended_users,
            "admins_count": admins_count,
            "directors_count": directors_count,
            "researchers_count": researchers_count,
            "total_searches": total_searches,
            "total_exports": total_exports,
            "total_events": total_events,
        }
