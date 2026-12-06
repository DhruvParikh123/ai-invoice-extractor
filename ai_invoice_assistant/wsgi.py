"""
WSGI config for ai_invoice_assistant project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import logging
import os
import threading

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")

application = get_wsgi_application()
app = application

_bootstrap_lock = threading.Lock()
_bootstrap_done = False
_logger = logging.getLogger(__name__)


def _ensure_vercel_database_ready():
    """
    On Vercel cold start, automatically apply pending Django migrations
    (and optionally bootstrap a superuser from env vars) if enabled.
    """
    global _bootstrap_done
    if _bootstrap_done:
        return

    from django.conf import settings

    if not getattr(settings, "IS_VERCEL", False):
        _bootstrap_done = True
        return
    if os.environ.get("AUTO_MIGRATE_ON_STARTUP", "True").lower() not in ("true", "1", "yes"):
        _bootstrap_done = True
        return

    with _bootstrap_lock:
        if _bootstrap_done:
            return
        try:
            from django.core.management import call_command
            from django.db import connections
            from django.db.migrations.executor import MigrationExecutor

            conn = connections["default"]
            executor = MigrationExecutor(conn)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            if plan:
                _logger.info("Detected %d unapplied migration(s) on Vercel; running migrate...", len(plan))
                call_command("migrate", interactive=False, verbosity=1)

            from django.contrib.auth import get_user_model

            User = get_user_model()
            if not User.objects.exists():
                su_username = (os.environ.get("DJANGO_SUPERUSER_USERNAME") or "").strip()
                su_password = os.environ.get("DJANGO_SUPERUSER_PASSWORD") or ""
                su_email = (os.environ.get("DJANGO_SUPERUSER_EMAIL") or f"{su_username}@example.com").strip()
                if su_username and su_password:
                    User.objects.create_superuser(
                        username=su_username,
                        email=su_email,
                        password=su_password,
                        role=getattr(User.Role, "ADMIN", "ADMIN"),
                    )
                    _logger.info("Bootstrapped initial superuser '%s' from environment.", su_username)
                elif os.environ.get("SEED_DEMO_DATA", "").lower() in ("true", "1", "yes"):
                    import seed_dummy_data
                    seed_dummy_data.seed()
        except Exception as exc:
            _logger.error("Vercel database auto-bootstrap failed: %s", exc, exc_info=True)
        finally:
            _bootstrap_done = True


_ensure_vercel_database_ready()
