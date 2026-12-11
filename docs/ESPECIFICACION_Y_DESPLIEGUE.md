# Especificación Técnica y Plan de Despliegue
## Monitor de Medios y Organismos Oficiales (Versión Web Multiusuario / Multiproyecto — UNM)

---

## 1. Objetivos y Alcance (Goals & Non-Goals)

### Objetivos (Goals)
1. **Separación en dos aplicaciones independientes (Fork):**
   - **App Local (raíz del repositorio):** Versión monousuario ejecutable en `localhost` con OAuth de escritorio (`credentials.json` + `token.json`). Permanece intacta.
   - **App Web Multiusuario (`web_app/`):** Segunda aplicación lista para desplegarse en un servidor web de desarrollo/producción mediante Docker + Reverse Proxy HTTPS.
2. **Autenticación Institucional Google OAuth 2.0 Web + Whitelist:**
   - Validación estricta de dominio de correo Google verificado:
     - `@unm.edu.ar`
     - `@docentes.unm.edu.ar`
     - `@alumnos.unm.edu.ar`
   - **Pre-autorización obligatoria:** El usuario debe haber sido dado de alta y estar activo en la base de datos por un Administrador antes de poder ingresar (excepto el `SUPERADMIN_EMAIL` inicial definido por variable de entorno).
   - **Aislamiento de credenciales Google:** Las credenciales OAuth (`access_token` / `refresh_token`) se mantienen estrictamente en la sesión individual de cada usuario en memoria (`st.session_state`), nunca en un archivo compartido en disco.
3. **Modelo Multiusuario / Multiproyecto con RBAC (3 Roles):**
   - **Administrador (`admin`):** Acceso total. Gestiona la whitelist global de usuarios UNM, asigna roles globales (`admin`, `director`, `user`), visualiza y administra todos los proyectos y consulta el registro de auditoría.
   - **Dirección de Proyecto (`director`):** Puede crear proyectos, configurar los enlaces fijos del Google Sheet y la Carpeta de Drive de sus proyectos, invitar/quitar usuarios habilitados en sus proyectos y habilitar/deshabilitar motores de búsqueda y claves CSE para sus proyectos.
   - **Usuario (`user`):** Solo visualiza los proyectos a los que pertenece. Realiza búsquedas, curación y exportación directa contra el Sheet/Drive preconfigurado del proyecto activo. No puede modificar destinos de exportación ni ver/alterar los motores gratuitos.
4. **Identidad y UX:**
   - Nombre oficial de la aplicación: **`Monitor de Medios y Organismos Oficiales`**.
   - **Motores gratuitos ocultos** para usuarios estándar; visibles y configurables únicamente para el **Administrador** y la **Dirección de Proyecto** en el panel de configuración del proyecto.
   - Corte histórico estricto al **10/12/2023** y normalización a 4 columnas (`Fecha de Publicación`, `Título`, `Organismo/Medio`, `Link`) con deduplicación exacta.

### No-Objetivos (Non-Goals)
- No se implementa autenticación por contraseña local (todo ingreso productivo es vía Google OAuth 2.0 institucional; solo se provee un modo `DEV_AUTH_BYPASS=true` opt-in para pruebas en red interna sin HTTPS).
- No se utiliza ninguna API SERP paga.

---

## 2. Arquitectura del Sistema

```mermaid
flowchart LR
    U["Navegador Usuario UNM"] -->|HTTPS| P["Nginx / Reverse Proxy TLS"]
    P -->|HTTP + WebSocket| S["Contenedor Web App (Streamlit :8501)"]
    S -->|OAuth 2.0 Web Flow| GAuth["Google Identity / OAuth"]
    S -->|SQLite WAL| DB[("data/monitor.db")]
    S -->|Drive v3 + Sheets API| GWS["Google Workspace (Sheet & Drive por Proyecto)"]
    S -->|HTTP Scraping / APIs Gratuitas| E["Motores: Argentina.gob.ar, Bing RSS, GDELT, Google News, CSE"]
```

