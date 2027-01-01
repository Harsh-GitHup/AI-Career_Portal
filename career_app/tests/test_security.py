import base64
import json
import os
import runpy
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pypdf
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.checks import Tags, run_checks
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.signals import request_finished
from django.db import close_old_connections
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APIClient

import core_project.settings as core_settings
from career_app.models import (
    AcademicRecord,
    ProfileMatch,
    ResumeAnalysis,
    StudentProfile,
)
from career_app.serializers import ResumeAnalysisSerializer
from career_app.storage import (
    UPLOADTHING_ACCESS_URL,
    UPLOADTHING_DELETE_URL,
    UPLOADTHING_PREPARE_URL,
    UploadThingStorage,
    parse_uploadthing_token,
)
from career_app.tests.base import BaseCareerAppTestCase
from core_project.settings import _env_bool


class SecurityTests(BaseCareerAppTestCase):
    """Authentication, authorization scoping, input validation, CORS/CSRF, and deploy security tests."""

    def test_profile_unauthenticated(self):
        # Should block access to profiles without auth
        response = self.client.get("/api/profiles/")
        self.assertIn(
            response.status_code,
            [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN],
        )

    def test_resume_and_cover_letter_history_are_scoped_to_user(self):
        ResumeAnalysis.objects.create(
            user=self.user,
            target_role="Software Engineer",
            current_skills=["Python"],
        )
        ProfileMatch.objects.filter(profile=self.profile).update(
            cover_letter="Dear hiring team"
        )

        self.client.force_authenticate(user=self.user)
        resume_response = self.client.get("/api/resume-history/")
        cover_letter_response = self.client.get("/api/cover-letter-history/")

        self.assertEqual(resume_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resume_response.data["results"]), 1)
        resume_item = resume_response.data["results"][0]
        self.assertNotIn("user", resume_item)
        self.assertNotIn("resume_file", resume_item)
        self.assertIn("resume_file_url", resume_item)
        self.assertEqual(cover_letter_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(cover_letter_response.data["results"]), 1)
        self.assertIn("created_at", cover_letter_response.data["results"][0])

    @override_settings(GOOGLE_CLIENT_ID="test-google-client-id")
    def test_social_login_invalid_token(self):
        response = self.client.post(
            "/api/social-login/", {"token": "invalid_token"}, format="json"
        )
        # Google Auth will throw ValueError for 'invalid_token'
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    @override_settings(GOOGLE_CLIENT_ID="")
    @patch("career_app.views.auth.id_token.verify_oauth2_token")
    def test_social_login_requires_configured_client_id(self, mock_verify):
        response = self.client.post(
            "/api/social-login/", {"token": "any-token"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {"error": "Google login is not configured."})
        mock_verify.assert_not_called()

    @patch("career_app.views.resumes.analyze_resume")
    @patch("career_app.tasks.run_universal_scraper.delay")
    def test_upload_resume_unauthenticated_ignores_user_id(
        self, _mock_scraper, mock_analyze
    ):
        AcademicRecord.objects.create(
            student=self.profile,
            degree="B.Tech",
            institution="Victim University",
            graduation_year=2025,
            cgpa=9.1,
        )

        class MockAnalysis:
            def __init__(self):
                self.full_name = "Attacker Name"
                self.target_professions = ["Security Tester"]
                self.extracted_skills = ["Nmap"]
                self.skill_gaps = ["Python"]
                self.recommended_courses = []
                self.resume_improvements = []
                self.interview_questions = []
                self.summary = "Overwritten bio"
                self.projects = ["Evil Project"]
                self.experience = ["Evil Corp"]
                self.academic_records = [
                    {
                        "degree": "Fake Degree",
                        "institution": "Fake Inst",
                        "graduation_year": 2026,
                        "cgpa": 5.0,
                    }
                ]

        mock_analyze.return_value = MockAnalysis()
        pdf = SimpleUploadedFile(
            "resume.pdf", b"%PDF-1.4\nfile_content", content_type="application/pdf"
        )

        response = self.client.post(
            "/api/upload-resume/",
            {"resume": pdf, "user_id": self.user.id},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data["profile_id"])
        self.assertIsNone(response.data["analysis_id"])
        self.assertFalse(response.data["persisted"])
        self.assertEqual(response.data["candidate_name"], "Attacker Name")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.target_role, "Software Engineer")
        self.assertEqual(self.profile.current_skills, ["Python", "Django"])
        self.assertEqual(self.profile.academics.count(), 1)
        self.assertEqual(
            self.profile.academics.first().institution, "Victim University"
        )
        self.assertFalse(ResumeAnalysis.objects.filter(user=self.user).exists())
        self.assertFalse(StudentProfile.objects.filter(user__isnull=True).exists())

    def test_auth_me_anonymous_and_authenticated(self):
        anon_response = self.client.get("/api/auth/me/")
        self.assertEqual(anon_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            anon_response.data,
            {
                "authenticated": False,
                "user_id": None,
                "username": None,
                "email": None,
                "profile": None,
            },
        )

        self.user.email = "testuser@example.com"
        self.user.save(update_fields=["email"])
        self.client.force_authenticate(user=self.user)

        auth_response = self.client.get("/api/auth/me/")
        self.assertEqual(auth_response.status_code, status.HTTP_200_OK)
        self.assertTrue(auth_response.data["authenticated"])
        self.assertEqual(auth_response.data["user_id"], self.user.id)
        self.assertEqual(auth_response.data["username"], "testuser")
        self.assertEqual(auth_response.data["email"], "testuser@example.com")
        self.assertEqual(
            auth_response.data["profile"]["target_role"], "Software Engineer"
        )
        self.assertEqual(
            auth_response.data["profile"]["current_skills"], ["Python", "Django"]
        )

    def test_frontend_dev_origins_trusted_for_cors_and_csrf(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CORS_ALLOWED_ORIGINS", None)
            os.environ.pop("CSRF_TRUSTED_ORIGINS", None)
            cors_origins = core_settings._parse_origins("CORS_ALLOWED_ORIGINS")
            csrf_origins = core_settings._parse_origins("CSRF_TRUSTED_ORIGINS")

        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            self.assertIn(origin, cors_origins)
            self.assertIn(origin, csrf_origins)

        with patch.dict(
            os.environ,
            {
                "CORS_ALLOWED_ORIGINS": "https://app.example.com, https://admin.example.com"
            },
            clear=False,
        ):
            self.assertEqual(
                core_settings._parse_origins("CORS_ALLOWED_ORIGINS"),
                ["https://app.example.com", "https://admin.example.com"],
            )

    def test_upload_resume_rejects_non_pdf_and_empty_file(self):
        txt = SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain")
        res_txt = self.client.post(
            "/api/upload-resume/", {"resume": txt}, format="multipart"
        )
        self.assertEqual(res_txt.status_code, status.HTTP_400_BAD_REQUEST)

        empty_pdf = SimpleUploadedFile("empty.pdf", b"", content_type="application/pdf")
        res_empty = self.client.post(
            "/api/upload-resume/", {"resume": empty_pdf}, format="multipart"
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

    def test_deploy_security_defaults_when_debug_disabled(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(_env_bool("DEBUG", default=False))
        with patch.dict(os.environ, {"DEBUG": "true"}, clear=True):
            self.assertTrue(_env_bool("DEBUG", default=False))

        settings_path = str(Path(settings.BASE_DIR) / "core_project" / "settings.py")
        with (
            patch("dotenv.load_dotenv"),
            patch("sys.argv", ["manage.py", "check"]),
            patch.dict(
                os.environ,
                {"DEBUG": "False", "DJANGO_SECRET_KEY": "x"},
                clear=True,
            ),
            self.assertRaises(ImproperlyConfigured),
        ):
            runpy.run_path(settings_path)

        prod_secret = (
            "prod-random-secret-key-with-plenty-of-entropy-and-length-64chars!"
        )
        with (
            patch("dotenv.load_dotenv"),
            patch("sys.argv", ["manage.py", "check"]),
            patch.dict(
                os.environ,
                {"DEBUG": "False", "DJANGO_SECRET_KEY": prod_secret},
                clear=True,
            ),
        ):
            loaded = runpy.run_path(settings_path)
            self.assertFalse(loaded["SERVE_MEDIA"])

        with override_settings(
            DEBUG=False,
            SECRET_KEY=prod_secret,
            SECURE_HSTS_SECONDS=31536000,
            SECURE_HSTS_INCLUDE_SUBDOMAINS=True,
            SECURE_HSTS_PRELOAD=True,
            SECURE_SSL_REDIRECT=True,
            SESSION_COOKIE_SECURE=True,
            CSRF_COOKIE_SECURE=True,
        ):
            issues = run_checks(tags=[Tags.security], include_deployment_checks=True)
            self.assertEqual(issues, [])

    def test_csrf_endpoint_and_enforced_session_auth(self):
        csrf_client = APIClient(enforce_csrf_checks=True)
        csrf_res = csrf_client.get("/api/auth/csrf/")
        self.assertEqual(csrf_res.status_code, status.HTTP_200_OK)
        token = csrf_res.data["csrfToken"]
        self.assertTrue(token)
        self.assertIn("csrftoken", csrf_res.cookies)

        csrf_client.force_login(self.user)
        blocked = csrf_client.post("/api/chatbot/", {"message": "Hi"}, format="json")
        self.assertEqual(blocked.status_code, status.HTTP_403_FORBIDDEN)

        # Fetch fresh token after session rotation on force_login
        fresh_token = csrf_client.get("/api/auth/csrf/").data["csrfToken"]
        allowed = csrf_client.post(
            "/api/chatbot/",
            {"message": "Hello"},
            format="json",
            HTTP_X_CSRFTOKEN=fresh_token,
        )
        self.assertEqual(allowed.status_code, status.HTTP_200_OK)

    def test_register_rejects_weak_passwords_via_django_validators(self):
        res = self.client.post(
            "/api/register/",
            {"username": "weakuser", "password": "123456", "email": "w@test.com"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", res.data)
        self.assertIn("errors", res.data)

    @override_settings(DEBUG=False)
    @patch(
        "career_app.views.resumes.analyze_resume",
        side_effect=RuntimeError("db secret boom"),
    )
    def test_upload_resume_hides_exception_details_when_debug_false(
        self, _mock_analyze
    ):
        pdf = SimpleUploadedFile(
            "resume.pdf", b"%PDF-1.4 content", content_type="application/pdf"
        )
        res = self.client.post(
            "/api/upload-resume/", {"resume": pdf}, format="multipart"
        )
        self.assertEqual(res.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertNotIn("details", res.data)
        self.assertEqual(res.data["error"], "Failed to process the uploaded resume.")

    def test_upload_resume_magic_bytes_size_pdf_read_error_and_404_message_500(self):
        fake_pdf = SimpleUploadedFile(
            "fake.pdf", b"not-a-pdf-header", content_type="application/pdf"
        )
        res_magic = self.client.post(
            "/api/upload-resume/", {"resume": fake_pdf}, format="multipart"
        )
        self.assertEqual(res_magic.status_code, status.HTTP_400_BAD_REQUEST)

        oversized = SimpleUploadedFile(
            "big.pdf",
            b"%PDF-1.4\n" + (b"0" * (10 * 1024 * 1024)),
            content_type="application/pdf",
        )
        res_big = self.client.post(
            "/api/upload-resume/", {"resume": oversized}, format="multipart"
        )
        self.assertEqual(res_big.status_code, status.HTTP_400_BAD_REQUEST)

        valid_pdf = SimpleUploadedFile(
            "corrupt.pdf", b"%PDF-1.4\ncorrupt", content_type="application/pdf"
        )
        with patch(
            "career_app.views.resumes.analyze_resume",
            side_effect=pypdf.errors.PdfReadError("bad xref"),
        ):
            res_corrupt = self.client.post(
                "/api/upload-resume/", {"resume": valid_pdf}, format="multipart"
            )
        self.assertEqual(res_corrupt.status_code, status.HTTP_400_BAD_REQUEST)

        another_pdf = SimpleUploadedFile(
            "boom.pdf", b"%PDF-1.4\nboom", content_type="application/pdf"
        )
        with (
            override_settings(DEBUG=False),
            patch(
                "career_app.views.resumes.analyze_resume",
                side_effect=RuntimeError("upstream 404 db secret"),
            ),
        ):
            res_err = self.client.post(
                "/api/upload-resume/", {"resume": another_pdf}, format="multipart"
            )
        self.assertEqual(res_err.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(
            res_err.data, {"error": "Failed to process the uploaded resume."}
        )
        self.assertNotIn("404", str(res_err.data))

    def test_rate_throttling_upload_auth_and_ai_scopes(self):
        cache.clear()
        for idx in range(5):
            res = self.client.post("/api/upload-resume/", {}, format="multipart")
            self.assertEqual(
                res.status_code,
                status.HTTP_400_BAD_REQUEST,
                f"Expected 400 on upload request #{idx + 1}",
            )
        res_upload_limited = self.client.post(
            "/api/upload-resume/", {}, format="multipart"
        )
        self.assertEqual(
            res_upload_limited.status_code, status.HTTP_429_TOO_MANY_REQUESTS
        )

        cache.clear()
        for idx in range(10):
            res = self.client.post("/api/login/", {}, format="json")
            self.assertEqual(
                res.status_code,
                status.HTTP_400_BAD_REQUEST,
                f"Expected 400 on auth request #{idx + 1}",
            )
        res_auth_limited = self.client.post("/api/login/", {}, format="json")
        self.assertEqual(
            res_auth_limited.status_code, status.HTTP_429_TOO_MANY_REQUESTS
        )

        cache.clear()
        self.client.force_authenticate(user=self.user)
        for idx in range(30):
            res = self.client.post("/api/chatbot/", {}, format="json")
            self.assertEqual(
                res.status_code,
                status.HTTP_400_BAD_REQUEST,
                f"Expected 400 on ai request #{idx + 1}",
            )
        res_ai_limited = self.client.post("/api/chatbot/", {}, format="json")
        self.assertEqual(res_ai_limited.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    @override_settings(GOOGLE_CLIENT_ID="test-google-client-id")
    @patch("career_app.views.auth.id_token.verify_oauth2_token")
    def test_social_login_email_verification_collision_and_long_email(
        self, mock_verify
    ):
        # Missing email -> 401
        mock_verify.return_value = {"email_verified": True, "name": "No Email"}
        res_missing = self.client.post(
            "/api/social-login/", {"token": "t1"}, format="json"
        )
        self.assertEqual(res_missing.status_code, status.HTTP_401_UNAUTHORIZED)

        # Unverified email -> 401
        mock_verify.return_value = {
            "email": "unverified@example.com",
            "email_verified": False,
        }
        res_unverified = self.client.post(
            "/api/social-login/", {"token": "t2"}, format="json"
        )
        self.assertEqual(res_unverified.status_code, status.HTTP_401_UNAUTHORIZED)

        # Existing password user whose username collides with Google email -> 409
        User.objects.create_user(
            username="collide@example.com",
            email="",
            password="Str0ng!Password2026",
        )
        mock_verify.return_value = {
            "email": "collide@example.com",
            "email_verified": True,
            "name": "Collision User",
        }
        res_collision = self.client.post(
            "/api/social-login/", {"token": "t3"}, format="json"
        )
        self.assertEqual(res_collision.status_code, status.HTTP_409_CONFLICT)

        # >150 char email creates valid user with username <= 150 chars
        long_email = ("a" * 145) + "@example.com"
        self.assertGreater(len(long_email), 150)
        mock_verify.return_value = {
            "email": long_email,
            "email_verified": True,
            "name": "Long Email User",
        }
        res_long = self.client.post(
            "/api/social-login/", {"token": "t4"}, format="json"
        )
        self.assertEqual(res_long.status_code, status.HTTP_200_OK)
        created = User.objects.get(email=long_email)
        self.assertLessEqual(len(created.username), 150)
        self.assertEqual(res_long.data["username"], created.username)

    def test_register_duplicate_username_returns_generic_error(self):
        res = self.client.post(
            "/api/register/",
            {
                "username": self.user.username,
                "password": "Str0ng!CareerPass2026",
                "email": "dup@example.com",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            res.data, {"error": "Unable to create account with those credentials."}
        )
        self.assertNotIn("already exists", str(res.data).lower())

    def test_resume_file_endpoint_privacy_local_and_signed_storage(self):
        other_user = User.objects.create_user(
            username="otheruser", password="Str0ng!Password2026"
        )
        pdf_bytes = b"%PDF-1.4\nprivate resume bytes"

        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            analysis = ResumeAnalysis.objects.create(
                user=self.user,
                candidate_name="Alice Candidate",
                resume_file=SimpleUploadedFile(
                    "alice.pdf", pdf_bytes, content_type="application/pdf"
                ),
                target_role="Software Engineer",
            )
            url = f"/api/resume-history/{analysis.id}/file/"

            # Anonymous -> 401/403
            anon_res = self.client.get(url)
            self.assertIn(
                anon_res.status_code,
                [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN],
            )

            # Another user -> 404
            self.client.force_authenticate(user=other_user)
            other_res = self.client.get(url)
            self.assertEqual(other_res.status_code, status.HTTP_404_NOT_FOUND)

            # Owner on local storage -> 200 application/pdf
            self.client.force_authenticate(user=self.user)
            owner_res = self.client.get(url)
            try:
                self.assertEqual(owner_res.status_code, status.HTTP_200_OK)
                self.assertEqual(owner_res["Content-Type"], "application/pdf")
                self.assertEqual(b"".join(owner_res.streaming_content), pdf_bytes)
            finally:
                # closing_iterator_wrapper already calls owner_res.close() with
                # close_old_connections disconnected; calling close() a second time
                # fires request_finished again and closes PostgreSQL mid-TestCase.
                if not owner_res.closed:
                    request_finished.disconnect(close_old_connections)
                    try:
                        owner_res.close()
                    finally:
                        request_finished.connect(close_old_connections)

            # Owner when storage exposes get_signed_url -> 302 redirect
            signed_storage = MagicMock()
            signed_storage.get_signed_url.return_value = (
                "https://signed.example.com/alice.pdf?sig=abc"
            )
            with patch.object(
                ResumeAnalysis._meta.get_field("resume_file"),
                "storage",
                signed_storage,
            ):
                redirect_res = self.client.get(url)
            self.assertEqual(redirect_res.status_code, status.HTTP_302_FOUND)
            self.assertEqual(
                redirect_res["Location"],
                "https://signed.example.com/alice.pdf?sig=abc",
            )
            signed_storage.get_signed_url.assert_called_once_with(
                analysis.resume_file.name, expires_in=300
            )

            # Signed URL error -> sanitized 502
            failing_storage = MagicMock()
            failing_storage.get_signed_url.side_effect = RuntimeError(
                "secret uploadthing token error"
            )
            with patch.object(
                ResumeAnalysis._meta.get_field("resume_file"),
                "storage",
                failing_storage,
            ):
                err_res = self.client.get(url)
            self.assertEqual(err_res.status_code, status.HTTP_502_BAD_GATEWAY)
            self.assertEqual(err_res.data, {"error": "Unable to retrieve resume file."})
            self.assertNotIn("secret", str(err_res.data).lower())

    def test_resume_analysis_serializer_omits_user_and_raw_file(self):
        analysis = ResumeAnalysis.objects.create(
            user=self.user,
            candidate_name="Alice Candidate",
            resume_file="resumes/private_key.pdf",
            target_role="Software Engineer",
        )
        data = ResumeAnalysisSerializer(analysis).data
        self.assertNotIn("user", data)
        self.assertNotIn("resume_file", data)
        self.assertEqual(
            data["resume_file_url"], f"/api/resume-history/{analysis.id}/file/"
        )
        self.assertEqual(data["candidate_name"], "Alice Candidate")

    @override_settings(DEBUG=False)
    @patch("career_app.views.ai.os.getenv", return_value=None)
    def test_ai_endpoints_sanitize_500_when_debug_false(self, _mock_getenv):
        self.client.force_authenticate(user=self.user)

        with patch.object(
            ProfileMatch, "save", side_effect=RuntimeError("db secret cover letter")
        ):
            cl_res = self.client.post(f"/api/cover-letter/{self.opportunity.id}/")
        self.assertEqual(cl_res.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(cl_res.data, {"error": "Failed to generate cover letter."})
        self.assertNotIn("secret", str(cl_res.data).lower())

        with patch.object(
            StudentProfile, "save", side_effect=RuntimeError("db secret interview")
        ):
            iv_res = self.client.post(
                "/api/interview-evaluate/",
                {"question": "Tell me about Django.", "answer": "ORM and DRF."},
                format="json",
            )
        self.assertEqual(iv_res.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(iv_res.data, {"error": "Failed to save interview evaluation."})
        self.assertNotIn("secret", str(iv_res.data).lower())

    @patch("career_app.storage.requests.put")
    @patch("career_app.storage.requests.post")
    def test_uploadthing_storage_token_parse_and_save(self, mock_post, mock_put):
        with self.assertRaises(ImproperlyConfigured):
            parse_uploadthing_token("not-base64-json")

        raw_token = base64.b64encode(
            json.dumps({"apiKey": "sk_live_test", "appId": "app123"}).encode("utf-8")
        ).decode("utf-8")
        prepare_resp = MagicMock()
        prepare_resp.json.return_value = {
            "url": "https://upload.example.com/presigned",
            "key": "ut_key_1.pdf",
            "ufsUrl": "https://app123.ufs.sh/f/ut_key_1.pdf",
        }
        prepare_resp.raise_for_status.return_value = None
        mock_post.return_value = prepare_resp
        mock_put.return_value.raise_for_status.return_value = None

        storage = UploadThingStorage(token=raw_token)
        saved_key = storage.save("resumes/cv.pdf", ContentFile(b"%PDF-1.4"))
        self.assertEqual(saved_key, "ut_key_1.pdf")
        self.assertEqual(storage.url(saved_key), "https://app123.ufs.sh/f/ut_key_1.pdf")
        self.assertEqual(mock_post.call_args.args[0], UPLOADTHING_PREPARE_URL)
        self.assertEqual(mock_post.call_args.kwargs["json"]["acl"], "private")
        mock_put.assert_called_once()

        # get_signed_url posts to /v6/requestFileAccess
        access_resp = MagicMock()
        access_resp.json.return_value = {"url": "https://signed.example.com/ut_key_1"}
        access_resp.raise_for_status.return_value = None
        mock_post.return_value = access_resp
        self.assertEqual(
            storage.get_signed_url("ut_key_1.pdf", expires_in=300),
            "https://signed.example.com/ut_key_1",
        )
        self.assertEqual(mock_post.call_args.args[0], UPLOADTHING_ACCESS_URL)
        self.assertEqual(
            mock_post.call_args.kwargs["json"],
            {"fileKey": "ut_key_1.pdf", "expiresIn": 300},
        )
        access_resp.raise_for_status.assert_called_once()

        # delete posts to /v6/deleteFiles with keyType="fileKey" and raise_for_status()
        delete_resp = MagicMock()
        delete_resp.raise_for_status.return_value = None
        mock_post.return_value = delete_resp
        storage.delete("ut_key_1.pdf")
        self.assertEqual(mock_post.call_args.args[0], UPLOADTHING_DELETE_URL)
        self.assertEqual(
            mock_post.call_args.kwargs["json"],
            {"fileKeys": ["ut_key_1.pdf"], "keyType": "fileKey"},
        )
        delete_resp.raise_for_status.assert_called_once()

    def test_insecure_dev_falls_back_from_samesite_none_to_lax(self):
        import importlib
        import os
        import sys

        import core_project.settings as settings_module

        try:
            with (
                patch("dotenv.load_dotenv"),
                patch.dict(
                    os.environ,
                    {
                        "DEBUG": "True",
                        "SESSION_COOKIE_SAMESITE": "None",
                        "CSRF_COOKIE_SAMESITE": "None",
                    },
                    clear=False,
                ),
                patch.object(sys, "argv", ["manage.py", "runserver"]),
            ):
                reloaded = importlib.reload(settings_module)
                self.assertFalse(reloaded.SESSION_COOKIE_SECURE)
                self.assertFalse(reloaded.CSRF_COOKIE_SECURE)
                self.assertEqual(reloaded.SESSION_COOKIE_SAMESITE, "Lax")
                self.assertEqual(reloaded.CSRF_COOKIE_SAMESITE, "Lax")
        finally:
            importlib.reload(settings_module)
