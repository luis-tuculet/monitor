# Monitor de Medios y Organismos Oficiales (Versión Web Multiusuario — UNM)

Aplicación web multiusuario y multiproyecto desarrollada para la **Universidad Nacional de Moreno** por la Dirección de Entornos Virtuales - Secretaría de Tecnologías de la Información y Comunicaciones.

## Roles y Arquitectura
- **Administrador:** Dashboard de plataforma (KPIs, gestión de todos los proyectos, whitelist institucional UNM, auditoría y diagnóstico), con ingreso directo a cualquier proyecto con plenos permisos.
- **Director de Proyecto:** Crea proyectos, configura el Google Sheet / Carpeta Drive y motores gratuitos de cada proyecto, e invita **Investigadores** con correo institucional UNM (`@unm.edu.ar`, `@docentes.unm.edu.ar`, `@alumnos.unm.edu.ar`).
- **Investigador:** Accede únicamente a los proyectos asignados, realiza búsquedas y curación (con motores ocultos), exporta al Sheet/Drive del proyecto o personal y accede directamente a compartirlos.

---

## Despliegue Nativo en Servidor Linux de Desarrollo (sin Docker)

Requisitos previos en el servidor (Ubuntu/Debian):
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git nginx certbot python3-certbot-nginx
```

### 1. Clonar el repositorio e instalar entorno virtual
```bash
sudo mkdir -p /opt/monitor
sudo chown $USER:$USER /opt/monitor
git clone https://github.com/luis-tuculet/monitor.git /opt/monitor

cd /opt/monitor/web_app
chmod +x deploy/install_dev.sh
./deploy/install_dev.sh
```

### 2. Configurar variables de entorno (`.env`)
Editá `/opt/monitor/web_app/.env` y completá:
- `SUPERADMIN_EMAIL`: correo institucional UNM del primer Administrador.
- `GOOGLE_OAUTH_CLIENT_ID` y `GOOGLE_OAUTH_CLIENT_SECRET`: credenciales OAuth 2.0 de tipo **Aplicación web** creadas en Google Cloud Console.
- `OAUTH_REDIRECT_URI`: URL pública HTTPS del servidor (ej. `https://monitor-dev.unm.edu.ar/`), que debe coincidir exactamente con la registrada en Google Cloud Console.
- `DEV_AUTH_BYPASS=false` (mantener en `false` en servidores accesibles por red).

### 3. Configurar servicio `systemd`
```bash
sudo chown -R www-data:www-data /opt/monitor/web_app/data
sudo cp /opt/monitor/web_app/deploy/monitor-unm.service /etc/systemd/system/monitor-unm.service
sudo systemctl daemon-reload
sudo systemctl enable --now monitor-unm
sudo systemctl status monitor-unm
```

### 4. Configurar Nginx (con WebSockets) y HTTPS
```bash
sudo cp /opt/monitor/web_app/deploy/nginx-monitor.conf /etc/nginx/sites-available/monitor-unm
# Editar server_name en /etc/nginx/sites-available/monitor-unm con el dominio real
sudo ln -sf /etc/nginx/sites-available/monitor-unm /etc/nginx/sites-enabled/monitor-unm
sudo nginx -t
sudo systemctl reload nginx

# Emitir certificado TLS con Let's Encrypt
sudo certbot --nginx -d monitor-dev.unm.edu.ar
```

### 5. Actualización del servidor tras nuevos commits
```bash
cd /opt/monitor
git pull origin main
cd web_app && source .venv/bin/activate && pip install -r requirements.txt
sudo systemctl restart monitor-unm
```
