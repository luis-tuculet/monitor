# Monitor de Medios y Organismos Argentinos

Aplicación modular en Python + Streamlit **100% gratuita** (sin APIs SERP pagas) para rastrear, curar y centralizar publicaciones por palabras clave en sitios oficiales de Argentina (`.gob.ar`) y medios de comunicación argentinos, con **corte histórico estricto al 10/12/2023** e integración directa con Google Sheets y Google Drive (personal y compartido).

---

## Arquitectura y estructura del proyecto

```text
.
├── app.py                              # Interfaz principal en Streamlit
├── config.py                           # Constantes, corte 2023-12-10, scopes y fuentes base
├── requirements.txt                    # Dependencias Python
├── engines/
│   ├── google_news.py                  # Google News RSS particionado mes a mes / when:2d
│   ├── gdelt.py                        # GDELT DOC 2.0 API filtrado por sourcecountry:AR
│   └── custom_search.py                # Google Custom Search API (capa gratuita .gob.ar)
├── services/
│   ├── deduplicator.py                 # Normalización de URLs, dominios, fechas y deduplicación
│   └── google_workspace.py             # OAuth 2.0, Drive API v3 (Shared Drives) y Google Sheets
├── scripts/
│   └── global_sync.py                  # Script CLI diario para actualizar el Sheet General
└── .github/
    └── workflows/
        └── daily_sync.yml              # Automatización diaria (08:00 ART / 11:00 UTC)
```

---

## Instalación local

Requisitos: **Python 3.10 o superior**.

```bash
# 1. Crear y activar entorno virtual
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

# Linux / macOS
source .venv/bin/activate

# 2. Instalar dependencias
pip install -r requirements.txt

# 3. Ejecutar la aplicación Streamlit
streamlit run app.py
```

---

## Cómo obtener `credentials.json` en Google Cloud Console (paso a paso)

Para que cada investigador pueda iniciar sesión con su cuenta de Google institucional mediante OAuth 2.0:

1. Ingresá a [Google Cloud Console](https://console.cloud.google.com/) y creá un proyecto nuevo (por ejemplo, `monitor-medios-ar`).
2. En el menú lateral, andá a **APIs y servicios → Biblioteca** y habilitá las dos APIs obligatorias:
   - **Google Sheets API**
   - **Google Drive API**
3. Andá a **APIs y servicios → Pantalla de consentimiento de OAuth**:
   - Elegí tipo **Interno** (si todos los investigadores pertenecen al mismo dominio de Google Workspace institucional) o **Externo** (si usan cuentas distintas; en modo prueba agregá los correos del equipo en *Usuarios de prueba*).
   - Completá el nombre de la app y el correo de asistencia.
   - En **Permisos (Scopes)** agregá:
     - `https://www.googleapis.com/auth/spreadsheets`
     - `https://www.googleapis.com/auth/drive`
4. Andá a **APIs y servicios → Credenciales → Crear credenciales → ID de cliente de OAuth**:
   - Tipo de aplicación: **App de escritorio** (*Desktop app*).
   - Asignale un nombre (ej. `Monitor Streamlit Local`) y hacé clic en **Crear**.
5. Descargá el archivo JSON generado, renombralo a **`credentials.json`** y guardalo en la raíz del proyecto (junto a `app.py`).
   > **Seguridad:** Nunca subas `credentials.json` ni `token.json` a Git (ya están incluidos en `.gitignore`).
6. Al hacer clic en **Iniciar sesión con Google** en la barra lateral de Streamlit, se abrirá tu navegador para autorizar el acceso y se guardará tu sesión local en `token.json`.

---

## Configuración del Google Sheet General

1. Creá un Google Sheet vacío en el **Drive compartido** del grupo de investigación.
2. Copiá el enlace del Sheet y pegalo en la barra lateral de la app → **Conectar y Validar**.
3. Si el archivo aún no tiene las pestañas obligatorias (`Resultados`, `Config_Fuentes` y `Config_Keywords`), hacé clic en **Inicializar estructura automáticamente**:
   - **`Resultados`**: `Fecha de Publicación` | `Título` | `Organismo/Medio` | `Link`
   - **`Config_Fuentes`**: `Organismo/Medio` | `Dominio` | `Tipo` (se precarga con fuentes base de Argentina)
   - **`Config_Keywords`**: `Keyword` (agregá una palabra clave o frase entre comillas por fila para el monitoreo automático diario)

---

## Google Custom Search API (opcional, capa gratuita `.gob.ar`)

El motor `engines/custom_search.py` aprovecha la capa gratuita de **100 consultas/día** para reforzar resultados en dominios `.gob.ar`:

1. Habilitá **Custom Search API** en Google Cloud Console y creá una **Clave de API** (`GOOGLE_CSE_API_KEY`).
2. Creá un buscador en [Programmable Search Engine](https://programmablesearchengine.google.com/) configurado para buscar en `*.gob.ar` (o en toda la web) y copiá su **Search Engine ID** (`GOOGLE_CSE_CX`).
3. Cargá ambos valores en la barra lateral de Streamlit (sección *Google Custom Search*) o como variables de entorno:
   ```bash
   export GOOGLE_CSE_API_KEY="tu_api_key"
   export GOOGLE_CSE_CX="tu_search_engine_id"
   ```

---

## Automatización diaria con GitHub Actions (`08:00 ART`)

El workflow `.github/workflows/daily_sync.yml` ejecuta `scripts/global_sync.py` todos los días a las **08:00 ART (`11:00 UTC`)** consultando los últimos 2 días (`when:2d`).

### Secretos a configurar en GitHub (`Settings → Secrets and variables → Actions`)

| Secreto | Obligatorio | Descripción |
| :--- | :---: | :--- |
| `GOOGLE_SHEET_URL` | Sí | URL completa o ID del Google Sheet General compartido. |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Sí* | Contenido completo del JSON de una Cuenta de Servicio con acceso de **Editor** al Sheet compartido. |
| `GOOGLE_OAUTH_TOKEN_JSON` | Alternativa* | Alternativa si preferís usar el contenido de tu `token.json` OAuth en lugar de Service Account. |
| `GOOGLE_CSE_API_KEY` | No | API Key opcional para Google Custom Search (`.gob.ar`). |
| `GOOGLE_CSE_CX` | No | Search Engine ID opcional para Google Custom Search. |

*\*Configurá al menos uno de los dos mecanismos de autenticación (`GOOGLE_SERVICE_ACCOUNT_JSON` es el recomendado para CI/CD).*

### Ejecución manual local del sincronizador

```bash
python scripts/global_sync.py --sheet "https://docs.google.com/spreadsheets/d/TU_ID/edit" --days 2
```
