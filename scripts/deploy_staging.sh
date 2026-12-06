#!/usr/bin/env bash
# ==============================================================================
# AI INVOICE ASSISTANT — STAGING DEPLOYMENT AUTOMATION SCRIPT
# Executes a clean, repeatable deployment into an isolated Linux staging environment.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"
cd "$APP_DIR"
VENV_DIR="${APP_DIR}/venv"
STAGING_ENV_FILE="${APP_DIR}/.env"

echo "=========================================================="
echo "AI INVOICE ASSISTANT — STAGING DEPLOYMENT STARTING"
echo "Timestamp: $(date -u +"%Y-%m-%d %H:%M:%SZ")"
echo "Target Directory: $APP_DIR"
echo "=========================================================="

# 1. Preflight Validations
if [ ! -f "$STAGING_ENV_FILE" ]; then
    echo "ERROR: Missing staging .env file in $APP_DIR"
    echo "Please copy .env.staging.example to .env and populate credentials."
    exit 1
fi

# Load staging environment variables
set -a
# shellcheck disable=SC1091
source "$STAGING_ENV_FILE"
set +a

# Safety verification: ensure staging is NEVER pointed at production database (case-insensitive)
LOWER_DB_NAME="$(echo "${DB_NAME:-}" | tr '[:upper:]' '[:lower:]')"
if [ -z "${DB_NAME:-}" ] || [[ "$LOWER_DB_NAME" == *"prod"* ]] || [[ "$LOWER_DB_NAME" == "ai_invoice_db" ]]; then
    echo "FATAL: Staging DB_NAME is missing, contains 'prod', or matches default production 'ai_invoice_db' (${DB_NAME:-<unset>}). Aborting!"
    exit 1
fi

# Placeholder credentials detection
if [[ "${DJANGO_SECRET_KEY:-}" == *"change-me"* ]] || [[ "${DJANGO_SECRET_KEY:-}" == *"django-insecure-"* ]] || [ -z "${DJANGO_SECRET_KEY:-}" ]; then
    echo "FATAL: DJANGO_SECRET_KEY is using an insecure, empty, or placeholder key. Please generate a strong staging secret."
    exit 1
fi

if [[ "${DB_PASSWORD:-}" == *"change_this"* ]] || [ -z "${DB_PASSWORD:-}" ]; then
    echo "FATAL: DB_PASSWORD is using the default placeholder password or is empty. Please set a secure password in .env."
    exit 1
fi

if [[ "${REDIS_PASSWORD:-}" == *"change_this"* ]] || [[ "${REDIS_PASSWORD:-}" == *"your_staging_redis_password"* ]] || [ -z "${REDIS_PASSWORD:-}" ]; then
    echo "FATAL: REDIS_PASSWORD is using placeholder or is empty. Please set a secure Redis password in .env."
    exit 1
fi

if [[ "${CELERY_BROKER_URL:-}" == *"change_this"* ]] || [[ "${CELERY_RESULT_BACKEND:-}" == *"change_this"* ]]; then
    echo "FATAL: CELERY_BROKER_URL or CELERY_RESULT_BACKEND contains placeholder credentials. Aborting!"
    exit 1
fi

if [[ "${GEMINI_API_KEY:-}" == *"your_staging_gemini"* ]] || [ -z "${GEMINI_API_KEY:-}" ]; then
    echo "WARNING: GEMINI_API_KEY is not configured with a valid key. AI extraction will fail or fall back."
fi

if [ "${DJANGO_DEBUG:-True}" != "False" ]; then
    echo "FATAL: DJANGO_DEBUG must be explicitly set to False in staging."
    exit 1
fi

# 2. Virtual Environment Setup
if [ ! -d "$VENV_DIR" ]; then
    echo "Creating virtual environment at $VENV_DIR..."
    python3 -m venv "$VENV_DIR"
fi

echo "Activating virtual environment and installing dependencies..."
# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"
pip install --upgrade pip setuptools wheel
pip install -r "${APP_DIR}/requirements.txt"

# 3. Database Pre-Migration Backup (if existing database is populated)
echo "Taking pre-deployment database backup..."
"${APP_DIR}/scripts/backup_db.sh" || echo "Pre-migration backup skipped (fresh database)."

# 4. Django Checks and Migrations
echo "Executing Django system checks..."
python "${APP_DIR}/manage.py" check

echo "Applying database migrations..."
python "${APP_DIR}/manage.py" migrate --noinput

echo "Collecting static assets..."
python "${APP_DIR}/manage.py" collectstatic --noinput

