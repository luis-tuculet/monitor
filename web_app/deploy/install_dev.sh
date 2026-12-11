#!/usr/bin/env bash
set -euo pipefail

# Instalación nativa (sin Docker) en servidor Linux de desarrollo (Ubuntu/Debian)
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"

echo "==> Instalando Monitor de Medios y Organismos Oficiales en: $APP_DIR"

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

mkdir -p data

if [ ! -f .env ]; then
  cp .env.example .env
  SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")
  sed -i "s|reemplazar_por_clave_aleatoria_segura_de_64_caracteres|${SECRET}|g" .env
  echo "==> Se creó .env con una APP_SECRET_KEY segura."
  echo "    Editá $APP_DIR/.env para completar SUPERADMIN_EMAIL, GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET y OAUTH_REDIRECT_URI."
else
  echo "==> Archivo .env existente conservado."
fi

echo "==> Instalación completada."
echo "    Para probar manualmente:"
echo "      cd $APP_DIR && source .venv/bin/activate && streamlit run app.py --server.address=127.0.0.1 --server.port=8502 --server.headless=true"
