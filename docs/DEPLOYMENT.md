# AI Invoice Assistant — Production Deployment Guide

This document provides a comprehensive, production-grade guide for deploying the **AI Invoice Assistant** on a Linux server (Ubuntu 22.04 / 24.04 LTS VPS or Dedicated Server).

---

## Architecture Overview

```
                      Internet / Clients
                             │
                             ▼
                    ┌─────────────────┐
                    │  Nginx (SSL/443)│
                    └────────┬────────┘
                             │
            ┌────────────────┴────────────────┐
            ▼                                 ▼
   /static/ & Protected Media          API & Web Pages
  (staticfiles/ & /media/)                    │
                                              ▼
                                    ┌──────────────────┐
                                    │  Gunicorn (WSGI) │
                                    │  (systemd daemon)│
                                    └────────┬─────────┘
                                             │
                       ┌─────────────────────┼─────────────────────┐
                       ▼                     ▼                     ▼
              ┌─────────────────┐   ┌─────────────────┐   ┌─────────────────┐
              │  MySQL Database │   │  Redis Server   │   │  Gemini AI API  │
              │ (or PostgreSQL) │   │ (Broker / Cache)│   │  (External)     │
              └─────────────────┘   └────────┬────────┘   └─────────────────┘
                                             │
                             ┌───────────────┴───────────────┐
                             ▼                               ▼
                   ┌───────────────────┐           ┌───────────────────┐
                   │   Celery Worker   │           │    Celery Beat    │
                   │(OCR, AI, Pipeline)│           │ (Scheduled Tasks) │
                   └───────────────────┘           └───────────────────┘
```

---

## 1. Server Requirements

- **Operating System:** Ubuntu 22.04 LTS or 24.04 LTS (x86_64)
- **CPU:** Minimum 2 vCPUs (4 vCPUs recommended for PaddleOCR & image processing)
- **RAM:** Minimum 4 GB RAM (8 GB recommended for concurrent AI/OCR workers)
- **Disk:** 40+ GB SSD/NVMe (sufficient for media documents, database, and logs)
- **Network:** Static public IPv4, open inbound ports: 80 (HTTP), 443 (HTTPS), 22 (SSH)

---

# 2. System Packages & Python Setup

```bash
# 1. Update OS packages
sudo apt-get update && sudo apt-get upgrade -y

# 2. Install Python 3.11/3.12, virtualenv, build tools, and OCR dependencies
sudo apt-get install -y python3 python3-pip python3-venv python3-dev \
    build-essential libssl-dev libffi-dev \
    libgl1-mesa-glx libglib2.0-0 libgomp1 \
    pkg-config default-libmysqlclient-dev libpq-dev \
    git curl ufw certbot python3-certbot-nginx

# 3. Create dedicated deployment user (if not using default cloud-init user)
sudo id -u aia_deploy &>/dev/null || sudo useradd -m -s /bin/bash aia_deploy
sudo usermod -a -G www-data aia_deploy

# 4. Create deployment directory with least-privilege permissions
sudo mkdir -p /var/www/ai_invoice_assistant
sudo chown -R aia_deploy:aia_deploy /var/www/ai_invoice_assistant
sudo chmod 755 /var/www/ai_invoice_assistant

# 5. Clone repository
sudo -u aia_deploy git clone https://github.com/your-org/ai-invoice-assistant.git /var/www/ai_invoice_assistant
cd /var/www/ai_invoice_assistant

# 6. Create Python Virtual Environment (owned by deploy user, NOT www-data)
sudo -u aia_deploy python3 -m venv venv
sudo -u aia_deploy /var/www/ai_invoice_assistant/venv/bin/pip install --upgrade pip setuptools wheel
sudo -u aia_deploy /var/www/ai_invoice_assistant/venv/bin/pip install -r requirements.txt
```

---

## 3. Database Setup (MySQL or PostgreSQL)

```bash
# 1. Install MySQL Server (or PostgreSQL)
sudo apt-get install -y mysql-server

# 2. Secure MySQL Installation
sudo mysql_secure_installation

# 3. Create Database & Dedicated User
sudo mysql -u root -p << 'EOF'
CREATE DATABASE ai_invoice_production CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'ai_invoice_user'@'127.0.0.1' IDENTIFIED BY 'StrongRandomPassword123!';
GRANT ALL PRIVILEGES ON ai_invoice_production.* TO 'ai_invoice_user'@'127.0.0.1';
FLUSH PRIVILEGES;
EXIT;
EOF
```

