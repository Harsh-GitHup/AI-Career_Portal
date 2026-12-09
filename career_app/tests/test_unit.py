import tempfile
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from career_app.adapters.universal_scraper import _is_relevant_scraped_result
from career_app.local_nlp import LocalNLPResumeParser
from career_app.local_nlp_trainer import (
    clear_role_classifier_cache,
    train_and_save_role_classifier,
)
from career_app.ml_pipeline import _analyze_resume_locally, _is_word_per_line_text
from career_app.models import CareerRole, RoleSkill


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
        with patch("career_app.local_nlp.get_sentence_model", return_value=None):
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
