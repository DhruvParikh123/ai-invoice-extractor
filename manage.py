#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def _should_start_dev_services() -> bool:
    """
    Return True only when ALL of the following hold:
      1. The command is ``runserver`` (not migrate, test, shell, etc.)
      2. This is the PARENT process — Django's autoreloader sets RUN_MAIN="true"
         in the child; we skip service startup there to avoid duplicates.
      3. DEBUG mode is active (guard against accidentally running in prod).
    """
    if len(sys.argv) < 2 or sys.argv[1] != "runserver":
        return False
    if os.environ.get("RUN_MAIN") == "true":
        return False
    # Read DEBUG from env before Django is fully configured (fast path)
    debug_env = os.environ.get("DJANGO_DEBUG", os.environ.get("DEBUG", "True"))
    if debug_env.lower() not in ("true", "1", "yes"):
        return False
    return True


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc

    # Auto-start Redis, Celery Worker, and Celery Beat for local development.
    # This runs only in the parent runserver process (not in autoreloader children)
    # and only when DEBUG=True.  Skipped for all other management commands.
    if _should_start_dev_services():
        try:
            from dev_services import start_dev_services
            start_dev_services()
        except Exception as exc:  # noqa: BLE001
            print(f"[dev_services] WARNING: Could not start dev services: {exc}")
            print("[dev_services] Django will start without Redis/Celery.")

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