*(Note: PostgreSQL 15+ is also natively supported by setting `DB_ENGINE=django.db.backends.postgresql` and `DB_PORT=5432`.)*

---

## 4. Redis Server Setup

```bash
# 1. Install Redis Server
sudo apt-get install -y redis-server

# 2. Configure Redis for Production/Staging idempotently
# Verify supervision
if grep -q "^supervised" /etc/redis/redis.conf; then
    sudo sed -i 's/^supervised .*/supervised systemd/' /etc/redis/redis.conf
else
    echo "supervised systemd" | sudo tee -a /etc/redis/redis.conf
fi

# Set password if required (e.g. for staging or production)
# Add drop-in config or append requirepass safely without duplicating
sudo grep -q "^requirepass " /etc/redis/redis.conf || echo "requirepass YourStrongRedisAuthTokenHere" | sudo tee -a /etc/redis/redis.conf

sudo systemctl restart redis-server || sudo systemctl restart redis
sudo systemctl enable redis-server || sudo systemctl enable redis

# 3. Verify Redis connectivity and authentication
redis-cli -a "YourStrongRedisAuthTokenHere" ping
# Output should be: PONG
```

---

## 5. Environment Variables Configuration

Copy `.env.example` (or `.env.staging.example` for staging) to `.env` in the project root:

```bash
cd /var/www/ai_invoice_assistant
cp .env.example .env

# Set least-privilege permissions: readable by deploy user and www-data, inaccessible to world
sudo chown aia_deploy:www-data .env
sudo chmod 640 .env
```

Configure the following parameters in `/var/www/ai_invoice_assistant/.env`:

```ini
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=generate-a-strong-secret-key-here
DJANGO_ALLOWED_HOSTS=invoices.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://invoices.example.com
FRONTEND_URL=https://invoices.example.com

DB_ENGINE=django.db.backends.mysql
DB_NAME=ai_invoice_production
DB_USER=ai_invoice_user
DB_PASSWORD=StrongRandomPassword123!
DB_HOST=127.0.0.1
DB_PORT=3306

# Note: Redis passwords containing special characters (@, :, /, %, #) are automatically URL-quoted
CELERY_BROKER_URL=redis://:YourStrongRedisAuthTokenHere@127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://:YourStrongRedisAuthTokenHere@127.0.0.1:6379/1
CELERY_TASK_ALWAYS_EAGER=False

GEMINI_API_KEY=your_gemini_api_key_here

EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.sendgrid.net
EMAIL_PORT=587
EMAIL_HOST_USER=apikey
EMAIL_HOST_PASSWORD=your_smtp_key_here
DEFAULT_FROM_EMAIL=AI Invoice Assistant <noreply@invoices.example.com>

SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000

USE_X_ACCEL_REDIRECT=True
PROTECTED_MEDIA_URL=/protected_media/
```

Generate a secure `DJANGO_SECRET_KEY`:
```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(50))'
```

---

## 6. Database Migrations

Apply migrations to initialize the schema:

```bash
cd /var/www/ai_invoice_assistant
source venv/bin/activate

# Check migrations status
python manage.py makemigrations --check --dry-run

# Run migrations
python manage.py migrate

# Create initial Admin Superuser
python manage.py createsuperuser
```

---

## 7. Static Files & Media Storage Setup

Create application runtime directories with least-privilege permissions:

```bash
mkdir -p /var/www/ai_invoice_assistant/staticfiles
mkdir -p /var/www/ai_invoice_assistant/media
mkdir -p /var/www/ai_invoice_assistant/logs

python manage.py collectstatic --noinput

# staticfiles: Owned by deploy user, readable by Nginx (www-data)
sudo chown -R aia_deploy:www-data /var/www/ai_invoice_assistant/staticfiles
sudo chmod -R 755 /var/www/ai_invoice_assistant/staticfiles

# media & logs: Owned by deploy user, group-writable by www-data
sudo chown -R aia_deploy:www-data /var/www/ai_invoice_assistant/media
sudo chown -R aia_deploy:www-data /var/www/ai_invoice_assistant/logs
sudo chmod -R 775 /var/www/ai_invoice_assistant/media
sudo chmod -R 775 /var/www/ai_invoice_assistant/logs
```

