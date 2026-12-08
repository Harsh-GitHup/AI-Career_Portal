import os
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

import core_project.settings as core_settings
from career_app.models import (
    AcademicRecord,
    CareerRole,
    CourseRecommendation,
    Opportunity,
    ProfileMatch,
    ResumeAnalysis,
    RoleSkill,
    StudentProfile,
)


class CareerAppTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="testuser", password="testpassword"
        )
        self.profile = StudentProfile.objects.create(
            user=self.user,
            target_role="Software Engineer",
            current_skills=["Python", "Django"],
        )

        self.opportunity = Opportunity.objects.create(
            dedupe_hash="opp1",
            title="Django Developer",
            provider="TechCorp",
            opportunity_type="Job",
            is_free=True,
            url="http://example.com/job1",
        )
        ProfileMatch.objects.create(
            profile=self.profile, opportunity=self.opportunity, relevance_score=85.0
        )

    def test_login_api(self):
        response = self.client.post(
            "/api/login/",
            {"username": "testuser", "password": "testpassword"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("user_id", response.data)

    def test_register_api(self):
        response = self.client.post(
            "/api/register/",
            {"username": "newuser", "password": "newpassword", "email": "new@test.com"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(User.objects.filter(username="newuser").exists())

    def test_opportunities_list(self):
        response = self.client.get("/api/opportunities/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data["results"]), 1)

    def test_opportunities_can_filter_by_type_and_free_status(self):
        Opportunity.objects.create(
            dedupe_hash="opp2",
            title="Paid Bootcamp",
            provider="LearnCorp",
            opportunity_type="Course",
            is_free=False,
            url="http://example.com/course1",
        )

        response = self.client.get(
            "/api/opportunities/", {"type": "job", "is_free": "true"}
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["title"], "Django Developer")

    def test_opportunity_types_api(self):
        response = self.client.get("/api/opportunities/types/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, ["Job"])

    def test_opportunities_can_filter_by_provider(self):
        Opportunity.objects.create(
            dedupe_hash="opp_prov",
            title="Frontend Developer",
            provider="YouTube - Code",
            opportunity_type="Course",
            is_free=True,
            url="http://example.com/course",
        )
        # Search by prefix "YouTube"
        response = self.client.get("/api/opportunities/", {"provider": "YouTube"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["title"], "Frontend Developer")

    def test_opportunity_providers_api(self):
        Opportunity.objects.create(
            dedupe_hash="opp_prov_2",
            title="Backend Course",
            provider="YouTube - Web",
            opportunity_type="Course",
            is_free=True,
            url="http://example.com/course2",
        )
        response = self.client.get("/api/opportunities/providers/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should contain "TechCorp" and "YouTube" (the distinct split top-levels)
        self.assertIn("TechCorp", response.data)
        self.assertIn("YouTube", response.data)

    def test_opportunities_search_and_ordering(self):
        response = self.client.get(
            "/api/opportunities/", {"search": "Django", "ordering": "title"}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data["results"]), 1)
        self.assertIn(
            "Django Developer", [r["title"] for r in response.data["results"]]
        )

    def test_student_profile_update(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.patch(
            f"/api/profiles/{self.profile.id}/",
            {"target_role": "Senior Engineer"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.target_role, "Senior Engineer")

    def test_academic_record_crud(self):
        self.client.force_authenticate(user=self.user)
        res = self.client.post(
            "/api/academics/",
            {
                "degree": "B.Sc",
                "institution": "MIT",
                "graduation_year": 2025,
                "cgpa": 9.0,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        record_id = res.data["id"]

        # Read
        res = self.client.get("/api/academics/")
        self.assertEqual(len(res.data["results"]), 1)

        # Delete
        res = self.client.delete(f"/api/academics/{record_id}/")
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)

    def test_recommendations_api(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get("/api/recommendations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("opportunities", response.data)
        self.assertEqual(len(response.data["opportunities"]), 1)

    def test_profile_unauthenticated(self):
        # Should block access to profiles without auth
        response = self.client.get("/api/profiles/")
        self.assertIn(
            response.status_code,
            [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN],
        )

    def test_toggle_bookmark(self):
        self.client.force_authenticate(user=self.user)
        match = ProfileMatch.objects.first()
        response = self.client.post(f"/api/bookmark/{match.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_bookmarked"])

        response = self.client.post(f"/api/bookmark/{match.id}/")
        self.assertFalse(response.data["is_bookmarked"])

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

    @patch("career_app.views.os.getenv", return_value=None)
    def test_chatbot_local_fallback(self, _mock_getenv):
        self.client.force_authenticate(user=self.user)

        response = self.client.post(
            "/api/chatbot/",
            {"message": "How should I improve my resume?"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("resume", response.data["response"].lower())

    def test_chatbot_requires_message(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.post("/api/chatbot/", {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("career_app.views.os.getenv", return_value=None)
    def test_cover_letter_uses_local_fallback_without_api_key(self, _mock_getenv):
        self.client.force_authenticate(user=self.user)

        response = self.client.post(f"/api/cover-letter/{self.opportunity.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("Django Developer", response.data["cover_letter"])
        self.assertTrue(
            ProfileMatch.objects.get(
                profile=self.profile, opportunity=self.opportunity
            ).cover_letter
        )

    @patch("career_app.views.os.getenv", return_value=None)
    def test_interview_evaluation_uses_local_fallback_without_api_key(
        self, _mock_getenv
    ):
        self.client.force_authenticate(user=self.user)

        response = self.client.post(
            "/api/interview-evaluate/",
            {
                "question": "Describe a project you delivered.",
                "answer": "I improved the deployment process and reduced release time.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("Rating:", response.data["feedback"])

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

    @override_settings(GOOGLE_CLIENT_ID="test-google-client-id")
    @patch("career_app.views.id_token.verify_oauth2_token")
    def test_social_login_creates_profile_and_returns_username(self, mock_verify):
        mock_verify.return_value = {
            "email": "google-user@example.com",
            "name": "Google User",
        }

        response = self.client.post(
            "/api/social-login/", {"token": "valid-token"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_verify.assert_called_once()
        self.assertEqual(
            mock_verify.call_args.kwargs["audience"], "test-google-client-id"
        )
        user = User.objects.get(username="google-user@example.com")
        self.assertEqual(response.data["username"], user.username)
        self.assertTrue(StudentProfile.objects.filter(user=user).exists())

    @patch("career_app.views.analyze_resume")
    @patch("career_app.tasks.run_universal_scraper.delay")
    def test_upload_resume_api(self, mock_scraper, mock_analyze):
        # Mock analysis result
        class MockAnalysis:
            def __init__(self):
                self.full_name = "Jane Doe"
                self.target_professions = ["Data Scientist"]
                self.extracted_skills = ["Python"]
                self.skill_gaps = []
                self.recommended_courses = []
                self.resume_improvements = []
                self.interview_questions = []
                self.summary = "Data-focused software professional."
                self.projects = ["Resume analyzer"]
                self.experience = ["Software engineering intern"]
                self.academic_records = [
                    {
                        "degree": "B.Tech",
                        "institution": "Example University",
                        "graduation_year": 2024,
                        "cgpa": 8.5,
                    }
                ]

        mock_analyze.return_value = MockAnalysis()

        self.client.force_authenticate(user=self.user)
        # We simulate a PDF file upload
        pdf = SimpleUploadedFile(
            "resume.pdf", b"file_content", content_type="application/pdf"
        )

        response = self.client.post(
            "/api/upload-resume/", {"resume": pdf}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["full_name"], "Jane Doe")
        self.assertEqual(response.data["target_role"], "Data Scientist")
        self.assertEqual(response.data["bio"], "Data-focused software professional.")
        self.assertEqual(response.data["extracted_skills"], ["Python"])
        self.assertEqual(response.data["current_skills"], ["Python"])
        self.assertEqual(len(response.data["academic_records"]), 1)
        self.assertEqual(response.data["academics"], response.data["academic_records"])
        self.assertEqual(AcademicRecord.objects.count(), 1)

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

    def test_opportunity_serializer_includes_created_at(self):
        response = self.client.get("/api/opportunities/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("created_at", response.data["results"][0])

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

    def test_career_paths_ranking_and_anonymous_fallback(self):
        backend_role = CareerRole.objects.create(
            title="Backend Engineer",
            description="Builds APIs and services.",
        )
        RoleSkill.objects.create(role=backend_role, skill_name="Python")
        RoleSkill.objects.create(role=backend_role, skill_name="Django")
        RoleSkill.objects.create(role=backend_role, skill_name="PostgreSQL")

        data_role = CareerRole.objects.create(
            title="Data Scientist",
            description="Analyzes datasets and trains models.",
        )
        RoleSkill.objects.create(role=data_role, skill_name="Python")
        RoleSkill.objects.create(role=data_role, skill_name="SQL")
        RoleSkill.objects.create(role=data_role, skill_name="TensorFlow")

        # Anonymous user gets 0% match scores without 401/403
        anon_response = self.client.get("/api/career-paths/")
        self.assertEqual(anon_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(anon_response.data), 2)
        self.assertTrue(all(item["match_score"] == 0 for item in anon_response.data))

        # Authenticated user with ["Python", "Django"] matches Backend Engineer higher
        self.client.force_authenticate(user=self.user)
        auth_response = self.client.get("/api/career-paths/")
        self.assertEqual(auth_response.status_code, status.HTTP_200_OK)
        self.assertEqual(auth_response.data[0]["title"], "Backend Engineer")
        self.assertEqual(auth_response.data[0]["match_score"], 67)
        self.assertEqual(auth_response.data[0]["matching_skills"], ["Python", "Django"])
        self.assertEqual(auth_response.data[0]["missing_skills"], ["PostgreSQL"])
        self.assertEqual(auth_response.data[1]["title"], "Data Scientist")
        self.assertEqual(auth_response.data[1]["match_score"], 33)

    def test_courses_list_and_filters(self):
        CourseRecommendation.objects.create(
            skill_name="Docker",
            course_title="Docker Mastery",
            url="https://example.com/docker",
            provider="SWAYAM",
        )
        CourseRecommendation.objects.create(
            skill_name="React",
            course_title="React Foundations",
            url="https://example.com/react",
            provider="NPTEL",
        )
        self.profile.skill_gaps = ["Docker"]
        self.profile.save(update_fields=["skill_gaps"])

        all_response = self.client.get("/api/courses/")
        self.assertEqual(all_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(all_response.data["results"]), 2)

        skill_response = self.client.get("/api/courses/", {"skill": "rea"})
        self.assertEqual(skill_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(skill_response.data["results"]), 1)
        self.assertEqual(
            skill_response.data["results"][0]["course_title"], "React Foundations"
        )

        anon_gaps_response = self.client.get("/api/courses/", {"gaps_only": "true"})
        self.assertEqual(anon_gaps_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(anon_gaps_response.data["results"]), 0)

        self.client.force_authenticate(user=self.user)
        auth_gaps_response = self.client.get("/api/courses/", {"gaps_only": "true"})
        self.assertEqual(auth_gaps_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(auth_gaps_response.data["results"]), 1)
        self.assertEqual(
            auth_gaps_response.data["results"][0]["course_title"], "Docker Mastery"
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

    def test_celery_publish_configured_to_fail_fast_when_redis_down(self):
        self.assertFalse(settings.CELERY_TASK_PUBLISH_RETRY)
        self.assertEqual(settings.CELERY_BROKER_TRANSPORT_OPTIONS.get("max_retries"), 0)
        self.assertEqual(
            settings.CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS.get(
                "retry_policy", {}
            ).get("max_retries"),
            0,
        )