### Estructura de Directorios (`web_app/`)
```text
web_app/
├── app.py                        # Interfaz web multiusuario/multiproyecto (RBAC)
├── config.py                     # Dominios UNM, roles, constantes y rutas
├── requirements.txt              # Dependencias de producción
├── Dockerfile                    # Imagen Python 3.11-slim no-root
├── docker-compose.yml            # Orquestación app + volumen persistente + Nginx opcional
├── nginx.conf                    # Reverse proxy con soporte WebSocket para Streamlit
├── .env.example                  # Plantilla de variables de entorno
├── README.md                     # Guía operativa del servidor web
├── engines/                      # Fork de motores gratuitos
│   ├── argentina_gob.py
│   ├── bing_news.py
│   ├── gdelt.py
│   ├── google_news.py
│   └── custom_search.py
└── services/
    ├── database.py               # SQLite (WAL) + modelo de usuarios, proyectos, membresías y auditoría
    ├── auth.py                   # Google OAuth 2.0 Web (CSRF state, dominio UNM, whitelist)
    ├── google_workspace.py       # Cliente Drive v3 / Sheets aislado por sesión de usuario
    └── deduplicator.py           # Normalización estricta 4 columnas y control de duplicados
```

---

## 3. Modelo de Datos (`services/database.py`)

Base de datos **SQLite en modo WAL** (`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`) alojada en un volumen Docker persistente (`/app/data/monitor.db`).

| Tabla | Columnas Clave | Restricciones / Propósito |
| :--- | :--- | :--- |
| `users` | `id`, `email` (UNIQUE, lowercase), `full_name`, `global_role` (`admin` \| `director` \| `user`), `is_active` (0/1), `created_at`, `created_by` | Whitelist obligatoria. Solo correos `@unm.edu.ar`, `@docentes.unm.edu.ar` o `@alumnos.unm.edu.ar`. |
| `projects` | `id`, `name` (UNIQUE), `description`, `sheet_url`, `sheet_id`, `drive_folder_url`, `drive_folder_id`, `enabled_engines_json`, `cse_api_key`, `cse_cx`, `is_active`, `created_by`, `created_at`, `updated_at` | Cada proyecto encapsula su Sheet General, Carpeta de Drive compartida y configuración de motores. |
| `project_members` | `project_id`, `user_id`, `project_role` (`director` \| `user`), `added_by`, `added_at` | Clave primaria compuesta `(project_id, user_id)`. Garantiza aislamiento estricto por proyecto. |
| `audit_logs` | `id`, `user_email`, `project_id`, `action`, `details`, `created_at` | Trazabilidad de inicios de sesión, altas/bajas, búsquedas y volcados a Google Sheets. |

---

## 4. Matriz de Permisos (RBAC)

| Capacidad | `admin` (Administrador) | `director` (Dirección de Proyecto) | `user` (Usuario) |
| :--- | :---: | :---: | :---: |
| Iniciar sesión (con dominio UNM + whitelist activa) | Sí | Sí | Sí |
| Panel de Administración Global (alta/baja whitelist, roles) | Sí | No | No |
| Ver todos los proyectos del sistema | Sí | Solo sus proyectos | Solo sus proyectos |
| Crear nuevos proyectos | Sí | Sí | No |
| Configurar URL de Sheet y Carpeta Drive del proyecto | Sí | Solo en sus proyectos | No (solo lectura implícita) |
| Invitar / remover usuarios en un proyecto | Sí | Solo en sus proyectos | No |
| Ver y configurar motores gratuitos / Google CSE | Sí | Solo en sus proyectos | **No (ocultos)** |
| Ejecutar búsquedas y curar resultados en proyecto activo | Sí | Sí | Sí |
| Cargar fuentes (Sheet del proyecto o sesión) | Sí | Sí | Sí |
| Exportar a Sheet del proyecto / Drive del proyecto / Drive personal | Sí | Sí | Sí (destino fijo del proyecto) |

---

## 5. Flujo de Autenticación Google OAuth 2.0 Web (`services/auth.py`)