---

## 8. Gunicorn Setup

1. Create socket directory and log directories (systemd automatically manages these via `RuntimeDirectory=gunicorn` and `LogsDirectory=gunicorn`, but manual creation is also supported):
```bash
sudo mkdir -p /run/gunicorn /var/log/gunicorn
sudo chown -R aia_deploy:www-data /run/gunicorn /var/log/gunicorn
sudo chmod 755 /run/gunicorn /var/log/gunicorn
```

2. Copy systemd unit file:
```bash
sudo cp /var/www/ai_invoice_assistant/deployment/systemd/ai-invoice-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start ai-invoice-web.service
sudo systemctl enable ai-invoice-web.service
sudo systemctl status ai-invoice-web.service
```

---

## 9. Nginx Reverse Proxy Setup

1. Copy Nginx site configuration:
```bash
sudo cp /var/www/ai_invoice_assistant/deployment/nginx/ai_invoice_assistant.conf /etc/nginx/sites-available/invoices.example.com.conf
sudo ln -sf /etc/nginx/sites-available/invoices.example.com.conf /etc/nginx/sites-enabled/
```

2. Test configuration and restart:
```bash
sudo nginx -t
sudo systemctl reload nginx
```

---

## 10. Celery Worker Setup

1. Create Celery run and log directories (managed by systemd via `RuntimeDirectory=celery` and `LogsDirectory=celery`):
```bash
sudo mkdir -p /var/run/celery /var/log/celery
sudo chown -R aia_deploy:www-data /var/run/celery /var/log/celery
sudo chmod 755 /var/run/celery /var/log/celery
```

2. Enable and start worker daemon:
```bash
sudo cp /var/www/ai_invoice_assistant/deployment/systemd/ai-invoice-celery.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start ai-invoice-celery.service
sudo systemctl enable ai-invoice-celery.service
sudo systemctl status ai-invoice-celery.service
```

---

## 11. Celery Beat Setup

Enable periodic task scheduling:
```bash
sudo cp /var/www/ai_invoice_assistant/deployment/systemd/ai-invoice-beat.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start ai-invoice-beat.service
sudo systemctl enable ai-invoice-beat.service
sudo systemctl status ai-invoice-beat.service
```

---

## 12. HTTPS / SSL Setup (Let's Encrypt)

Obtain and configure free automated SSL certificates:

```bash
sudo certbot --nginx -d invoices.example.com --non-interactive --agree-tos -m admin@example.com
```

Test automated renewal:
```bash
sudo certbot renew --dry-run
```

---

## 13. Firewall Configuration (UFW)

