import logging
import time
import uuid

from django.conf import settings
from django.http import JsonResponse

logger = logging.getLogger("career_app.api")


class APIRequestAnalysisMiddleware:
    """Analyze, time, and log every API request with a correlation request ID."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith("/api/"):
            return self.get_response(request)

        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex[:12]
        request.request_id = request_id
        start = time.perf_counter()

        try:
            response = self.get_response(request)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            user_label = (
                request.user.username
                if getattr(request, "user", None) and request.user.is_authenticated
                else "anonymous"
            )
            logger.exception(
                "API unhandled exception method=%s path=%s user=%s duration_ms=%.2f request_id=%s",
                request.method,
                request.path,
                user_label,
                duration_ms,
                request_id,
            )
            if settings.DEBUG:
                raise
            response = JsonResponse(
                {
                    "error": "Internal server error. Please try again later.",
                    "request_id": request_id,
                },
                status=500,
            )

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response["X-Request-Id"] = request_id
        response["X-Response-Time-Ms"] = f"{duration_ms:.2f}"

        user_label = (
            request.user.username
            if getattr(request, "user", None) and request.user.is_authenticated
            else "anonymous"
        )
        query_keys = sorted(request.GET.keys())
        log_msg = "API request method=%s path=%s status=%s user=%s duration_ms=%.2f query_keys=%s request_id=%s"
        log_args = (
            request.method,
            request.path,
            response.status_code,
            user_label,
            duration_ms,
            query_keys,
            request_id,
        )
        if response.status_code >= 500:
            logger.error(log_msg, *log_args)
        elif response.status_code >= 400:
            logger.warning(log_msg, *log_args)
        else:
            logger.info(log_msg, *log_args)

        return response