# 5. Permission & Least-Privilege Ownership Configuration
# Do NOT assign entire application directory to www-data.
# Keep code, scripts, .env, and venv owned by deploy user and protected from modification by www-data.
echo "Configuring least-privilege permissions for service user (www-data)..."
if [ "$(id -u)" -eq 0 ]; then
    DEPLOY_USER="${DEPLOY_USER:-${SUDO_USER:-}}"
    if [ -z "$DEPLOY_USER" ] || [ "$DEPLOY_USER" = "root" ]; then
        if id "aia_deploy" &>/dev/null; then
            DEPLOY_USER="aia_deploy"
        elif id "ubuntu" &>/dev/null; then
            DEPLOY_USER="ubuntu"
        else
            echo "FATAL: Running as root without a designated non-root DEPLOY_USER."
            echo "Please set DEPLOY_USER (e.g., DEPLOY_USER=ubuntu $0) to ensure least-privilege file ownership."
            exit 1
        fi
    fi
    if ! id "$DEPLOY_USER" &>/dev/null; then
        echo "FATAL: Specified DEPLOY_USER '$DEPLOY_USER' does not exist."
        exit 1
    fi
    
    # 1. Base code ownership: deploy user owns code, group is www-data
    chown -R "${DEPLOY_USER}:www-data" "$APP_DIR"
    find "$APP_DIR" -type d -exec chmod 750 {} +
    find "$APP_DIR" -type f -exec chmod 640 {} +
    
    # 2. Virtualenv: readable and executable by www-data, owned by deploy user
    if [ -d "$VENV_DIR" ]; then
        find "$VENV_DIR" -type d -exec chmod 755 {} +
        find "$VENV_DIR"/bin -type f -exec chmod 755 {} + 2>/dev/null || true
    fi
    
    # 3. Scripts: executable by deploy user
    find "${APP_DIR}/scripts" -type f -name "*.sh" -exec chmod 750 {} + 2>/dev/null || true
    
    # 4. Environment file: read-only for www-data, writeable only by deploy user
    chmod 640 "${APP_DIR}/.env"
    
    # 5. Dedicated write directories: ONLY media/ and logs/ need write access by www-data
    mkdir -p "${APP_DIR}/logs" "${APP_DIR}/media" "${APP_DIR}/staticfiles"
    chown -R www-data:www-data "${APP_DIR}/logs" "${APP_DIR}/media"
    chmod -R 770 "${APP_DIR}/logs" "${APP_DIR}/media"
    
    # 6. Static files: read-only for web server
    chown -R "${DEPLOY_USER}:www-data" "${APP_DIR}/staticfiles"
    chmod -R 755 "${APP_DIR}/staticfiles"
fi

# 6. Systemd Units Installation & Reload
echo "Installing and reloading systemd service units..."
if [ "$(id -u)" -eq 0 ]; then
    for unit in ai-invoice-web.service ai-invoice-celery.service ai-invoice-beat.service; do
        sed "s|/var/www/ai_invoice_assistant|${APP_DIR}|g" \
            "${APP_DIR}/deployment/systemd/${unit}" > "/etc/systemd/system/${unit}"
    done
    systemctl daemon-reload

    echo "Restarting application services..."
    systemctl restart ai-invoice-web
    systemctl restart ai-invoice-celery
    systemctl restart ai-invoice-beat

    echo "Verifying service status..."
    systemctl is-active --quiet ai-invoice-web && echo "[OK] ai-invoice-web is running."
    systemctl is-active --quiet ai-invoice-celery && echo "[OK] ai-invoice-celery is running."
    systemctl is-active --quiet ai-invoice-beat && echo "[OK] ai-invoice-beat is running."

    # 7. Nginx Staging Configuration Installation & Reload
    echo "Configuring Nginx reverse proxy..."
    if [ -d "/etc/nginx/sites-available" ]; then
        sed "s|/var/www/ai_invoice_staging|${APP_DIR}|g; s|/var/www/ai_invoice_assistant|${APP_DIR}|g" \
            "${APP_DIR}/deployment/nginx/ai_invoice_staging.conf" > "/etc/nginx/sites-available/ai_invoice_staging.conf"
        ln -sf /etc/nginx/sites-available/ai_invoice_staging.conf /etc/nginx/sites-enabled/
        rm -f /etc/nginx/sites-enabled/default
        nginx -t
        systemctl reload nginx
        echo "[OK] Nginx staging site configured and reloaded."
    fi
else
    echo "Note: Non-root execution. Please reload systemd services and Nginx manually with sudo:"
    echo "  sudo cp ${APP_DIR}/deployment/systemd/*.service /etc/systemd/system/"
    echo "  sudo systemctl daemon-reload && sudo systemctl restart ai-invoice-web ai-invoice-celery ai-invoice-beat"
    echo "  sudo sed 's|/var/www/ai_invoice_staging|${APP_DIR}|g' ${APP_DIR}/deployment/nginx/ai_invoice_staging.conf > /etc/nginx/sites-available/ai_invoice_staging.conf"
    echo "  sudo ln -sf /etc/nginx/sites-available/ai_invoice_staging.conf /etc/nginx/sites-enabled/"
    echo "  sudo rm -f /etc/nginx/sites-enabled/default && sudo nginx -t && sudo systemctl reload nginx"
fi

echo "=========================================================="
echo "STAGING DEPLOYMENT COMPLETED SUCCESSFULLY"
echo "=========================================================="
