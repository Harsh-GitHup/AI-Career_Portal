import base64
import json
import os
from unittest.mock import MagicMock, patch

from django.core.checks import Tags, run_checks
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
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
from career_app.storage import UploadThingStorage, parse_uploadthing_token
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
    @patch("career_app.views.id_token.verify_oauth2_token")
    def test_social_login_requires_configured_client_id(self, mock_verify):
        response = self.client.post(
            "/api/social-login/", {"token": "any-token"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {"error": "Google login is not configured."})
        mock_verify.assert_not_called()

    @patch("career_app.views.analyze_resume")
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
            "resume.pdf", b"file_content", content_type="application/pdf"
        )

        response = self.client.post(
            "/api/upload-resume/",
            {"resume": pdf, "user_id": self.user.id},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.target_role, "Software Engineer")
        self.assertEqual(self.profile.current_skills, ["Python", "Django"])
        self.assertEqual(self.profile.academics.count(), 1)
        self.assertEqual(
            self.profile.academics.first().institution, "Victim University"
        )
        self.assertFalse(ResumeAnalysis.objects.filter(user=self.user).exists())
        self.assertTrue(
            StudentProfile.objects.filter(
                user__isnull=True, id=response.data["profile_id"]
            ).exists()
        )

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

        prod_secret = (
            "prod-random-secret-key-with-plenty-of-entropy-and-length-64chars!"
        )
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
        "career_app.views.analyze_resume", side_effect=RuntimeError("db secret boom")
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
        mock_put.assert_called_once()
