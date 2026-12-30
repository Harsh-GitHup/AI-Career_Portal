import tempfile
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status

from career_app.models import AcademicRecord, CareerRole, ResumeAnalysis, RoleSkill
from career_app.tests.base import BaseCareerAppTestCase


class EndToEndTests(BaseCareerAppTestCase):
    """End-to-end API pipeline tests from resume upload through persistence and matching."""

    @patch("career_app.views.resumes.analyze_resume")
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
            "resume.pdf", b"%PDF-1.4\nfile_content", content_type="application/pdf"
        )

        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            response = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["full_name"], "Jane Doe")
        self.assertEqual(response.data["candidate_name"], "Jane Doe")
        self.assertTrue(response.data["persisted"])
        self.assertEqual(response.data["target_role"], "Data Scientist / ML Engineer")
        self.assertEqual(response.data["bio"], "Data-focused software professional.")
        self.assertEqual(response.data["extracted_skills"], ["Python"])
        self.assertEqual(response.data["current_skills"], ["Python"])
        self.assertEqual(len(response.data["academic_records"]), 1)
        self.assertEqual(response.data["academics"], response.data["academic_records"])
        self.assertEqual(AcademicRecord.objects.count(), 1)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.full_name, "Jane Doe")
        self.assertEqual(
            response.data["analysis_id"],
            ResumeAnalysis.objects.get(user=self.user).id,
        )
        self.assertEqual(
            ResumeAnalysis.objects.get(user=self.user).candidate_name, "Jane Doe"
        )

    @patch("career_app.views.resumes.analyze_resume")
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
        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            res = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(self.profile.academics.count(), 1)
        self.assertEqual(
            self.profile.academics.first().institution, "Manual University"
        )

    @patch("career_app.views.resumes.analyze_resume")
    @patch("career_app.tasks.run_universal_scraper.delay")
    def test_upload_resume_preserves_custom_name_and_feedback_while_recording_candidate(
        self, _mock_delay, mock_analyze
    ):
        self.profile.full_name = "Account Owner"
        self.profile.interview_feedbacks = {
            "Why Django?": {"answer": "Batteries included", "feedback": "Strong"}
        }
        self.profile.save(update_fields=["full_name", "interview_feedbacks"])

        class MockAnalysis:
            full_name = "Resume Parsed Name"
            target_professions = ["Data Scientist"]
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
            "r2.pdf", b"%PDF-1.4 content", content_type="application/pdf"
        )
        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            res = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["candidate_name"], "Resume Parsed Name")
        self.assertEqual(res.data["full_name"], "Account Owner")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.full_name, "Account Owner")
        self.assertIn("Why Django?", self.profile.interview_feedbacks)
        self.assertEqual(
            ResumeAnalysis.objects.filter(user=self.user).first().candidate_name,
            "Resume Parsed Name",
        )

    @patch("career_app.ml_pipeline.os.getenv", return_value=None)
    @patch(
        "career_app.tasks.run_universal_scraper.delay",
        side_effect=RuntimeError("Redis down"),
    )
    @patch("career_app.local_nlp.models.get_sentence_model", return_value=None)
    @patch("career_app.local_nlp.models.get_zero_shot", return_value=None)
    @patch("career_app.local_nlp.models.get_spacy", return_value=None)
    @patch("pypdf.PdfReader")
    def test_e2e_resume_upload_local_nlp_persists_profile_and_recommendations(
        self,
        mock_pdf_reader,
        _mock_spacy,
        _mock_zs,
        _mock_st,
        _mock_delay,
        _mock_getenv,
    ):
        ds_role = CareerRole.objects.create(
            title="Data Scientist / ML Engineer",
            description="Machine learning and analytics.",
        )
        for skill in ("Python", "SQL", "Pandas", "Scikit-learn"):
            RoleSkill.objects.create(role=ds_role, skill_name=skill)

        mock_page = MagicMock()
        mock_page.extract_text.return_value = (
            "SUNIKSHA\nBEN\nPATEL\n"
            "TECHNICAL\nSKILLS\nPython,\nFlask,\nSQL,\nPandas\n"
            "EDUCATION\nVIT\nBHOPAL\nUNIVERSITY\n"
            "B.Tech\nin\nComputer\nScience\n07/2021\n-\nPresent\n"
            "(Expected\ngraduation:\n07/2025)\nCumulative\nCGPA:\n8.48/10\n"
        )
        mock_pdf_reader.return_value.pages = [mock_page]

        self.client.force_authenticate(user=self.user)
        pdf = SimpleUploadedFile(
            "suniksha.pdf", b"%PDF-1.4\n%fake", content_type="application/pdf"
        )
        with (
            tempfile.TemporaryDirectory() as tmp_media,
            override_settings(MEDIA_ROOT=tmp_media),
        ):
            upload_res = self.client.post(
                "/api/upload-resume/", {"resume": pdf}, format="multipart"
            )
        self.assertEqual(upload_res.status_code, status.HTTP_200_OK)
        self.assertEqual(upload_res.data["full_name"], "Suniksha Ben Patel")
        self.assertEqual(upload_res.data["candidate_name"], "Suniksha Ben Patel")
        self.assertEqual(upload_res.data["target_role"], "Data Scientist / ML Engineer")
        self.assertIn("Python", upload_res.data["extracted_skills"])
        self.assertEqual(len(upload_res.data["academic_records"]), 1)
        self.assertEqual(
            upload_res.data["academic_records"][0]["graduation_year"], 2025
        )

        # Verify downstream APIs reflect updated profile immediately
        paths_res = self.client.get("/api/career-paths/")
        self.assertEqual(paths_res.status_code, status.HTTP_200_OK)
        self.assertEqual(paths_res.data[0]["title"], "Data Scientist / ML Engineer")
        self.assertEqual(paths_res.data[0]["match_score"], 75)

        rec_res = self.client.get("/api/recommendations/")
        self.assertEqual(rec_res.status_code, status.HTTP_200_OK)
        self.assertIn("opportunities", rec_res.data)
