import hashlib
import logging

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import StudentProfile
from ..serializers import StudentProfileSerializer

logger = logging.getLogger(__name__)


def _build_google_username(email: str) -> str:
    """Return a username <= 150 chars for a new Google-authenticated user."""
    if len(email) <= 150 and not User.objects.filter(username__iexact=email).exists():
        return email

    base = f"g_{hashlib.sha256(email.casefold().encode('utf-8')).hexdigest()[:16]}"
    candidate = base
    suffix = 1
    while User.objects.filter(username__iexact=candidate).exists():
        candidate = f"{base}_{suffix}"[:150]
        suffix += 1
    return candidate


class SocialLoginAPIView(APIView):
    throttle_scope = "auth"

    def post(self, request, *args, **kwargs):
        if not settings.GOOGLE_CLIENT_ID:
            return Response(
                {"error": "Google login is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        token = request.data.get("token")
        if not token:
            return Response(
                {"error": "Token is required"}, status=status.HTTP_400_BAD_REQUEST
            )

        try:
            idinfo = id_token.verify_oauth2_token(
                token,
                google_requests.Request(),
                audience=settings.GOOGLE_CLIENT_ID,
            )
        except ValueError:
            return Response(
                {"error": "Invalid token"}, status=status.HTTP_401_UNAUTHORIZED
            )

        email = str(idinfo.get("email") or "").strip()
        if not email or idinfo.get("email_verified") is not True:
            return Response(
                {"error": "A verified Google email is required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        name = str(idinfo.get("name") or "Student").strip() or "Student"

        user = User.objects.filter(email__iexact=email).order_by("id").first()
        if user is None:
            if User.objects.filter(username__iexact=email).exists():
                return Response(
                    {"error": "Unable to link this Google account automatically."},
                    status=status.HTTP_409_CONFLICT,
                )
            username = _build_google_username(email)
            user = User.objects.create_user(
                username=username,
                email=email,
                first_name=name[:150],
            )

        StudentProfile.objects.get_or_create(
            user=user,
            defaults={"full_name": name[:255], "target_role": "Student"},
        )
        login(request, user)
        return Response(
            {
                "message": "Successfully logged in",
                "user_id": user.id,
                "username": user.username,
                "email": user.email,
            }
        )


class LoginAPIView(APIView):
    throttle_scope = "auth"

    def post(self, request, *args, **kwargs):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        if not username or not password:
            return Response(
                {"error": "Username and password are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = authenticate(username=username, password=password)
        if user is not None:
            login(request, user)
            return Response(
                {
                    "message": "Successfully logged in",
                    "user_id": user.id,
                    "username": user.username,
                },
                status=status.HTTP_200_OK,
            )
        return Response(
            {"error": "Invalid username or password"},
            status=status.HTTP_401_UNAUTHORIZED,
        )


class RegisterAPIView(APIView):
    throttle_scope = "auth"

    def post(self, request, *args, **kwargs):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        email = str(request.data.get("email") or "").strip()

        if not username or not password:
            return Response(
                {"error": "Username and password are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if User.objects.filter(username=username).exists():
            return Response(
                {"error": "Unable to create account with those credentials."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_password(password, user=User(username=username, email=email))
        except ValidationError as exc:
            return Response(
                {"error": " ".join(exc.messages), "errors": list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with transaction.atomic():
                user = User.objects.create_user(
                    username=username, email=email, password=password
                )
                StudentProfile.objects.create(user=user, target_role="Student")
        except IntegrityError:
            return Response(
                {"error": "Unable to create account with those credentials."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        login(request, user)
        return Response(
            {
                "message": "Registration successful",
                "user_id": user.id,
                "username": user.username,
            },
            status=status.HTTP_201_CREATED,
        )


class LogoutAPIView(APIView):
    def post(self, request, *args, **kwargs):
        logout(request)
        return Response(
            {"message": "Successfully logged out"}, status=status.HTTP_200_OK
        )


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CSRFTokenAPIView(APIView):
    """Issue a CSRF cookie and return the token for cross-origin X-CSRFToken headers."""

    permission_classes = (AllowAny,)

    def get(self, request, *args, **kwargs):
        return Response({"csrfToken": get_token(request)}, status=status.HTTP_200_OK)


class HealthCheckAPIView(APIView):
    """Lightweight health check for Render and load balancers."""

    permission_classes = (AllowAny,)
    throttle_classes = ()

    def get(self, request, *args, **kwargs):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception as exc:  # noqa: BLE001
            logger.error("Health check database failure: %s", exc)
            return Response(
                {"status": "degraded", "database": "error"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"status": "ok", "database": "ok"}, status=status.HTTP_200_OK)


class AuthMeAPIView(APIView):
    """Return current session authentication state without raising 401/403."""

    permission_classes = (AllowAny,)

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return Response(
                {
                    "authenticated": False,
                    "user_id": None,
                    "username": None,
                    "email": None,
                    "profile": None,
                },
                status=status.HTTP_200_OK,
            )

        profile = (
            StudentProfile.objects.filter(user=request.user)
            .prefetch_related("academics")
            .first()
        )
        return Response(
            {
                "authenticated": True,
                "user_id": request.user.id,
                "username": request.user.username,
                "email": request.user.email,
                "profile": (
                    StudentProfileSerializer(profile).data if profile else None
                ),
            },
            status=status.HTTP_200_OK,
        )
