import os
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

import core_project.settings as core_settings
from career_app.adapters.universal_scraper import _is_relevant_scraped_result
from career_app.local_nlp import LocalNLPResumeParser
from career_app.ml_pipeline import _analyze_resume_locally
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

    def test_health_and_root_endpoints_and_analysis_headers(self):
        root_res = self.client.get("/")
        self.assertEqual(root_res.status_code, status.HTTP_200_OK)
        self.assertEqual(root_res.json()["status"], "ok")

        health_res = self.client.get("/api/health/")
        self.assertEqual(health_res.status_code, status.HTTP_200_OK)
        self.assertEqual(health_res.data, {"status": "ok", "database": "ok"})
        self.assertTrue(health_res.headers.get("X-Request-Id"))
        self.assertIsNotNone(health_res.headers.get("X-Response-Time-Ms"))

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

    def test_interview_evaluate_rejects_invalid_analysis_id_and_blank_text(self):
        self.client.force_authenticate(user=self.user)
        res_blank = self.client.post(
            "/api/interview-evaluate/",
            {"question": "  ", "answer": "  "},
            format="json",
        )
        self.assertEqual(res_blank.status_code, status.HTTP_400_BAD_REQUEST)

        res_bad_id = self.client.post(
            "/api/interview-evaluate/",
            {"question": "Tell me", "answer": "Answer", "analysis_id": "abc"},
            format="json",
        )
        self.assertEqual(res_bad_id.status_code, status.HTTP_400_BAD_REQUEST)

    def test_career_paths_supports_skills_query_param_for_guests(self):
        role = CareerRole.objects.create(title="Cloud Engineer", description="Cloud")
        RoleSkill.objects.create(role=role, skill_name="Docker")
        RoleSkill.objects.create(role=role, skill_name="AWS")

        res = self.client.get("/api/career-paths/", {"skills": "Docker"})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data[0]["title"], "Cloud Engineer")
        self.assertEqual(res.data[0]["match_score"], 50)

    def test_local_nlp_parser_extracts_name_skills_role_academics_and_grouped_sections(
        self,
    ):
        fs_role = CareerRole.objects.create(title="Full Stack Web Developer")
        for s in ["Python", "Django", "Angular", "MySQL", "Git", "REST APIs"]:
            RoleSkill.objects.create(role=fs_role, skill_name=s)
        hr_role = CareerRole.objects.create(title="Human Resources (HR) Executive")
        for s in ["Talent Acquisition", "Employee Relations", "Payroll Management"]:
            RoleSkill.objects.create(role=hr_role, skill_name=s)

        resume_text = """
HARSH KESHARWANI
Sagar, Madhya Pradesh, India | harsh@example.com
SUMMARY
Full-Stack Software Engineer building Python (Django, FastAPI), React.js, Next.js, and Angular apps.
TECHNICAL SKILLS
Python, JavaScript, TypeScript, Django, Django REST Framework, React.js, Next.js, Angular, MySQL, Docker, Git, REST APIs
EXPERIENCE
Full-Stack Software Engineer (Freelance Consultant) | Independent Software Consultant
June 2024 – Present
• Engineered normalized MySQL schemas and JWT-authenticated REST APIs, elim-
inating manual ledger tracking.
PROJECTS
CareerAI MP | Django, MySQL, Redis, Celery, LangChain Live Demo
• Built asynchronous AI skill-gap routing platform using Celery and Redis.
EDUCATION & CERTIFICATIONS
Bachelor of Technology (B.Tech) in Computer Science and Engineering CGPA: 7.9 / 10
Corporate Institute of Science and Technology, Bhopal, Madhya Pradesh Graduated: June 2024
Certifications: Full Stack Python Development Certification
"""
        with (
            patch("career_app.local_nlp.get_sentence_model", return_value=None),
            patch("career_app.local_nlp.get_zero_shot", return_value=None),
        ):
            parser = LocalNLPResumeParser(resume_text)
            skills = parser.extract_skills()
            roles = parser.determine_roles(skills)
            academics = parser.extract_academic_records()
            projects = parser.extract_projects()
            experience = parser.extract_experience()
            analysis = _analyze_resume_locally(resume_text)

        self.assertEqual(analysis.full_name, "Harsh Kesharwani")
        self.assertEqual(analysis.target_professions[0], "Full Stack Web Developer")
        self.assertEqual(parser.extract_name(), "Harsh Kesharwani")
        self.assertEqual(roles[0], "Full Stack Web Developer")
        for expected_skill in (
            "Python",
            "Django",
            "React",
            "Next.js",
            "TypeScript",
            "Docker",
            "REST APIs",
            "MySQL",
        ):
            self.assertIn(expected_skill, skills)
        self.assertEqual(len(academics), 1)
        self.assertEqual(academics[0]["graduation_year"], 2024)
        self.assertAlmostEqual(academics[0]["cgpa"], 7.9, places=1)
        self.assertIn("Corporate Institute", academics[0]["institution"])
        self.assertEqual(len(projects), 1)
        self.assertIn("CareerAI MP", projects[0]["title"])
        self.assertEqual(len(experience), 1)
        self.assertIn(
            "eliminating manual ledger tracking", experience[0]["description"]
        )

    def test_local_nlp_parser_inline_header_sections(self):
        text = (
            "Alex Smith - Software Engineer\n"
            "Summary: Experienced Python and Django developer.\n"
            "Experience: Senior Developer at Tech Corp.\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            parser = LocalNLPResumeParser(text)
            self.assertEqual(parser.extract_name(), "Alex Smith")
            self.assertIn("Python", parser.extract_skills())
            self.assertEqual(len(parser.extract_experience()), 1)

    def test_scraper_domain_guard_rejects_off_domain_and_spam(self):
        self.assertFalse(
            _is_relevant_scraped_result(
                "https://www.xvideos-india.com/lang/hindi",
                "Spam Result",
                "aicte-india.org",
            )
        )
        self.assertFalse(
            _is_relevant_scraped_result(
                "https://www.zhihu.com/question/123",
                "每个月花一百多块订阅ChatGPT",
                "mmsky.mp.gov.in",
            )
        )
        self.assertTrue(
            _is_relevant_scraped_result(
                "https://unstop.com/hackathons/ai-challenge",
                "AI Hackathon 2026",
                "unstop.com",
            )
        )
        self.assertTrue(
            _is_relevant_scraped_result(
                "https://www.myscheme.gov.in/schemes/pmkvy",
                "PMKVY Skill Development Scheme",
                "mmsky.mp.gov.in",
            )
        )

    def test_inactive_opportunities_excluded_from_types_and_providers(self):
        Opportunity.objects.create(
            dedupe_hash="inactive_spam_1",
            title="Spam Entry",
            provider="SpamProvider",
            opportunity_type="SpamType",
            is_active=False,
            url="https://example.com/spam",
        )
        types_res = self.client.get("/api/opportunities/types/")
        prov_res = self.client.get("/api/opportunities/providers/")
        self.assertNotIn("SpamType", types_res.data)
        self.assertNotIn("SpamProvider", prov_res.data)

    @patch("career_app.views.analyze_resume")
    @patch(
        "career_app.tasks.run_universal_scraper.delay",
        side_effect=RuntimeError("Redis down"),
    )
    def test_upload_resume_preserves_academics_when_parsed_empty_and_scores_inline(
        self, _mock_delay, mock_analyze
    ):
        AcademicRecord.objects.create(
            student=self.profile,
            degree="B.Tech CSE",
            institution="Manual University",
            graduation_year=2024,
            cgpa=8.75,
        )

        class MockAnalysis:
            full_name = "Test User"
            target_professions = ["Software Engineer"]
            extracted_skills = ["Python", "Django"]
            skill_gaps = []
            recommended_courses = []
            resume_improvements = []
            interview_questions = []
            summary = "Python dev"
            projects = []
            experience = []
            academic_records = []

        mock_analyze.return_value = MockAnalysis()
        self.client.force_authenticate(user=self.user)
        pdf = SimpleUploadedFile(
            "r.pdf", b"%PDF-1.4 content", content_type="application/pdf"
        )
        res = self.client.post(
            "/api/upload-resume/", {"resume": pdf}, format="multipart"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(self.profile.academics.count(), 1)
        self.assertEqual(
            self.profile.academics.first().institution, "Manual University"
        )

    def test_db_trained_role_classifier_and_multiformat_resume_parsing(self):
        import tempfile
        from pathlib import Path

        from career_app.local_nlp import LocalNLPResumeParser
        from career_app.local_nlp_trainer import (
            clear_role_classifier_cache,
            train_and_save_role_classifier,
        )

        # Ensure DB has rich CareerRoles for trainer inside the isolated test database
        fs_role = CareerRole.objects.create(
            title="Full Stack Web Developer",
            description="End-to-end web development with Python, Django, Angular/React, and SQL.",
        )
        for skill in ("Python", "Django", "Angular", "MySQL", "Git", "REST APIs"):
            RoleSkill.objects.create(role=fs_role, skill_name=skill)

        ds_role = CareerRole.objects.create(
            title="Data Scientist / ML Engineer",
            description="Machine learning, statistics, Pandas, SQL, and data analytics.",
        )
        for skill in (
            "Python",
            "Pandas",
            "Scikit-learn",
            "TensorFlow",
            "SQL",
            "Statistics",
        ):
            RoleSkill.objects.create(role=ds_role, skill_name=skill)

        hr_role = CareerRole.objects.create(
            title="Human Resources (HR) Executive",
            description="Talent acquisition, employee relations, and people operations.",
        )
        RoleSkill.objects.create(role=hr_role, skill_name="Talent Acquisition")
        RoleSkill.objects.create(role=hr_role, skill_name="Communication")
        mech_role = CareerRole.objects.create(
            title="Mechanical Design Engineer",
            description="CAD modeling, thermodynamics, and manufacturing processes.",
        )
        RoleSkill.objects.create(role=mech_role, skill_name="AutoCAD")
        RoleSkill.objects.create(role=mech_role, skill_name="SolidWorks")
        RoleSkill.objects.create(role=mech_role, skill_name="Project Management")

        with tempfile.TemporaryDirectory() as tmp_dir:
            artifact_path = Path(tmp_dir) / "role_classifier.joblib"
            summary = train_and_save_role_classifier(output_path=artifact_path)
            self.assertTrue(artifact_path.exists())
            self.assertGreaterEqual(summary["total_samples"], 12)

        clear_role_classifier_cache()

        # 1. Two-column bottom-sidebar PDF + Educational Qualifications + John Doe cleanup
        two_col = (
            "SUMMARY\nBackend Engineer scaling REST APIs using Python, Django, FastAPI, Redis.\n"
            "SKILLS\nPython, Django, FastAPI, Redis, PostgreSQL, Docker, CI/CD, Git\n"
            "PROJECTS\n"
            "E-Commerce API Platform github.com/user/shop\n"
            "• Designed JWT authentication and RBAC endpoints.\n"
            "Team Task Manager (Real-Time Backend) github.com/user/taskhub\n"
            "• Built WebSocket collaboration rooms.\n"
            "EDUCATIONAL QUALIFICATIONS\n"
            "B. Tech in Computer Science & Engineering Corporate Institute of Technology, Bhopal, Madhya\n"
            "Pradesh — 2020 – 2024, 7.9 CGPA\n"
            "Aarav Sharma John Doe\n"
            "Backend Developer\n"
            "Email aarav@example.com\n"
            "Phone +91-9999999999\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            p1 = LocalNLPResumeParser(two_col)
            self.assertEqual(p1.extract_name(), "Aarav Sharma")
            self.assertEqual(
                p1.determine_roles(p1.extract_skills())[0], "Full Stack Web Developer"
            )
            self.assertEqual(len(p1.extract_projects()), 2)
            acad1 = p1.extract_academic_records()
            self.assertEqual(acad1[0]["graduation_year"], 2024)
            self.assertAlmostEqual(acad1[0]["cgpa"], 7.9, places=2)

        # 2. LinkedIn Plus Code header + HTML entity unescaping
        linkedin_txt = (
            "Contact\nJ94F+GQG, Lane No. 2, Mamura,\nSector 66, Noida, Uttar Pradesh\n"
            "9999999999 (Mobile)\n"
            "Top Skills\nAngular\n"
            "Riya Verma\n"
            "Software Engineer | Full-Stack Developer | Python &amp; React\n"
            "Summary\nFull-stack engineer building React and Django applications.\n"
            "Education\nCorporate Institute of Science and Technology\n"
            "Bachelor of Technology - BTech, Computer Science (2020 - 2024)\n"
            "Government Higher Secondary School, MP\n"
            "12th, Science (2019 - 2020)\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            p2 = LocalNLPResumeParser(linkedin_txt)
            self.assertEqual(p2.extract_name(), "Riya Verma")
            acad2 = p2.extract_academic_records()
            self.assertEqual(acad2[0]["graduation_year"], 2024)
            self.assertIn("Bachelor of Technology", acad2[0]["degree"])

        # 3. .NET Full Stack + PERSONAL DETAILS DOB isolation + LaTeX/kerning cleanup
        dotnet_txt = (
            "utfcode\nutf8.sty 3.10 UTF-8 input encoding 13.06.2000\n"
            "MANOJ KUMAR\n.NET Full Stack Developer\n"
            "T echnical Skills\nC#, ASP.NET Core, ASP.NET MVC, Entity Framework, LINQ, SQL Server, AJAX, jQuery, Firebase, Git\n"
            "PROJECTS\nA TM Management System GitHub Link\n"
            "Challenge: High manual teller queue latency.\n"
            "Action: Built role-based queue workflow.\n"
            "Result: Cut lookup time by 40%.\n"
            "EDUCATION\nMCA — Swami Vivekanand University 2021 – 2023 | 71% | CGP A: 8.1\n"
            "PERSONAL DETAILS\nDate of Birth: 20 May 1997\nLanguages: English, Hindi\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            p3 = LocalNLPResumeParser(dotnet_txt)
            self.assertEqual(p3.extract_name(), "Manoj Kumar")
            s3 = p3.extract_skills()
            for expected in (
                "C#",
                "ASP.NET Core",
                "ASP.NET MVC",
                "Entity Framework",
                "SQL Server",
                "Firebase",
            ):
                self.assertIn(expected, s3)
            self.assertEqual(len(p3.extract_projects()), 1)
            self.assertEqual(p3.extract_projects()[0]["title"], "ATM Management System")
            acad3 = p3.extract_academic_records()
            self.assertEqual(len(acad3), 1)
            self.assertEqual(acad3[0]["graduation_year"], 2023)
            self.assertAlmostEqual(acad3[0]["cgpa"], 8.1, places=2)

        # 4. Data Analyst resume ranks Data Scientist / ML Engineer first & parses trailing CGPA
        analyst_txt = (
            "NEHA GUPTA +919876543210 | neha@example.com\nData Analyst | github.com/neha\n"
            "SKILLS\nPython, NumPy, Pandas, Scikit-learn, Matplotlib, Seaborn, SQL, Microsoft Excel, Tableau\n"
            "EDUCATION\nB.Tech in Computer Science | 8.4 CGPA\nABC Institute of Technology | May 2024\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            p4 = LocalNLPResumeParser(analyst_txt)
            self.assertEqual(p4.extract_name(), "Neha Gupta")
            roles4 = p4.determine_roles(p4.extract_skills())
            self.assertEqual(roles4[0], "Data Scientist / ML Engineer")
            acad4 = p4.extract_academic_records()
            self.assertAlmostEqual(acad4[0]["cgpa"], 8.4, places=2)
            self.assertEqual(acad4[0]["graduation_year"], 2024)

        # 5. Customer Support / Non-Tech with Communication + Project Management must NOT misclassify as Mechanical
        nontech_txt = (
            "Kabir Jain\nCustomer Support Associate\n"
            "KEY SKILLS\nCustomer Support, Query Resolution, Communication, CRM Tools, Project Management, Microsoft Excel\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            p5 = LocalNLPResumeParser(nontech_txt)
            roles5 = p5.determine_roles(p5.extract_skills())
            self.assertNotEqual(roles5[0], "Mechanical Design Engineer")

        # 6. Apostrophe dates ("Aug '20 — Jun '24"), nested "Projects:" inside Education, & LinkedIn experience bullets
        apostrophe_txt = (
            "Meera Nair\nFull Stack Developer\n"
            "EXPERIENCE\n"
            "Web Development\n"
            "Cognifyz Technologies\n"
            "Sep '23 — Oct '23\n"
            "Bhopal, India (Remote)\n"
            "Problem: Build responsive UI modules.\n"
            "Action: Implemented responsive cards and forms.\n"
            "UI/UX Optimization: Built accessible forms with fast navigation.\n"
            "Intern\n"
            "Oasis Infobyte\n"
            "Nov '23 — Dec '23\n"
            "Action: Built Python voice automation utilities.\n"
            "EDUCATION\n"
            "Bachelor of Technology in Computer Science, Corporate Institute of Science and Technology Aug '20 — Jun '24\n"
            "Projects:\n"
            "Sample Course Project: Exploratory analysis dashboard.\n"
            "Highschool in Mathematics, Government Higher Secondary School Jul '19 — May '20\n"
            "Stream: Science\n"
            "PROJECTS\n"
            "Data Visualization Web App – Live Link\n"
            "Action: Built interactive analytics dashboard with Flask.\n"
        )
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
            p6 = LocalNLPResumeParser(apostrophe_txt)
            self.assertEqual(len(p6.extract_experience()), 2)
            self.assertEqual(
                p6.extract_experience()[0]["company"], "Cognifyz Technologies"
            )
            self.assertEqual(len(p6.extract_projects()), 1)
            self.assertEqual(
                p6.extract_projects()[0]["title"], "Data Visualization Web App"
            )
            acad6 = p6.extract_academic_records()
            self.assertEqual(len(acad6), 2)
            self.assertEqual(acad6[0]["graduation_year"], 2024)
            self.assertEqual(acad6[1]["graduation_year"], 2020)

    def test_deploy_security_defaults_when_debug_disabled(self):
        import os

        from django.core.checks import Tags, run_checks
        from django.test import override_settings

        from core_project.settings import _env_bool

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
