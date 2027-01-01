import tempfile
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status

from career_app.models import (
    CareerRole,
    CourseRecommendation,
    Opportunity,
    ProfileMatch,
    ResumeAnalysis,
    RoleSkill,
    StudentProfile,
)
from career_app.tests.base import BaseCareerAppTestCase
from career_app.views.auth import HealthCheckAPIView


class IntegrationTests(BaseCareerAppTestCase):
    """API endpoint, serializer, filtering, CRUD, and local fallback integration tests."""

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
            {
                "username": "newuser",
                "password": "Str0ng!CareerPass2026",
                "email": "new@test.com",
            },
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

    def test_toggle_bookmark(self):
        self.client.force_authenticate(user=self.user)
        match = ProfileMatch.objects.get(
            profile=self.profile, opportunity=self.opportunity
        )
        response = self.client.post(f"/api/bookmark/{match.opportunity_id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_bookmarked"])

        response = self.client.post(f"/api/bookmark/{match.opportunity_id}/")
        self.assertFalse(response.data["is_bookmarked"])

    @patch("career_app.views.ai.os.getenv", return_value=None)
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

    @patch("career_app.views.ai.os.getenv", return_value=None)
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

    @patch("career_app.views.ai.os.getenv", return_value=None)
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
    @patch("career_app.views.auth.id_token.verify_oauth2_token")
    def test_social_login_creates_profile_and_returns_username(self, mock_verify):
        mock_verify.return_value = {
            "email": "google-user@example.com",
            "email_verified": True,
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

    def test_opportunity_serializer_includes_created_at(self):
        response = self.client.get("/api/opportunities/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("created_at", response.data["results"][0])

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

    def test_health_and_root_endpoints_and_analysis_headers(self):
        root_res = self.client.get("/")
        self.assertEqual(root_res.status_code, status.HTTP_200_OK)
        self.assertEqual(root_res.json()["status"], "ok")

        health_res = self.client.get("/api/health/")
        self.assertEqual(health_res.status_code, status.HTTP_200_OK)
        self.assertEqual(health_res.data, {"status": "ok", "database": "ok"})
        self.assertTrue(health_res.headers.get("X-Request-Id"))
        self.assertIsNotNone(health_res.headers.get("X-Response-Time-Ms"))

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

    def test_opportunities_is_free_validation_and_filtering(self):
        Opportunity.objects.create(
            dedupe_hash="opp_paid_1",
            title="Paid Workshop",
            provider="LearnCorp",
            opportunity_type="Course",
            is_free=False,
            url="https://example.com/paid",
        )

        bad_res = self.client.get("/api/opportunities/", {"is_free": "maybe"})
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)

        free_res = self.client.get("/api/opportunities/", {"is_free": "true"})
        self.assertEqual(free_res.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [r["title"] for r in free_res.data["results"]], ["Django Developer"]
        )

        paid_res = self.client.get("/api/opportunities/", {"is_free": "false"})
        self.assertEqual(paid_res.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [r["title"] for r in paid_res.data["results"]], ["Paid Workshop"]
        )

    def test_recommendations_without_profile_creates_zero_profiles(self):
        noprofile_user = User.objects.create_user(
            username="noprofile", password="Str0ng!Password2026"
        )
        self.client.force_authenticate(user=noprofile_user)

        res = self.client.get("/api/recommendations/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data, {"schemes": [], "opportunities": []})
        self.assertFalse(StudentProfile.objects.filter(user=noprofile_user).exists())

    def test_toggle_bookmark_unknown_opportunity_returns_404(self):
        self.client.force_authenticate(user=self.user)
        res = self.client.post("/api/bookmark/999999/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_interview_evaluate_returns_404_for_missing_or_foreign_analysis_id(self):
        other_user = User.objects.create_user(
            username="other_iv_user", password="Str0ng!Password2026"
        )
        foreign_analysis = ResumeAnalysis.objects.create(
            user=other_user,
            target_role="Software Engineer",
        )
        self.client.force_authenticate(user=self.user)

        missing_res = self.client.post(
            "/api/interview-evaluate/",
            {"question": "Q", "answer": "A", "analysis_id": 999999},
            format="json",
        )
        self.assertEqual(missing_res.status_code, status.HTTP_404_NOT_FOUND)

        foreign_res = self.client.post(
            "/api/interview-evaluate/",
            {"question": "Q", "answer": "A", "analysis_id": foreign_analysis.id},
            format="json",
        )
        self.assertEqual(foreign_res.status_code, status.HTTP_404_NOT_FOUND)

    @patch("career_app.views.resumes.analyze_resume")
    @patch("career_app.tasks.run_universal_scraper.delay")
    def test_authenticated_upload_preserves_full_name_and_interview_feedbacks(
        self, _mock_delay, mock_analyze
    ):
        self.profile.full_name = "Alice Existing"
        self.profile.interview_feedbacks = {
            "Tell me about yourself": {
                "answer": "Existing answer",
                "feedback": "Existing feedback",
            }
        }
        self.profile.save(update_fields=["full_name", "interview_feedbacks"])

        class MockAnalysis:
            full_name = "Parsed Resume Name"
            target_professions = ["Backend Engineer"]
            extracted_skills = ["Python"]
            skill_gaps = []
            recommended_courses = []
            resume_improvements = []
            interview_questions = []
            summary = "Updated bio"
            projects = []
            experience = []
            academic_records = []

        mock_analyze.return_value = MockAnalysis()
        self.client.force_authenticate(user=self.user)
        pdf = SimpleUploadedFile(
            "cv.pdf", b"%PDF-1.4\ncontent", content_type="application/pdf"
        )

        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            res = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["candidate_name"], "Parsed Resume Name")
        self.assertEqual(res.data["full_name"], "Alice Existing")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.full_name, "Alice Existing")
        me_res = self.client.get("/api/auth/me/")
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.data["profile"]["full_name"], "Alice Existing")
        self.assertEqual(
            me_res.data["profile"]["latest_candidate_name"], "Parsed Resume Name"
        )
        self.assertEqual(
            self.profile.interview_feedbacks,
            {
                "Tell me about yourself": {
                    "answer": "Existing answer",
                    "feedback": "Existing feedback",
                }
            },
        )

    def test_health_check_is_exempt_from_throttling(self):
        self.assertEqual(HealthCheckAPIView.throttle_classes, ())
        for idx in range(65):
            res = self.client.get("/api/health/")
            self.assertEqual(
                res.status_code,
                status.HTTP_200_OK,
                f"Expected 200 on health request #{idx + 1}",
            )

    @patch("career_app.views.resumes.analyze_resume")
    @patch("career_app.tasks.run_universal_scraper.delay")
    def test_authenticated_upload_with_empty_name_preserves_student_default(
        self, _mock_delay, mock_analyze
    ):
        self.assertEqual(self.profile.full_name, "Student")

        class MockAnalysis:
            full_name = ""
            target_professions = ["Backend Engineer"]
            extracted_skills = ["Python"]
            skill_gaps = []
            recommended_courses = []
            resume_improvements = []
            interview_questions = []
            summary = "Bio"
            projects = []
            experience = []
            academic_records = []

        mock_analyze.return_value = MockAnalysis()
        self.client.force_authenticate(user=self.user)
        pdf = SimpleUploadedFile(
            "empty_name.pdf", b"%PDF-1.4\ncontent", content_type="application/pdf"
        )
        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            res = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["full_name"], "Student")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.full_name, "Student")

    @override_settings(AUTO_RETRAIN_ON_NEW_ROLE=True)
    @patch("career_app.views.resumes.retrain_role_classifier_task.delay")
    @patch("career_app.tasks.run_universal_scraper.delay")
    @patch("career_app.views.resumes.analyze_resume")
    def test_authenticated_upload_discovers_new_role_and_queues_retrain(
        self, mock_analyze, _mock_scraper, mock_retrain
    ):
        from career_app.models import CareerRole

        class MockAnalysis:
            full_name = "Satoshi Builder"
            target_professions = ["Senior Blockchain Developer"]
            extracted_skills = ["Solidity", "Web3", "JavaScript", "Git"]
            skill_gaps = []
            recommended_courses = []
            resume_improvements = []
            interview_questions = []
            summary = "Smart contract engineer"
            projects = []
            experience = []
            academic_records = []

        mock_analyze.return_value = MockAnalysis()
        self.client.force_authenticate(user=self.user)
        pdf = SimpleUploadedFile(
            "blockchain.pdf", b"%PDF-1.4\ncontent", content_type="application/pdf"
        )
        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
            self.captureOnCommitCallbacks(execute=True),
        ):
            res = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["target_role"], "Blockchain Developer")
        role = CareerRole.objects.get(title="Blockchain Developer")
        self.assertEqual(role.skills.count(), 4)
        self.assertEqual(role.questions.count(), 5)
        mock_retrain.assert_called_once()

        paths_res = self.client.get("/api/career-paths/")
        self.assertEqual(paths_res.status_code, status.HTTP_200_OK)
        self.assertIn(
            "Blockchain Developer", [item["title"] for item in paths_res.data]
        )

    @override_settings(AUTO_RETRAIN_ON_NEW_ROLE=True)
    @patch("career_app.views.resumes.retrain_role_classifier_task.delay")
    @patch("career_app.views.resumes.analyze_resume")
    def test_guest_upload_does_not_persist_new_role_or_retrain(
        self, mock_analyze, mock_retrain
    ):
        from career_app.models import CareerRole

        class MockAnalysis:
            full_name = "Guest Quantum"
            target_professions = ["Quantum Computing Engineer"]
            extracted_skills = ["Python"]
            skill_gaps = []
            recommended_courses = []
            resume_improvements = []
            interview_questions = []
            summary = "Quantum research"
            projects = []
            experience = []
            academic_records = []

        mock_analyze.return_value = MockAnalysis()
        pdf = SimpleUploadedFile(
            "quantum.pdf", b"%PDF-1.4\ncontent", content_type="application/pdf"
        )
        res = self.client.post(
            "/api/upload-resume/", {"resume": pdf}, format="multipart"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(res.data["persisted"])
        self.assertFalse(
            CareerRole.objects.filter(title="Quantum Computing Engineer").exists()
        )
        mock_retrain.assert_not_called()

    @patch("career_app.views.ai.os.getenv", return_value="   ")
    @patch("langchain_google_genai.ChatGoogleGenerativeAI")
    def test_ai_views_ignore_whitespace_google_api_key(self, mock_llm, _mock_getenv):
        from career_app.models import Opportunity

        self.client.force_authenticate(user=self.user)
        opp = Opportunity.objects.create(
            dedupe_hash="ws_key_opp",
            title="Backend Developer",
            provider="Acme",
            opportunity_type="Job",
            url="https://example.com/ws-key",
        )

        chat_res = self.client.post(
            "/api/chatbot/", {"message": "hello"}, format="json"
        )
        cl_res = self.client.post(f"/api/cover-letter/{opp.id}/", format="json")
        iv_res = self.client.post(
            "/api/interview-evaluate/",
            {"question": "Why Python?", "answer": "Clean syntax and rich ecosystem."},
            format="json",
        )

        self.assertEqual(chat_res.status_code, status.HTTP_200_OK)
        self.assertEqual(cl_res.status_code, status.HTTP_200_OK)
        self.assertEqual(iv_res.status_code, status.HTTP_200_OK)
        mock_llm.assert_not_called()
