# ==============================================================================
# Gunicorn Production Configuration for AI Invoice Assistant
# ==============================================================================
import multiprocessing
import os

# Server Socket
bind = os.environ.get("GUNICORN_BIND", "unix:/run/gunicorn/ai_invoice_assistant.sock")
backlog = 2048

# Worker Processes
# Standard formula: (2 * CPUs) + 1
workers = int(os.environ.get("GUNICORN_WORKERS", multiprocessing.cpu_count() * 2 + 1))
worker_class = "sync"
worker_connections = 1000
timeout = int(os.environ.get("GUNICORN_TIMEOUT", 180))  # 180s for AI/OCR operations
keepalive = 5

# Memory management: restart workers periodically to prevent memory leaks
max_requests = 1000
max_requests_jitter = 50

# Process Naming & User
proc_name = "ai_invoice_assistant"
user = "www-data"
group = "www-data"

# Logging
accesslog = "/var/log/gunicorn/ai_invoice_access.log"
errorlog = "/var/log/gunicorn/ai_invoice_error.log"
loglevel = "info"
capture_output = True

# Security / Environment
limit_request_line = 4094
limit_request_fields = 100
limit_request_field_size = 8190