Protect the server by restricting open ports:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow ssh
sudo ufw allow http
sudo ufw allow https
sudo ufw enable
sudo ufw status verbose
```

---

## 14. Database & Media Backup Setup

1. Make scripts executable:
```bash
chmod +x /var/www/ai_invoice_assistant/scripts/*.sh
```

2. Verify disposable test restore safety:
```bash
# Verify backup generation
/var/www/ai_invoice_assistant/scripts/backup_db.sh

# Run non-destructive disposable database test
LATEST_BACKUP=$(ls -t /var/www/ai_invoice_assistant/backups/database/*.sql.gz | head -1)
DISPOSABLE_TEST=1 /var/www/ai_invoice_assistant/scripts/restore_db.sh "$LATEST_BACKUP" aia_disposable_test_db
```

3. Add daily backup cron jobs:
```bash
sudo crontab -e
```

Add the following entries (nightly backup at 2:00 AM and 2:30 AM):
```cron
0 2 * * * /var/www/ai_invoice_assistant/scripts/backup_db.sh >> /var/log/ai_backup_db.log 2>&1
30 2 * * * /var/www/ai_invoice_assistant/scripts/backup_media.sh >> /var/log/ai_backup_media.log 2>&1
```

---

## 15. Logging & Telemetry

- **Application Logs:** `/var/www/ai_invoice_assistant/logs/ai_invoice_assistant.log` (Rotated at 10MB)
- **Security Audit Logs:** `/var/www/ai_invoice_assistant/logs/security.log`
- **Gunicorn Logs:** `/var/log/gunicorn/ai_invoice_access.log`, `/var/log/gunicorn/ai_invoice_error.log`
- **Celery Logs:** `/var/log/celery/worker1.log`, `/var/log/celery/beat.log`
- **Nginx Logs:** `/var/log/nginx/ai_invoice_access.log`, `/var/log/nginx/ai_invoice_error.log`

---

## 16. Health Checks

Query the health check endpoint:

```bash
curl -s https://invoices.example.com/api/health/ | jq .
```

Expected output:
```json
{
  "status": "healthy",
  "app": "ok",
  "database": "ok",
  "redis": "ok",
  "timestamp": 1775558400
}
```

---

## 17. Updating & Redeploying

When deploying a new release:

```bash
cd /var/www/ai_invoice_assistant
git pull origin main

source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput

sudo systemctl restart ai-invoice-web.service
sudo systemctl restart ai-invoice-celery.service
sudo systemctl restart ai-invoice-beat.service
sudo systemctl reload nginx

# Verify deployment health
curl -s https://invoices.example.com/api/health/
```

---

## 18. Rollback Procedure

If an issue occurs after a release:

```bash
# 1. Rollback code to previous git commit tag
git checkout <previous-tag-or-commit>

# 2. Revert migrations if necessary
python manage.py migrate <app_name> <previous_migration_name>

# 3. Restore database snapshot if schema corrupted
/var/www/ai_invoice_assistant/scripts/restore_db.sh backups/database/ai_invoice_production_mysql_<timestamp>.sql.gz

# 4. Restart services
sudo systemctl restart ai-invoice-web ai-invoice-celery ai-invoice-beat
```

---

## 19. Troubleshooting Guide

| Issue | Likely Cause | Resolution |
| :--- | :--- | :--- |
| **502 Bad Gateway** | Gunicorn process is down or socket permissions incorrect. | Run `sudo systemctl status ai-invoice-web.service` and check socket permissions in `/run/gunicorn/`. |
| **500 Internal Server Error** | Missing `.env` setting, database down, or migration error. | Inspect `/var/www/ai_invoice_assistant/logs/ai_invoice_assistant.log`. |
| **Invoices Stuck in Processing** | Celery worker is offline or Redis is unreachable. | Run `sudo systemctl status ai-invoice-celery.service` and `redis-cli ping`. |
| **CSRF Verification Failed** | Domain missing from `DJANGO_CSRF_TRUSTED_ORIGINS`. | Add `https://invoices.example.com` to `DJANGO_CSRF_TRUSTED_ORIGINS` in `.env`. |
| **Static files 404** | `collectstatic` was not run or Nginx alias is incorrect. | Run `python manage.py collectstatic --noinput` and check Nginx permissions. |
| **Media 404 on Download** | `USE_X_ACCEL_REDIRECT` path mismatch. | Check Nginx `location /protected_media/` directive matches `PROTECTED_MEDIA_URL`. |

---

## 20. Production Verification Checklist

- [ ] `DEBUG=False` verified in `.env`
- [ ] Strong unique `DJANGO_SECRET_KEY` set
- [ ] `ALLOWED_HOSTS` matches domain name
- [ ] `CSRF_TRUSTED_ORIGINS` includes `https://domain`
- [ ] MySQL / PostgreSQL running with secure password
- [ ] Redis running on `127.0.0.1:6379`
- [ ] Migrations applied with `python manage.py migrate`
- [ ] Static files collected with `python manage.py collectstatic`
- [ ] Gunicorn service (`ai-invoice-web.service`) active and running
- [ ] Celery worker (`ai-invoice-celery.service`) active and running
- [ ] Celery Beat (`ai-invoice-beat.service`) active and running
- [ ] Nginx active with valid SSL certificate
- [ ] Protected media access restricted (no raw media directory exposed)
- [ ] Health check endpoint `/api/health/` returns `200 OK`
- [ ] Smoke tests passed (`python scripts/smoke_test.py`)
- [ ] Daily backup cron jobs active
