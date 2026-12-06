import time
import logging
from django.db import connection
from django.conf import settings
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions

logger = logging.getLogger(__name__)


class HealthCheckAPIView(APIView):
    """
    Lightweight, public-safe health check endpoint.
    GET /api/health/ or GET /health/
    Verifies:
      - Django application process is alive
      - Database connectivity
      - Redis broker/cache availability
    Does NOT leak secrets, database credentials, internal IPs, or stack traces.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        health_data = {
            "status": "healthy",
            "app": "ok",
            "database": "unknown",
            "redis": "unknown",
            "timestamp": int(time.time()),
        }
        overall_healthy = True

        # 1. Database Connectivity Check
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                row = cursor.fetchone()
                if row and row[0] == 1:
                    health_data["database"] = "ok"
                else:
                    health_data["database"] = "unexpected_response"
                    overall_healthy = False
        except Exception as e:
            logger.error(f"Health check database failure: {e}")
            health_data["database"] = "unhealthy"
            overall_healthy = False

        # 2. Redis Connectivity Check (if broker configured)
        redis_broker = getattr(settings, "CELERY_BROKER_URL", "")
        if redis_broker and (redis_broker.startswith("redis://") or redis_broker.startswith("rediss://")):
            try:
                import redis
                client = redis.from_url(redis_broker, socket_timeout=2.0)
                if client.ping():
                    health_data["redis"] = "ok"
                else:
                    health_data["redis"] = "unresponsive"
            except Exception as e:
                logger.warning(f"Health check redis degraded: {e}")
                health_data["redis"] = "unavailable"
                # Redis failure is treated as degraded rather than down unless queue is mandatory
        else:
            health_data["redis"] = "not_configured"

        if not overall_healthy:
            health_data["status"] = "unhealthy"
            return Response(health_data, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response(health_data, status=status.HTTP_200_OK)
