#!/usr/bin/env python
"""
Health check utility for Redis connectivity.
Exits with 0 if Redis is reachable and responds to PING.
Exits with 1 if Redis is unreachable or returns an error.
"""
import sys
import os

# Add parent directory to path to load settings if needed
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(parent_dir, ".env"))
except ImportError:
    pass

import re
import urllib.parse

def mask_redis_url(url: str) -> str:
    """Mask credentials in Redis connection URL to prevent secret leakage in logs."""
    return re.sub(r":([^@]+)@", ":****@", url)

try:
    import redis
    redis_url = os.environ.get("CELERY_BROKER_URL")
    if not redis_url:
        host = os.environ.get("REDIS_HOST", "127.0.0.1")
        port = int(os.environ.get("REDIS_PORT", 6379))
        password = os.environ.get("REDIS_PASSWORD", "").strip() or None
        db = int(os.environ.get("REDIS_BROKER_DB", 0))
        quoted_pwd = urllib.parse.quote(password, safe="") if password else ""
        auth = f":{quoted_pwd}@" if quoted_pwd else ""
        redis_url = f"redis://{auth}{host}:{port}/{db}"

    timeout = float(os.environ.get("REDIS_CHECK_TIMEOUT", "2.0"))
    client = redis.from_url(redis_url, socket_timeout=timeout)
    masked = mask_redis_url(redis_url)
    if client.ping():
        info = client.info("server")
        version = info.get("redis_version", "unknown")
        print(f"[OK] Redis is online and responsive at {masked} (Version: {version})")
        sys.exit(0)
    else:
        print(f"[ERROR] Redis ping failed at {masked}")
        sys.exit(1)
except Exception as exc:
    fallback_url = mask_redis_url(redis_url if "redis_url" in locals() else "redis://127.0.0.1:6379/0")
    print(f"[ERROR] Redis is unreachable at {fallback_url}: {exc}")
    sys.exit(1)
