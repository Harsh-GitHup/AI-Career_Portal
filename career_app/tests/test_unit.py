import asyncio
import base64
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache.backends.redis import RedisCache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from redis.exceptions import TimeoutError as RedisTimeoutError

import career_app.local_nlp.models as nlp_models
import core_project.cache as resilient_cache_module
from career_app.adapters.universal_scraper import (
    UniversalScraperAdapter,
    _is_relevant_scraped_result,
    _truncate_title,
)
from career_app.local_nlp import LocalNLPResumeParser, normalize_discovered_role
from career_app.local_nlp_trainer import (
    build_training_dataset,
    clear_role_classifier_cache,
    register_discovered_role,
    train_and_save_role_classifier,
)
from career_app.matching import sync_matches_for_role, sync_profile_matches
from career_app.ml_pipeline import (
    _analyze_resume_locally,
    _is_word_per_line_text,
    calculate_opportunity_relevance,
)
from career_app.models import (
    CareerRole,
    CourseRecommendation,
    InterviewQuestion,
    Opportunity,
    OpportunitySkill,
    ProfileMatch,
    RoleSkill,
    StudentProfile,
)
from career_app.tasks import nightly_refresh_all_profiles, run_universal_scraper


class UnitTests(TestCase):
    """Fast unit tests for Celery fail-fast config, scraper guards, and local NLP parsing."""

    def test_celery_publish_configured_to_fail_fast_when_redis_down(self):
        self.assertFalse(settings.CELERY_TASK_PUBLISH_RETRY)
        self.assertEqual(settings.CELERY_BROKER_TRANSPORT_OPTIONS.get("max_retries"), 0)
        self.assertEqual(
            settings.CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS.get(
                "retry_policy", {}
            ).get("max_retries"),
            0,
        )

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
            patch("career_app.local_nlp.models.get_sentence_model", return_value=None),
            patch("career_app.local_nlp.models.get_zero_shot", return_value=None),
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
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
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

    def test_db_trained_role_classifier_and_multiformat_resume_parsing(self):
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
            self.assertGreaterEqual(summary["total_samples"], 10)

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
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
            p1 = LocalNLPResumeParser(two_col)
            self.assertEqual(p1.extract_name(), "Aarav Sharma")
            self.assertEqual(
                p1.determine_roles(p1.extract_skills())[0], "Backend Developer"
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
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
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
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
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
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
            p4 = LocalNLPResumeParser(analyst_txt)
            self.assertEqual(p4.extract_name(), "Neha Gupta")
            roles4 = p4.determine_roles(p4.extract_skills())
            self.assertEqual(roles4[0], "Data Analyst")
            acad4 = p4.extract_academic_records()
            self.assertAlmostEqual(acad4[0]["cgpa"], 8.4, places=2)
            self.assertEqual(acad4[0]["graduation_year"], 2024)

        # 5. Customer Support / Non-Tech with Communication + Project Management must NOT misclassify as Mechanical
        nontech_txt = (
            "Kabir Jain\nCustomer Support Associate\n"
            "KEY SKILLS\nCustomer Support, Query Resolution, Communication, CRM Tools, Project Management, Microsoft Excel\n"
        )
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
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
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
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

    def test_word_per_line_pdf_and_numeric_mm_yyyy_resume_parsing(self):
        word_per_line = (
            "SUNIKSHA\nBEN\nPATEL\n+91\n7320098876\n|\nsuniksha@example.com\n"
            "EDUCATION\nVIT\nBHOPAL\nUNIVERSITY\nBhopal,\nMadhya\nPradesh\n"
            "B.Tech\nin\nComputer\nScience\n&\nEngineering\n"
            "07/2021\n-\nPresent\n(Expected\ngraduation:\n07/2025)\n"
            "Cumulative\nCGPA:\n8.48/10\n"
            "WORK\nEXPERIENCE\nCODESOFT,\nVirtual\n11/2023\nData\nScience\nIntern\n"
            "●\nConstructed\ntwo\nmachine\nlearning\nmodels\nwith\nPython.\n"
            "UNIVERSITY\nPROJECTS\n"
            "RESTAURANT\nRECOMMENDATION\nSYSTEM\n-\nDATA\nSCIENCE\n09/2023\n-\n02/2024\n"
            "Flask\nDeveloper\n●\nBuilt\nRecommender\nusing\nFlask,\nMatplotlib,\nSeaborn.\n"
            "ACTIVITIES\nDATA\nSCIENCE\nCLUB\n●\nParticipated\nin\nhackathons.\n"
            "TECHNICAL\nSKILLS\n●\nPython,\nFlask,\nSQL,\nPHP,\nGit,\nExcel\n"
        )
        self.assertTrue(_is_word_per_line_text(word_per_line))
        with patch("career_app.local_nlp.models.get_sentence_model", return_value=None):
            parser = LocalNLPResumeParser(word_per_line)
            self.assertEqual(parser.extract_name(), "Suniksha Ben Patel")
            skills = parser.extract_skills()
            self.assertIn("PHP", skills)
            self.assertIn("Flask", skills)
            self.assertIn("Python", skills)
            acad = parser.extract_academic_records()
            self.assertEqual(len(acad), 1)
            self.assertEqual(acad[0]["graduation_year"], 2025)
            self.assertAlmostEqual(acad[0]["cgpa"], 8.48, places=2)
            self.assertEqual(
                acad[0]["degree"], "B.Tech in Computer Science & Engineering"
            )
            projects = parser.extract_projects()
            self.assertEqual(len(projects), 1)
            self.assertEqual(
                projects[0]["title"], "RESTAURANT RECOMMENDATION SYSTEM - DATA SCIENCE"
            )
            self.assertEqual(projects[0]["duration"], "09/2023 - 02/2024")
            exps = parser.extract_experience()
            self.assertEqual(len(exps), 1)
            self.assertEqual(exps[0]["title"], "CODESOFT, Virtual")

    @override_settings(ENABLE_HEAVY_LOCAL_NLP=False)
    def test_heavy_local_nlp_loaders_return_none_without_importing_when_disabled(self):
        real_import = __import__
        blocked = {"spacy", "transformers", "sentence_transformers"}

        def guarded_import(name, *args, **kwargs):
            root = name.split(".", 1)[0]
            if root in blocked:
                raise AssertionError(f"Unexpected heavy NLP import: {name}")
            return real_import(name, *args, **kwargs)

        with (
            patch.object(nlp_models, "_nlp", None),
            patch.object(nlp_models, "_sentence_model", None),
            patch.object(nlp_models, "_zero_shot", None),
            patch("builtins.__import__", side_effect=guarded_import),
        ):
            self.assertIsNone(nlp_models.get_spacy())
            self.assertIsNone(nlp_models.get_sentence_model())
            self.assertIsNone(nlp_models.get_zero_shot())

    def test_sync_profile_matches_bulk_upserts_and_preserves_user_fields(self):
        user = User.objects.create_user(username="matcher", password="strongpassword!")
        profile = StudentProfile.objects.create(
            user=user,
            target_role="Backend Engineer",
            current_skills=["Python", "Django"],
        )

        matched_opp = Opportunity.objects.create(
            dedupe_hash="sync_matched",
            title="Backend Engineer",
            provider="Acme",
            opportunity_type="Job",
            url="https://example.com/matched",
        )
        OpportunitySkill.objects.create(opportunity=matched_opp, skill_name="Python")
        OpportunitySkill.objects.create(opportunity=matched_opp, skill_name="Django")

        ProfileMatch.objects.create(
            profile=profile,
            opportunity=matched_opp,
            relevance_score=10.0,
            matching_skills=[],
            reasoning="Old reasoning",
            is_bookmarked=True,
            cover_letter="Saved cover letter",
        )

        scheme_opp = Opportunity.objects.create(
            dedupe_hash="sync_scheme",
            title="State Youth Grant",
            provider="Gov",
            opportunity_type="Scheme",
            url="https://example.com/scheme",
        )
        OpportunitySkill.objects.create(opportunity=scheme_opp, skill_name="Welding")

        low_opp = Opportunity.objects.create(
            dedupe_hash="sync_low",
            title="Unrelated Role",
            provider="Other",
            opportunity_type="Job",
            url="https://example.com/low",
        )
        OpportunitySkill.objects.create(opportunity=low_opp, skill_name="COBOL")

        inactive_opp = Opportunity.objects.create(
            dedupe_hash="sync_inactive",
            title="Inactive Backend Role",
            provider="Old",
            opportunity_type="Job",
            is_active=False,
            url="https://example.com/inactive",
        )
        OpportunitySkill.objects.create(opportunity=inactive_opp, skill_name="Python")

        persisted = sync_profile_matches(profile)
        self.assertEqual(persisted, 2)

        updated_match = ProfileMatch.objects.get(
            profile=profile, opportunity=matched_opp
        )
        self.assertEqual(updated_match.relevance_score, 100.0)
        self.assertCountEqual(updated_match.matching_skills, ["Python", "Django"])
        self.assertIn("Matched 2 of 2", updated_match.reasoning)
        self.assertTrue(updated_match.is_bookmarked)
        self.assertEqual(updated_match.cover_letter, "Saved cover letter")

        self.assertTrue(
            ProfileMatch.objects.filter(
                profile=profile, opportunity=scheme_opp
            ).exists()
        )
        self.assertFalse(
            ProfileMatch.objects.filter(profile=profile, opportunity=low_opp).exists()
        )
        self.assertFalse(
            ProfileMatch.objects.filter(
                profile=profile, opportunity=inactive_opp
            ).exists()
        )

    @patch("career_app.tasks.run_universal_scraper.delay")
    def test_nightly_refresh_deduplicates_roles_and_skips_guests(self, mock_delay):
        u1 = User.objects.create_user(username="u1", password="strongpassword!")
        u2 = User.objects.create_user(username="u2", password="strongpassword!")
        u3 = User.objects.create_user(username="u3", password="strongpassword!")

        p1 = StudentProfile.objects.create(user=u1, target_role="Data Scientist")
        StudentProfile.objects.create(user=u2, target_role="  data scientist  ")
        p3 = StudentProfile.objects.create(user=u3, target_role="Backend Engineer")
        StudentProfile.objects.create(user=None, target_role="ML Engineer")
        u4 = User.objects.create_user(username="u4", password="strongpassword!")
        StudentProfile.objects.create(user=u4, target_role="   ")

        nightly_refresh_all_profiles()

        self.assertEqual(mock_delay.call_count, 2)
        mock_delay.assert_any_call(p1.id, sync_role_peers=True)
        mock_delay.assert_any_call(p3.id, sync_role_peers=True)

    @patch("career_app.tasks.calculate_matches_for_profile.delay")
    @patch("career_app.adapters.universal_scraper.UniversalScraperAdapter.fetch_all")
    def test_run_universal_scraper_uses_sync_matches_for_role(
        self, mock_fetch_all, mock_calc_delay
    ):
        mock_fetch_all.return_value = []
        u1 = User.objects.create_user(username="role_u1", password="strongpassword!")
        u2 = User.objects.create_user(username="role_u2", password="strongpassword!")
        u3 = User.objects.create_user(username="role_u3", password="strongpassword!")

        p1 = StudentProfile.objects.create(
            user=u1, target_role="Data Scientist", current_skills=["Python"]
        )
        p2 = StudentProfile.objects.create(
            user=u2, target_role="  data scientist  ", current_skills=["Python"]
        )
        other = StudentProfile.objects.create(
            user=u3, target_role="Backend Engineer", current_skills=["Python"]
        )
        guest = StudentProfile.objects.create(
            user=None, target_role="Data Scientist", current_skills=["Python"]
        )

        opp = Opportunity.objects.create(
            dedupe_hash="role_sync_opp",
            title="Data Scientist Role",
            provider="Acme",
            opportunity_type="Job",
            url="https://example.com/ds",
        )
        OpportunitySkill.objects.create(opportunity=opp, skill_name="Python")

        with patch(
            "career_app.tasks.sync_matches_for_role",
            wraps=sync_matches_for_role,
        ) as mock_sync_role:
            run_universal_scraper.run(p1.id, sync_role_peers=True)

        mock_calc_delay.assert_called_once_with(p1.id)
        mock_sync_role.assert_called_once_with(
            "Data Scientist", exclude_profile_id=p1.id
        )
        self.assertTrue(
            ProfileMatch.objects.filter(profile=p2, opportunity=opp).exists()
        )
        self.assertFalse(
            ProfileMatch.objects.filter(profile=p1, opportunity=opp).exists()
        )
        self.assertFalse(
            ProfileMatch.objects.filter(profile=other, opportunity=opp).exists()
        )
        self.assertFalse(
            ProfileMatch.objects.filter(profile=guest, opportunity=opp).exists()
        )

    def test_universal_scraper_normalization_guards_and_warnings(self):
        adapter = UniversalScraperAdapter()

        # URL hash normalization
        self.assertEqual(
            adapter._compute_hash("  HTTPS://Example.COM/jobs/python/?ref=1#top  "),
            adapter._compute_hash("https://example.com/jobs/python?ref=1#top"),
        )
        self.assertNotEqual(
            adapter._compute_hash("https://example.com/jobs/python?ref=1"),
            adapter._compute_hash("https://example.com/jobs/python?ref=2"),
        )

        # Word-boundary truncation
        long_title = (
            "Senior Distributed Systems Software Engineer Building Reliable "
            "Cloud Native Backend Services Worldwide"
        )
        truncated = _truncate_title(long_title, limit=40)
        self.assertLessEqual(len(truncated), 40)
        self.assertFalse(truncated.endswith("Engi"))
        self.assertTrue(
            long_title.startswith(truncated),
            f"Expected word-boundary prefix, got {truncated!r}",
        )

        # Internshala href handling (missing, relative, absolute) and non-200 warning
        internshala_html = """
        <div class="individual_internship">
          <h2 class="job-internship-name">No Link Role</h2>
          <p class="company-name">Alpha Co</p>
        </div>
        <div class="individual_internship">
          <h2 class="job-internship-name"><a href="/internship/detail/py">Rel Link Role</a></h2>
          <p class="company-name">Beta Co</p>
        </div>
        <div class="individual_internship">
          <h2 class="job-internship-name"><a href="https://internshala.com/abs/py">Abs Link Role</a></h2>
          <p class="company-name">Gamma Co</p>
        </div>
        """
        mock_client = AsyncMock()
        mock_client.get.return_value = httpx.Response(200, text=internshala_html)
        items = asyncio.run(
            adapter.scrape_internshala("python dev", client=mock_client)
        )
        self.assertEqual(len(items), 3)
        self.assertEqual(
            items[0]["url"],
            "https://internshala.com/internships/keywords-python-dev/",
        )
        self.assertEqual(
            items[1]["url"], "https://internshala.com/internship/detail/py"
        )
        self.assertEqual(items[2]["url"], "https://internshala.com/abs/py")

        mock_client.get.return_value = httpx.Response(429, text="Too Many Requests")
        with self.assertLogs(
            "career_app.adapters.universal_scraper", level="WARNING"
        ) as logs:
            empty_internshala = asyncio.run(
                adapter.scrape_internshala("python", client=mock_client)
            )
        self.assertEqual(empty_internshala, [])
        self.assertTrue(any("429" in msg for msg in logs.output))

        # Adzuna skips empty redirect_url and empty title
        adzuna_payload = {
            "results": [
                {"title": "Missing URL", "redirect_url": "", "description": "skip"},
                {
                    "title": "   ",
                    "redirect_url": "https://example.com/no-title",
                    "description": "skip",
                },
                {
                    "title": "Valid Python Role",
                    "redirect_url": "https://example.com/valid-job",
                    "description": "Great role",
                    "company": {"display_name": "Acme"},
                    "location": {"display_name": "Bengaluru"},
                },
            ]
        }
        mock_client.get.return_value = httpx.Response(200, json=adzuna_payload)
        with patch.dict(
            "os.environ", {"ADZUNA_APP_ID": "id", "ADZUNA_APP_KEY": "key"}, clear=False
        ):
            adzuna_items = asyncio.run(
                adapter.fetch_adzuna_jobs("python", client=mock_client)
            )
        self.assertEqual(len(adzuna_items), 1)
        self.assertEqual(adzuna_items[0]["title"], "Valid Python Role")
        self.assertEqual(adzuna_items[0]["description"], "Great role")

        # YouTube unescapes HTML entities BEFORE slicing [:200]
        raw_desc = ("a" * 195) + "&amp;xyz123456"
        yt_payload = {
            "items": [
                {
                    "id": {"videoId": "vid123"},
                    "snippet": {
                        "title": "Python &amp; Django",
                        "channelTitle": "Code &amp; Coffee",
                        "description": raw_desc,
                    },
                }
            ]
        }
        mock_client.get.return_value = httpx.Response(200, json=yt_payload)
        with patch.dict("os.environ", {"YOUTUBE_API_KEY": "yt-key"}, clear=False):
            yt_items = asyncio.run(
                adapter.fetch_youtube_tutorials("python", client=mock_client)
            )
        self.assertEqual(len(yt_items), 1)
        self.assertEqual(yt_items[0]["title"], "Python & Django")
        self.assertEqual(yt_items[0]["provider"], "YouTube - Code & Coffee")
        self.assertEqual(yt_items[0]["description"], ("a" * 195) + "&xyz1...")

        # Bing Base64 URL decoding + word-boundary title truncation + non-200 warning
        target_url = "https://unstop.com/jobs/senior-python-engineer"
        encoded = "a1" + base64.urlsafe_b64encode(target_url.encode("utf-8")).decode(
            "utf-8"
        ).rstrip("=")
        long_bing_title = (
            "Senior Python Backend Software Engineer Building Scalable "
            "Distributed Cloud Platform Microservices Today"
        )
        bing_html = f"""
        <ul>
          <li class="b_algo">
            <h2><a href="https://www.bing.com/ck/a?u={encoded}">{long_bing_title}</a></h2>
            <div class="b_caption">Awesome engineering role.</div>
          </li>
        </ul>
        """
        mock_client.get.return_value = httpx.Response(200, text=bing_html)
        bing_items = asyncio.run(
            adapter.scrape_google_dorks(
                "python", "unstop.com", "Unstop", "job", client=mock_client
            )
        )
        self.assertEqual(len(bing_items), 1)
        self.assertEqual(bing_items[0]["url"], target_url)
        self.assertEqual(bing_items[0]["opportunity_type"], "Job")
        self.assertLessEqual(len(bing_items[0]["title"]), 100)
        self.assertTrue(long_bing_title.startswith(bing_items[0]["title"]))
        self.assertFalse(bing_items[0]["title"].endswith("Micro"))

        mock_client.get.return_value = httpx.Response(503, text="Service Unavailable")
        with self.assertLogs(
            "career_app.adapters.universal_scraper", level="WARNING"
        ) as bing_logs:
            empty_bing = asyncio.run(
                adapter.scrape_google_dorks(
                    "python", "unstop.com", "Unstop", "job", client=mock_client
                )
            )
        self.assertEqual(empty_bing, [])
        self.assertTrue(any("503" in msg for msg in bing_logs.output))

    def test_seed_db_is_idempotent_and_rejects_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_file = Path(tmp_dir) / "does_not_exist.json"
            with self.assertRaises(CommandError):
                call_command("seed_db", file=str(missing_file))

            seed_file = Path(tmp_dir) / "seed.json"
            seed_data = [
                {
                    "target_role": "QA Engineer",
                    "mandatory_skills": ["Pytest", "Playwright"],
                    "recommended_courses": [
                        {
                            "skill_name": "Pytest",
                            "course_name": "Pytest Fundamentals",
                            "provider": "SWAYAM",
                            "url": "",
                        }
                    ],
                    "interview_questions": ["How do you design regression suites?"],
                }
            ]
            seed_file.write_text(json.dumps(seed_data), encoding="utf-8")

            call_command("seed_db", file=str(seed_file), stdout=io.StringIO())
            first_counts = (
                CareerRole.objects.count(),
                RoleSkill.objects.count(),
                CourseRecommendation.objects.count(),
                InterviewQuestion.objects.count(),
            )
            call_command("seed_db", file=str(seed_file), stdout=io.StringIO())
            second_counts = (
                CareerRole.objects.count(),
                RoleSkill.objects.count(),
                CourseRecommendation.objects.count(),
                InterviewQuestion.objects.count(),
            )

            self.assertEqual(first_counts, (1, 2, 1, 1))
            self.assertEqual(second_counts, first_counts)

    def test_calculate_opportunity_relevance_uses_prefetched_skills_zero_queries(self):
        opp = Opportunity.objects.create(
            dedupe_hash="prefetch_opp_1",
            title="Python Backend Developer",
            provider="TechCorp",
            opportunity_type="Job",
            url="https://example.com/prefetch",
            description="Build Django APIs",
        )
        OpportunitySkill.objects.create(opportunity=opp, skill_name="Python")
        OpportunitySkill.objects.create(opportunity=opp, skill_name="Django")

        prefetched_opp = Opportunity.objects.prefetch_related("required_skills").get(
            pk=opp.pk
        )
        with self.assertNumQueries(0):
            score, matches, reasoning = calculate_opportunity_relevance(
                candidate_skills=["Python", "Django"],
                target_role="Backend Developer",
                opportunity=prefetched_opp,
            )

        self.assertEqual(score, 100.0)
        self.assertCountEqual(matches, ["Python", "Django"])
        self.assertIn("Python", reasoning)

    def test_resilient_redis_cache_falls_back_to_locmem_and_honors_cooldown(self):
        backend = resilient_cache_module.ResilientRedisCache(
            "redis://127.0.0.1:1/0",
            {"OPTIONS": {"fallback_location": "test-resilient-redis-fallback"}},
        )
        backend._fallback.clear()
        with (
            patch.object(resilient_cache_module, "_last_warn_time", None),
            patch.object(
                RedisCache, "set", side_effect=RedisTimeoutError("unreachable")
            ) as mock_set,
            patch.object(
                RedisCache, "get", side_effect=RedisTimeoutError("should skip")
            ) as mock_get,
            self.assertLogs("core_project.cache", level="WARNING") as logs,
        ):
            backend.set("throttle_key", "cached_value", timeout=60)
            self.assertEqual(backend.get("throttle_key"), "cached_value")
            backend.set("other_key", 123, timeout=60)
            self.assertEqual(backend.get("other_key"), 123)

        self.assertEqual(mock_set.call_count, 1)
        mock_get.assert_not_called()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("TimeoutError", logs.output[0])

    def test_redis_prefix_applies_to_cache_and_celery_broker(self):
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
                        "REDIS_URL": "redis://127.0.0.1:6379/0",
                        "REDIS_PREFIX": "django:",
                    },
                    clear=False,
                ),
                patch.object(sys, "argv", ["manage.py", "runserver"]),
            ):
                reloaded = importlib.reload(settings_module)
                self.assertEqual(reloaded.CACHES["default"]["KEY_PREFIX"], "django")
                self.assertEqual(
                    reloaded.CELERY_BROKER_TRANSPORT_OPTIONS["global_keyprefix"],
                    "django:",
                )

            with (
                patch("dotenv.load_dotenv"),
                patch.dict(
                    os.environ,
                    {
                        "DEBUG": "True",
                        "REDIS_URL": "redis://127.0.0.1:6379/0",
                        "REDIS_PREFIX": "  ",
                    },
                    clear=False,
                ),
                patch.object(sys, "argv", ["manage.py", "runserver"]),
            ):
                reloaded = importlib.reload(settings_module)
                self.assertEqual(reloaded.CACHES["default"]["KEY_PREFIX"], "")
                self.assertNotIn(
                    "global_keyprefix", reloaded.CELERY_BROKER_TRANSPORT_OPTIONS
                )
        finally:
            importlib.reload(settings_module)

    def test_role_discovery_normalization_deduplication_and_noise_rejection(self):
        existing = ["Frontend Developer", "Full Stack Web Developer"]
        self.assertEqual(
            normalize_discovered_role("Front-End Developer", existing_titles=existing),
            "Frontend Developer",
        )
        self.assertEqual(
            normalize_discovered_role("React.js Developer", existing_titles=existing),
            "Frontend Developer",
        )
        self.assertEqual(
            normalize_discovered_role(
                "Senior Blockchain Developer", existing_titles=existing
            ),
            "Blockchain Developer",
        )
        self.assertEqual(
            normalize_discovered_role(
                "Seeking a Game Developer role", existing_titles=existing
            ),
            "Game Developer",
        )
        for noisy in (
            "",
            "Summary",
            "Resume",
            "B.Tech Computer Science",
            "John Doe",
            "Harsh Kesharwani",
            "Email harsh@example.com",
            "https://github.com/user/repo",
            "Passionate learner building things every single day",
            "Customer Support Associate",
        ):
            self.assertIsNone(
                normalize_discovered_role(noisy, existing_titles=existing),
                f"Expected noise title {noisy!r} to be rejected",
            )

    def test_register_discovered_role_and_training_dataset_includes_resume_analyses(
        self,
    ):
        from career_app.models import ResumeAnalysis

        title, created = register_discovered_role(
            "Senior Blockchain Developer",
            [
                "Solidity",
                "Web3",
                "JavaScript",
                "TypeScript",
                "Git",
                "Docker",
                "solidity",
                "Extra Skill Ignored",
            ],
        )
        self.assertTrue(created)
        self.assertEqual(title, "Blockchain Developer")
        role = CareerRole.objects.get(title="Blockchain Developer")
        self.assertEqual(role.skills.count(), 6)
        self.assertEqual(role.questions.count(), 5)

        title2, created2 = register_discovered_role(
            "blockchain developer", ["Solidity"]
        )
        self.assertFalse(created2)
        self.assertEqual(title2, "Blockchain Developer")

        user = User.objects.create_user(
            username="trainer_u", password="strongpassword!"
        )
        CareerRole.objects.create(title="Frontend Developer")
        ResumeAnalysis.objects.create(
            user=user,
            candidate_name="Secret PII Name",
            target_role="Blockchain Developer",
            current_skills=["Solidity", "Web3", "JavaScript"],
            projects=[{"title": "DeFi Vault"}],
            experience=[],
        )
        ResumeAnalysis.objects.create(
            user=user,
            candidate_name="Should Skip",
            target_role="Junior Analyst",
            current_skills=["Excel"],
        )

        texts, labels, _weights, sources = build_training_dataset()
        self.assertEqual(sources["resume_analyses"], 1)
        self.assertIn("Blockchain Developer", labels)
        joined = "\n".join(texts)
        self.assertIn("DeFi Vault", joined)
        self.assertNotIn("Secret PII Name", joined)

        with tempfile.TemporaryDirectory() as tmp_dir:
            artifact_path = Path(tmp_dir) / "role_classifier.joblib"
            summary = train_and_save_role_classifier(output_path=artifact_path)
            self.assertTrue(artifact_path.exists())
            self.assertIn("Blockchain Developer", summary["class_counts"])

    def test_frontend_developer_resume_ranks_frontend_first_with_no_backend_gaps(self):
        fe = CareerRole.objects.create(title="Frontend Developer")
        for s in ("HTML5", "CSS3", "JavaScript", "TypeScript", "React", "Git"):
            RoleSkill.objects.create(role=fe, skill_name=s)
        fs = CareerRole.objects.create(title="Full Stack Web Developer")
        for s in ("Python", "Django", "Angular", "MySQL", "Git", "REST APIs"):
            RoleSkill.objects.create(role=fs, skill_name=s)

        fe_text = (
            "HARSH KESHARWANI\nFrontend Developer\n"
            "SUMMARY\nCreative Computer Science graduate specializing in React.js, Angular, Tailwind, and TypeScript.\n"
            "SKILLS\nHTML5, CSS3, SCSS, JavaScript, TypeScript, React.js, Angular, Bootstrap, Tailwind, Vite, Git, Vercel\n"
        )
        with (
            patch("career_app.local_nlp.models.get_spacy", return_value=None),
            patch("career_app.local_nlp.models.get_sentence_model", return_value=None),
            patch("career_app.local_nlp.models.get_zero_shot", return_value=None),
        ):
            analysis = _analyze_resume_locally(fe_text)
        self.assertEqual(analysis.full_name, "Harsh Kesharwani")
        self.assertEqual(analysis.target_professions[0], "Frontend Developer")
        self.assertEqual(analysis.skill_gaps, [])

    def test_extract_name_rejects_tech_tokens_and_academics_strips_trailing_year(self):
        with patch("career_app.local_nlp.models.get_spacy", return_value=None):
            parser = LocalNLPResumeParser(
                "Frontend Developer\nTailwind CSS\nSolidity Web3\n"
                "EDUCATION\nB.Tech Computer Science, Chain University, 2023, 8.9 CGPA\n"
            )
            self.assertEqual(parser.extract_name(), "Student")
            academics = parser.extract_academic_records()
            self.assertEqual(len(academics), 1)
            self.assertEqual(academics[0]["institution"], "Chain University")
            self.assertEqual(academics[0]["graduation_year"], 2023)
            self.assertAlmostEqual(academics[0]["cgpa"], 8.9, places=2)

    def test_generate_interview_qs_uses_role_fallbacks_for_new_role(self):
        other_role = CareerRole.objects.create(title="Data Scientist / ML Engineer")
        for idx in range(5):
            InterviewQuestion.objects.create(
                role=other_role, question_text=f"Unrelated DS question {idx}?"
            )
        with patch("career_app.local_nlp.models.get_spacy", return_value=None):
            parser = LocalNLPResumeParser("Blockchain Developer\nSkills: Solidity")
            questions = parser.generate_interview_qs("Blockchain Developer")
        self.assertEqual(len(questions), 5)
        self.assertTrue(
            any("Blockchain Developer" in q for q in questions),
            f"Expected role-tailored fallback questions, got {questions!r}",
        )
        self.assertFalse(any("Unrelated DS question" in q for q in questions))

    @patch("career_app.ml_pipeline._extract_raw_pdf_text", return_value="Python SQL")
    @patch("career_app.ml_pipeline.os.getenv", return_value="   ")
    @patch("langchain_google_genai.ChatGoogleGenerativeAI")
    def test_analyze_resume_ignores_whitespace_google_api_key(
        self, mock_llm, _mock_getenv, _mock_extract
    ):
        from career_app.ml_pipeline import analyze_resume

        with (
            patch("career_app.local_nlp.models.get_spacy", return_value=None),
            patch("career_app.local_nlp.models.get_sentence_model", return_value=None),
            patch("career_app.local_nlp.models.get_zero_shot", return_value=None),
        ):
            result = analyze_resume(b"%PDF-1.4\ntest")
        mock_llm.assert_not_called()
        self.assertIn("Python", result.extracted_skills)
