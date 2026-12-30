import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable case-insensitively."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


_IS_TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"
_INSECURE_DEFAULT_SECRET = "default-insecure-key"
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", _INSECURE_DEFAULT_SECRET)
DEBUG = _env_bool("DEBUG", default=False)
if (
    not DEBUG
    and not _IS_TESTING
    and (
        not SECRET_KEY or SECRET_KEY == _INSECURE_DEFAULT_SECRET or len(SECRET_KEY) < 32
    )
):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be set to a strong random value (at least 32 characters) when DEBUG=False."
    )
_default_hosts = "*" if DEBUG else "127.0.0.1,localhost"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("ALLOWED_HOSTS", _default_hosts).split(",")
    if host.strip()
]
_RENDER_HOSTNAME = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
if (
    _RENDER_HOSTNAME
    and _RENDER_HOSTNAME not in ALLOWED_HOSTS
    and "*" not in ALLOWED_HOSTS
):
    ALLOWED_HOSTS.append(_RENDER_HOSTNAME)
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "career_app",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "career_app.middleware.APIRequestAnalysisMiddleware",
]

_DEFAULT_FRONTEND_ORIGINS = (
    "http://localhost:3000,http://127.0.0.1:3000,"
    "http://localhost:5173,http://127.0.0.1:5173"
)


def _parse_origins(
    env_var: str, defaults: str = _DEFAULT_FRONTEND_ORIGINS
) -> list[str]:
    """Parse a comma-separated origin list from env_var with defaults fallback."""
    raw = os.getenv(env_var, defaults)
    return [host.strip() for host in raw.split(",") if host.strip()]


CORS_ALLOWED_ORIGINS = _parse_origins("CORS_ALLOWED_ORIGINS")
CORS_ALLOWED_ORIGIN_REGEXES = [
    pattern.strip()
    for pattern in os.getenv("CORS_ALLOWED_ORIGIN_REGEXES", "").split(",")
    if pattern.strip()
]
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = _parse_origins("CSRF_TRUSTED_ORIGINS")

if _RENDER_HOSTNAME:
    _render_origin = f"https://{_RENDER_HOSTNAME}"
    if _render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_render_origin)
    if _render_origin not in CORS_ALLOWED_ORIGINS:
        CORS_ALLOWED_ORIGINS.append(_render_origin)

ROOT_URLCONF = "core_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "core_project.wsgi.application"

import dj_database_url

# Normalized SQLite Database Configuration for quick setup, with production fallback
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}
# Set specific SQLite options if we are using SQLite
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    DATABASES["default"]["OPTIONS"] = {"timeout": 20}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
_USE_UPLOADTHING = bool(os.getenv("UPLOADTHING_TOKEN", "").strip())
STORAGES = {
    "default": {
        "BACKEND": (
            "career_app.storage.UploadThingStorage"
            if _USE_UPLOADTHING
            else "django.core.files.storage.FileSystemStorage"
        ),
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
SERVE_MEDIA = _env_bool("SERVE_MEDIA", default=DEBUG)
ENABLE_HEAVY_LOCAL_NLP = _env_bool("ENABLE_HEAVY_LOCAL_NLP", default=False)
AUTO_RETRAIN_ON_NEW_ROLE = _env_bool(
    "AUTO_RETRAIN_ON_NEW_ROLE", default=not _IS_TESTING
)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Celery & Broker Settings (supports Upstash REDIS_URL fallback with TLS rediss://)
_REDIS_URL = os.getenv("REDIS_URL", "").strip()
_REDIS_PREFIX = os.getenv("REDIS_PREFIX", "").strip().strip(":")
# Use ResilientRedisCache (with LocMemCache fallback) when REDIS_URL is configured outside tests
CACHES = (
    {
        "default": {
            "BACKEND": "core_project.cache.ResilientRedisCache",
            "LOCATION": _REDIS_URL,
            "KEY_PREFIX": _REDIS_PREFIX,
            "OPTIONS": {
                "socket_connect_timeout": 1,
                "socket_timeout": 1,
            },
        }
    }
    if (_REDIS_URL and not _IS_TESTING)
    else {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "careerai-default-cache",
            "KEY_PREFIX": _REDIS_PREFIX,
        }
    }
)
CELERY_BROKER_URL = (
    os.getenv("CELERY_BROKER_URL") or _REDIS_URL or "redis://127.0.0.1:6379/0"
)
CELERY_RESULT_BACKEND = (
    os.getenv("CELERY_RESULT_BACKEND") or _REDIS_URL or "redis://127.0.0.1:6379/0"
)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
# CELERY_TASK_ALWAYS_EAGER = True  # Ensure tasks run synchronously without Redis
CELERY_TASK_ALWAYS_EAGER = False  # Ensure tasks run asynchronously with Redis
CELERY_TASK_PUBLISH_RETRY = False
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "max_retries": 0,
    "socket_connect_timeout": 1,
    "socket_timeout": 1,
    **({"global_keyprefix": f"{_REDIS_PREFIX}:"} if _REDIS_PREFIX else {}),
}
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {
    "retry_policy": {"max_retries": 0},
}

REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/hour",
        "user": "300/hour",
        "auth": "10/minute",
        "upload_anon": "5/hour",
        "upload_user": "20/hour",
        "ai": "30/hour",
    },
}

# Cross-origin session cookies: use SameSite=None + Secure in HTTPS production (Vercel <-> Render)
SESSION_COOKIE_SAMESITE = os.getenv(
    "SESSION_COOKIE_SAMESITE", "Lax" if DEBUG else "None"
)
CSRF_COOKIE_SAMESITE = os.getenv("CSRF_COOKIE_SAMESITE", "Lax" if DEBUG else "None")
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
# Browsers reject SameSite=None cookies without Secure; fall back to Lax on HTTP local dev.
if not SESSION_COOKIE_SECURE and str(SESSION_COOKIE_SAMESITE).lower() == "none":
    SESSION_COOKIE_SAMESITE = "Lax"
if not CSRF_COOKIE_SECURE and str(CSRF_COOKIE_SAMESITE).lower() == "none":
    CSRF_COOKIE_SAMESITE = "Lax"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Structured logging so Celery task errors are visible in the console
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "career_app": {
            "handlers": ["console"],
            "level": "DEBUG",
            "propagate": False,
        },
    },
}

# Production security hardening (only active when DEBUG=False)
if not DEBUG:
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SESSION_COOKIE_HTTPONLY = True
    CSRF_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = not _IS_TESTING and _env_bool(
        "SECURE_SSL_REDIRECT", default=True
    )
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
