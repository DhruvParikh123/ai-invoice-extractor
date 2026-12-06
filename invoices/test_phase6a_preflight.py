"""
Phase 6A Preflight and Safe Staging Deployment Verification Tests.
Validates:
1. Staging configuration safety guards (no production DB name, no placeholder secrets).
2. Database restore script argument parsing and production protection logic.
3. Least-privilege ownership and permission separation (no recursive www-data ownership of app code).
4. Systemd runtime directory and Nginx staging configuration consistency.
"""

from pathlib import Path
from django.test import TestCase


class StagingPackageSafetyTests(TestCase):
    def setUp(self):
        self.base_dir = Path(__file__).resolve().parent.parent

    def test_staging_example_does_not_contain_production_endpoints(self):
        """Verify .env.staging.example contains only isolated staging values."""
        staging_env_path = self.base_dir / ".env.staging.example"
        self.assertTrue(staging_env_path.exists(), ".env.staging.example must exist.")
        content = staging_env_path.read_text(encoding="utf-8")

        # DB name must be ai_invoice_staging
        self.assertIn("DB_NAME=ai_invoice_staging", content)
        self.assertNotIn("DB_NAME=ai_invoice_production", content)

        # Redis databases must be isolated (e.g. DB 2, DB 3, not default 0/1)
        self.assertIn("/2", content)
        self.assertIn("/3", content)

        # Debug must be False
        self.assertIn("DJANGO_DEBUG=False", content)

    def test_deploy_staging_script_has_safety_guards_and_least_privilege(self):
        """Verify scripts/deploy_staging.sh enforces least privilege and aborts on unsafe inputs."""
        script_path = self.base_dir / "scripts" / "deploy_staging.sh"
        self.assertTrue(script_path.exists(), "scripts/deploy_staging.sh must exist.")
        content = script_path.read_text(encoding="utf-8")

        # Abort if DB_NAME contains 'prod' (case-insensitive check)
        self.assertIn('LOWER_DB_NAME="$(echo "${DB_NAME:-}" | tr \'[:upper:]\' \'[:lower:]\')"', content)
        # Abort if secret is placeholder
        self.assertIn('DJANGO_SECRET_KEY:-}" == *"change-me"*', content)
        # Abort if DB_PASSWORD is placeholder
        self.assertIn('DB_PASSWORD:-}" == *"change_this"*', content)
        # Least privilege: deployer owns code, group is www-data
        self.assertIn('chown -R "${DEPLOY_USER}:www-data" "$APP_DIR"', content)
        # Only logs and media are owned writeable by www-data
        self.assertIn('chown -R www-data:www-data "${APP_DIR}/logs" "${APP_DIR}/media"', content)

    def test_restore_db_script_has_target_database_override_and_case_insensitive_prod_guard(self):
        """Verify scripts/restore_db.sh supports target DB parameter and guards against production overwrites."""
        script_path = self.base_dir / "scripts" / "restore_db.sh"
        self.assertTrue(script_path.exists(), "scripts/restore_db.sh must exist.")
        content = script_path.read_text(encoding="utf-8")

        # Target DB can be passed as argument 2
        self.assertIn('TARGET_DB="${2:-', content)
        # Case-insensitive production check
        self.assertIn('LOWER_TARGET="$(echo "$TARGET_DB" | tr \'[:upper:]\' \'[:lower:]\')"', content)
        # Explicit confirmation required if target DB contains 'prod'
        self.assertIn("RESTORE_OVER_PRODUCTION", content)
        # Disposable test mode guard against overwriting active DB
        self.assertIn('DISPOSABLE_TEST', content)
        # Uses psql with ON_ERROR_STOP=on
        self.assertIn("ON_ERROR_STOP=on", content)

    def test_systemd_units_specify_runtime_directories(self):
        """Verify systemd service units contain RuntimeDirectory declarations for Linux tmpfs."""
        systemd_dir = self.base_dir / "deployment" / "systemd"
        web_service = (systemd_dir / "ai-invoice-web.service").read_text(encoding="utf-8")
        celery_service = (systemd_dir / "ai-invoice-celery.service").read_text(encoding="utf-8")
        beat_service = (systemd_dir / "ai-invoice-beat.service").read_text(encoding="utf-8")

        self.assertIn("RuntimeDirectory=gunicorn", web_service)
        self.assertIn("RuntimeDirectory=celery", celery_service)
        self.assertIn("RuntimeDirectory=celery", beat_service)
        self.assertIn("LogsDirectory=celery", celery_service)

    def test_staging_nginx_config_exists(self):
        """Verify dedicated staging Nginx configuration file is present and valid."""
        staging_nginx = self.base_dir / "deployment" / "nginx" / "ai_invoice_staging.conf"
        self.assertTrue(staging_nginx.exists(), "ai_invoice_staging.conf must exist.")
        content = staging_nginx.read_text(encoding="utf-8")
        self.assertIn("upstream aia_staging_gunicorn", content)
        self.assertIn("location /protected_media/", content)
        self.assertIn("client_max_body_size 35M", content)

    def test_phase6c_redis_special_character_url_quoting(self):
        """Verify Redis password is URL-encoded so special characters don't corrupt connection URLs."""
        import urllib.parse
        from django.conf import settings
        special_pass = "P@ssw:rd/123!#%&"
        quoted = urllib.parse.quote(special_pass, safe="")
        self.assertNotIn("@", quoted)
        self.assertNotIn(":", quoted)
        self.assertNotIn("/", quoted)

        settings_path = self.base_dir / "ai_invoice_assistant" / "settings.py"
        content = settings_path.read_text(encoding="utf-8")
        self.assertIn("urllib.parse.quote(REDIS_PASSWORD", content)

    def test_phase6c_deploy_staging_validation_and_nginx_automation(self):
        """Verify deploy_staging.sh anchors directory, rejects missing DB_NAME, validates DEPLOY_USER, and installs Nginx."""
        script_path = self.base_dir / "scripts" / "deploy_staging.sh"
        content = script_path.read_text(encoding="utf-8")

        self.assertIn('cd "$APP_DIR"', content)
        self.assertIn('[ -z "${DB_NAME:-}" ]', content)
        self.assertIn('CELERY_BROKER_URL:-}" == *"change_this"*', content)
        self.assertIn('DJANGO_DEBUG must be explicitly set to False', content)
        self.assertIn('id "$DEPLOY_USER"', content)
        self.assertIn('ai_invoice_staging.conf', content)

    def test_phase6c_backup_restore_disposable_safety_and_integrity(self):
        """Verify backup/restore scripts handle overrides, verify gzip integrity, and enforce disposable boundaries."""
        backup_path = self.base_dir / "scripts" / "backup_db.sh"
        restore_path = self.base_dir / "scripts" / "restore_db.sh"
        b_content = backup_path.read_text(encoding="utf-8")
        r_content = restore_path.read_text(encoding="utf-8")

        # Backup DB honors CLI argument 1 override even when .env is sourced
        self.assertIn('CLI_DB_OVERRIDE="${1:-${DB_NAME:-}}"', b_content)
        self.assertIn('gzip -t "$BACKUP_FILE"', b_content)
        self.assertIn("trap 'if [ $? -ne 0 ]", b_content)

        # Restore verifies gzip before restoring
        self.assertIn('gzip -t "$BACKUP_FILE"', r_content)
        # Restore refuses to target active staging DB or prod in disposable mode
        self.assertIn('ai_invoice_staging', r_content)
        self.assertIn('DISPOSABLE_TEST', r_content)

    def test_phase6c_gunicorn_log_directory_provisioned(self):
        """Verify ai-invoice-web.service provisions LogsDirectory for Gunicorn."""
        web_service = (self.base_dir / "deployment" / "systemd" / "ai-invoice-web.service").read_text(encoding="utf-8")
        self.assertIn("LogsDirectory=gunicorn", web_service)
        self.assertIn("LogsDirectoryMode=0755", web_service)

    def test_phase6c_smoke_test_and_check_redis_enhancements(self):
        """Verify smoke_test.py supports --host header and check_redis.py masks credentials."""
        smoke_path = self.base_dir / "scripts" / "smoke_test.py"
        check_path = self.base_dir / "scripts" / "check_redis.py"
        s_content = smoke_path.read_text(encoding="utf-8")
        c_content = check_path.read_text(encoding="utf-8")

        self.assertIn("--host", s_content)
        self.assertIn('self.session.headers["Host"] = self.host', s_content)
        self.assertIn("mask_redis_url", c_content)
        self.assertIn("urllib.parse.quote", c_content)
