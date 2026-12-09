from django.conf import settings
from django.contrib import admin
from django.http import HttpResponse, JsonResponse
from django.urls import include, path, re_path
from django.views.static import serve


def api_root(_request):
    return JsonResponse(
        {
            "service": "CareerAI REST API",
            "status": "ok",
            "endpoints": {
                "health": "/api/health/",
                "api": "/api/",
                "admin": "/admin/",
            },
        }
    )


urlpatterns = [
    path("", api_root, name="api_root"),
    path("favicon.ico", lambda _: HttpResponse(status=204)),
    path("admin/", admin.site.urls),
    # This automatically imports all API endpoints from career_app/urls.py
    path("api/", include("career_app.urls")),
]

if settings.DEBUG or getattr(settings, "SERVE_MEDIA", False):
    media_prefix = settings.MEDIA_URL.lstrip("/")
    urlpatterns += [
        re_path(
            rf"^{media_prefix}(?P<path>.*)$",
            serve,
            {"document_root": settings.MEDIA_ROOT},
        ),
    ]