1. Usuario accede a `https://monitor.unm.edu.ar` (o servidor de desarrollo).
2. Si no está autenticado, visualiza únicamente la pantalla de acceso institucional con el botón **"Ingresar con cuenta Google UNM"**.
3. Al generar la URL de autorización Google OAuth 2.0 (`Flow.from_client_config`), se crea un token CSRF `state` firmado con HMAC-SHA256 (`APP_SECRET_KEY`) con expiración de 10 minutos (resiste recargas entre redirección y callback sin depender de memoria volátil).
4. Google redirige a `OAUTH_REDIRECT_URI?code=...&state=...`.
5. El servidor valida la firma y expiración del `state`, intercambia `code` por tokens OAuth y obtiene el `email` verificado desde `openid` + `userinfo.email`.
6. **Validación en 2 capas:**
   - **Capa 1 (Dominio):** `email.split("@")[1]` debe pertenecer a `{"unm.edu.ar", "docentes.unm.edu.ar", "alumnos.unm.edu.ar"}` y `verified_email == True`.
   - **Capa 2 (Whitelist):** El correo debe existir en `users` con `is_active = 1`. Si falla, se revoca/descarta la sesión y se registra el intento en `audit_logs`.
7. Si pasa ambas capas, se almacena el perfil del usuario y sus `Credentials` de Google **exclusivamente en `st.session_state`** (aislados por sesión de navegador) y se limpia la query string (`st.query_params.clear()`).

---

## 6. Plan de Despliegue en Servidor de Desarrollo (Linux + Docker)

### Paso 1: Configurar OAuth Web en Google Cloud Console
1. En **Google Cloud Console → APIs y servicios → Credenciales → Crear credenciales → ID de cliente de OAuth**:
   - Tipo de aplicación: **Aplicación web** (*Web application*).
   - **URI de redireccionamiento autorizados:** agregar la URL exacta del servidor de desarrollo, por ejemplo:
     - `https://dev-monitor.unm.edu.ar/` (con HTTPS)
     - o `http://localhost:8502/` para pruebas locales del servidor web.
2. Habilitar **Google Sheets API**, **Google Drive API** y **Google People / OAuth2 Userinfo**.
3. En **Pantalla de consentimiento de OAuth**, seleccionar tipo **Interno** (recomendado para Workspace UNM) y scopes:
   - `openid`
   - `https://www.googleapis.com/auth/userinfo.email`
   - `https://www.googleapis.com/auth/userinfo.profile`
   - `https://www.googleapis.com/auth/spreadsheets`
   - `https://www.googleapis.com/auth/drive`
4. Copiar `Client ID` y `Client Secret`.

### Paso 2: Preparar Variables de Entorno en el Servidor
Copiar `web_app/.env.example` a `web_app/.env` y completar:
```env
APP_SECRET_KEY=<clave_aleatoria_64_caracteres>
SUPERADMIN_EMAIL=tu_usuario@unm.edu.ar
GOOGLE_OAUTH_CLIENT_ID=<client_id_web>
GOOGLE_OAUTH_CLIENT_SECRET=<client_secret_web>
OAUTH_REDIRECT_URI=https://dev-monitor.unm.edu.ar/
ALLOWED_DOMAINS=unm.edu.ar,docentes.unm.edu.ar,alumnos.unm.edu.ar
DATABASE_PATH=/app/data/monitor.db
DEV_AUTH_BYPASS=false
```

### Paso 3: Levantar con Docker Compose
```bash
cd web_app
docker compose up -d --build
```
- La app escucha internamente en `:8501` (expuesta en `:8502` o detrás de Nginx en `:80/:443`).
- La base de datos SQLite persiste en el volumen `./data/monitor.db`.
- Al primer arranque, `SUPERADMIN_EMAIL` se registra automáticamente como `admin` activo en la whitelist.

### Paso 4: Configuración Inicial Post-Despliegue
1. El Administrador ingresa con su cuenta `@unm.edu.ar`.
2. Desde **Administración Global**, da de alta en la whitelist a los **Directores de Proyecto** y **Usuarios** con sus correos UNM.
3. Cada Director crea su proyecto, pega el link del **Google Sheet** y la **Carpeta de Drive Compartida**, invita a los miembros de su equipo y verifica qué motores deja activos.
4. Los Usuarios ingresan con Google UNM, ven solo sus proyectos asignados y comienzan a trabajar sin riesgo de mezclar datos entre proyectos.

### Paso 5: Respaldo y Mantenimiento
- **Backup diario de SQLite:** `sqlite3 data/monitor.db ".backup 'backups/monitor_$(date +%F).db'"` vía cron en el host Linux.
- **Actualizaciones:** `git pull && docker compose up -d --build`.
