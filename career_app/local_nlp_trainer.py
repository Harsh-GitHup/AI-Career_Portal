"""Train and serve a local scikit-learn role classifier built from database records."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

import joblib

logger = logging.getLogger(__name__)

MODEL_ARTIFACT_PATH = (
    Path(__file__).resolve().parent / "ml_models" / "role_classifier.joblib"
)

_ROLE_TAG_TO_CANONICAL: dict[str, str] = {
    "full stack web developer": "Full Stack Web Developer",
    "full stack python developer": "Full Stack Web Developer",
    "frontend developer": "Full Stack Web Developer",
    "front-end developer": "Full Stack Web Developer",
    "backend developer": "Full Stack Web Developer",
    "back-end developer": "Full Stack Web Developer",
    "web developer": "Full Stack Web Developer",
    "python developer": "Full Stack Web Developer",
    "software engineer": "Full Stack Web Developer",
    ".net developer": "Full Stack Web Developer",
    ".net full stack developer": "Full Stack Web Developer",
    "data scientist / ml engineer": "Data Scientist / ML Engineer",
    "data scientist": "Data Scientist / ML Engineer",
    "ml engineer": "Data Scientist / ML Engineer",
    "data analyst": "Data Scientist / ML Engineer",
    "human resources (hr) executive": "Human Resources (HR) Executive",
    "hr executive": "Human Resources (HR) Executive",
    "mechanical design engineer": "Mechanical Design Engineer",
    "ui/ux designer": "UI/UX Designer",
}

_NOISY_OPPORTUNITY_TITLE_RE = re.compile(
    r"national internship portal|browse internships|aicte free courses|"
    r"making india|software download|about youtube|coursera.*online course|"
    r"best free courses",
    re.IGNORECASE,
)

_SOFT_TECH_EVIDENCE_RE = re.compile(
    r"\b(?:python|django|flask|fastapi|react|angular|vue|next\.?js|node\.?js|"
    r"javascript|typescript|c#|asp\.net|\.net|java|golang|sql|mysql|postgres|"
    r"mongodb|redis|docker|kubernetes|rest\s*api|backend|frontend|full[\s\-]*stack|"
    r"web\s+developer|software\s+(?:developer|engineer)|microservice)\b",
    re.IGNORECASE,
)

_NON_TECH_SPAM_TITLE_RE = re.compile(
    r"\b(?:fundraising|field\s+sales|content\s+writing|social\s+media\s+marketing|"
    r"telecalling|data\s+entry)\b",
    re.IGNORECASE,
)

# Balanced stack prototypes anchored to canonical DB CareerRoles so diverse resume
# stacks (.NET, React/Angular, Python Backend, Data Analyst/BI, CAD, UX, Support)
# generalize cleanly even when individual stack keywords aren't in RoleSkill.
_DOMAIN_STACK_PROTOTYPES: dict[str, list[str]] = {
    "Full Stack Web Developer": [
        (
            "Full Stack Web Developer Python Django Flask FastAPI Celery Redis MySQL "
            "PostgreSQL MongoDB SQLite REST APIs Docker Kubernetes Git React Angular "
            "TypeScript JavaScript HTML5 CSS3 Tailwind CSS Bootstrap Next.js Node.js "
            "JWT OAuth2 WebSockets Socket.IO"
        ),
        (
            ".NET Full Stack Developer C# ASP.NET Core ASP.NET MVC Web API ADO.NET "
            "Entity Framework LINQ Microsoft SQL Server Stored Procedures Razor Pages "
            "AJAX jQuery JavaScript HTML5 CSS3 Bootstrap Firebase Microservices Azure "
            "Swagger Postman RESTful API Dependency Injection SOLID"
        ),
        (
            "Backend Developer Software Engineer API architecture database modeling "
            "microservices cloud deployment Railway Render Vercel GitHub Actions CI/CD "
            "automation scripts File Organizer Voice Assistant CRM web portal"
        ),
        (
            "Frontend Developer UI engineer Angular React TypeScript JavaScript SCSS "
            "Tailwind CSS Bootstrap Vite responsive web design state management "
            "OpenWeatherMap API collaborative Kanban workspace dashboard"
        ),
    ],
    "Data Scientist / ML Engineer": [
        (
            "Data Scientist Machine Learning Engineer Python NumPy Pandas Scikit-learn "
            "TensorFlow PyTorch Keras Deep Learning NLP Statistics Exploratory Data "
            "Analysis EDA feature engineering predictive modeling cross-validation"
        ),
        (
            "Data Analyst Business Intelligence SQL Excel Power BI Tableau Matplotlib "
            "Seaborn Data Visualization dashboards KPI reporting Deloitte Data Analytics "
            "data cleaning statistical analysis regression classification clustering"
        ),
        (
            "ML.NET prediction service campus placement prediction IBM Hack Challenge "
            "salary analysis Google Play Store dataset correlation insights model accuracy"
        ),
    ],
    "Human Resources (HR) Executive": [
        (
            "Human Resources HR Executive Talent Acquisition Recruitment Onboarding "
            "Employee Relations Payroll Management Performance Appraisal Labour Laws "
            "HRIS Conflict Resolution Employee Engagement HR Policy Compliance"
        ),
        (
            "Customer Support Representative Client Handling Query Resolution Voice and "
            "Non-Voice Support De-escalation Empathy Patience Communication CRM Tools "
            "Rotational Shifts Non-Tech Operations Stakeholder Coordination Soft Skills"
        ),
    ],
    "Mechanical Design Engineer": [
        (
            "Mechanical Design Engineer AutoCAD SolidWorks CATIA Creo ANSYS FEA CFD "
            "Thermodynamics Fluid Mechanics Heat Transfer Manufacturing Processes GD&T "
            "3D CAD Modeling sheet metal injection molding HVAC pressure vessel"
        ),
    ],
    "UI/UX Designer": [
        (
            "UI UX Designer Figma Adobe XD Sketch InVision Wireframing Prototyping "
            "User Research Personas User Flows Usability Testing Design Systems "
            "Interaction Design Information Architecture Accessibility WCAG Typography"
        ),
    ],
}

_MODEL_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, Any] | None = None
_MODEL_LOAD_ATTEMPTED = False


def clear_role_classifier_cache() -> None:
    """Clear the cached in-process role classifier so freshly trained artifacts reload."""
    global _MODEL_CACHE, _MODEL_LOAD_ATTEMPTED
    with _MODEL_LOCK:
        _MODEL_CACHE = None
        _MODEL_LOAD_ATTEMPTED = False


def build_training_dataset() -> tuple[
    list[str], list[str], list[float], dict[str, int]
]:
    """Assemble labeled training documents from db.sqlite3 plus domain prototypes."""
    from career_app.models import (
        CareerRole,
        CourseRecommendation,
        Opportunity,
    )

    roles = list(CareerRole.objects.prefetch_related("skills", "questions").all())
    role_titles = {role.title for role in roles}
    if not role_titles:
        return [], [], [], {}

    texts: list[str] = []
    labels: list[str] = []
    weights: list[float] = []
    sources: dict[str, int] = {
        "career_roles": 0,
        "interview_questions": 0,
        "course_recommendations": 0,
        "opportunities": 0,
        "domain_prototypes": 0,
    }

    skill_to_roles: dict[str, list[str]] = {}
    for role in roles:
        role_skills = [s.skill_name for s in role.skills.all()]
        for skill_name in role_skills:
            skill_to_roles.setdefault(skill_name.casefold(), []).append(role.title)

        anchor_doc = (
            f"{role.title}. {role.description or ''} "
            f"Core skills: {', '.join(role_skills)}."
        ).strip()
        texts.append(anchor_doc)
        labels.append(role.title)
        weights.append(5.0)
        sources["career_roles"] += 1

        for q in role.questions.all():
            texts.append(f"{role.title}: {q.question_text}")
            labels.append(role.title)
            weights.append(1.5)
            sources["interview_questions"] += 1

    # Add curated CourseRecommendation entries mapped to uniquely identifying skills
    for course in CourseRecommendation.objects.all():
        matched_roles = skill_to_roles.get(course.skill_name.casefold(), [])
        unique_roles = list(dict.fromkeys(matched_roles))
        if len(unique_roles) == 1:
            texts.append(
                f"{course.skill_name} {course.course_title} {course.provider}".strip()
            )
            labels.append(unique_roles[0])
            weights.append(1.5)
            sources["course_recommendations"] += 1

    # Add clean, unambiguous Opportunity records labeled by OpportunitySkill tags
    opportunities = Opportunity.objects.filter(is_active=True).prefetch_related(
        "required_skills"
    )
    for opp in opportunities:
        title = (opp.title or "").strip()
        desc = (opp.description or "").strip()
        combined = f"{title}. {desc[:1200]}".strip()
        if len(combined) < 35 or _NOISY_OPPORTUNITY_TITLE_RE.search(title):
            continue

        raw_tags = [s.skill_name.strip() for s in opp.required_skills.all()]
        mapped_roles = {
            _ROLE_TAG_TO_CANONICAL[tag.casefold()]
            for tag in raw_tags
            if tag.casefold() in _ROLE_TAG_TO_CANONICAL
            and _ROLE_TAG_TO_CANONICAL[tag.casefold()] in role_titles
        }
        if len(mapped_roles) != 1:
            continue

        canonical_role = next(iter(mapped_roles))
        if _NON_TECH_SPAM_TITLE_RE.search(title):
            continue
        if (
            canonical_role == "Full Stack Web Developer"
            and not _SOFT_TECH_EVIDENCE_RE.search(combined)
        ):
            continue

        texts.append(f"{combined} Tags: {', '.join(raw_tags)}")
        labels.append(canonical_role)
        weights.append(1.0)
        sources["opportunities"] += 1

    # Add structured domain prototypes for each canonical role in DB
    for role_title, prototypes in _DOMAIN_STACK_PROTOTYPES.items():
        if role_title not in role_titles:
            continue
        for proto_text in prototypes:
            texts.append(proto_text)
            labels.append(role_title)
            weights.append(3.0)
            sources["domain_prototypes"] += 1

    return texts, labels, weights, sources


def _build_sklearn_pipeline():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline

    features = FeatureUnion(
        transformer_list=[
            (
                "word_tfidf",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    min_df=1,
                    max_features=6000,
                    sublinear_tf=True,
                    stop_words="english",
                ),
            ),
            (
                "char_tfidf",
                TfidfVectorizer(
                    analyzer="char_wb",
                    ngram_range=(3, 5),
                    min_df=2,
                    max_features=8000,
                    sublinear_tf=True,
                ),
            ),
        ]
    )
    clf = LogisticRegression(
        max_iter=2000,
        C=1.5,
        class_weight="balanced",
        random_state=42,
    )
    return Pipeline([("features", features), ("clf", clf)])


def train_and_save_role_classifier(
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Train the TF-IDF + LogisticRegression classifier from DB and persist to disk."""
    from collections import Counter

    from sklearn.metrics import accuracy_score, f1_score
    from sklearn.model_selection import StratifiedKFold

    texts, labels, weights, sources = build_training_dataset()
    if len(set(labels)) < 2:
        raise ValueError(
            "Need at least 2 distinct CareerRole classes in the database to train."
        )

    pipeline = _build_sklearn_pipeline()
    pipeline.fit(texts, labels, clf__sample_weight=weights)

    # Stratified K-Fold CV quality check
    class_counts = Counter(labels)
    min_count = min(class_counts.values())
    cv_accuracy = None
    cv_macro_f1 = None
    if min_count >= 2:
        n_splits = min(5, min_count)
        skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
        oof_preds: list[str] = [""] * len(labels)
        for train_idx, val_idx in skf.split(texts, labels):
            fold_pipe = _build_sklearn_pipeline()
            fold_pipe.fit(
                [texts[i] for i in train_idx],
                [labels[i] for i in train_idx],
                clf__sample_weight=[weights[i] for i in train_idx],
            )
            preds = fold_pipe.predict([texts[i] for i in val_idx])
            for pos, pred in zip(val_idx, preds):
                oof_preds[pos] = str(pred)
        cv_accuracy = round(float(accuracy_score(labels, oof_preds)), 4)
        cv_macro_f1 = round(float(f1_score(labels, oof_preds, average="macro")), 4)

    target_path = Path(output_path) if output_path else MODEL_ARTIFACT_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    bundle = {
        "pipeline": pipeline,
        "classes": [str(c) for c in pipeline.classes_],
        "metadata": {
            "total_samples": len(texts),
            "class_counts": dict(class_counts),
            "sources": sources,
            "cv_accuracy": cv_accuracy,
            "cv_macro_f1": cv_macro_f1,
        },
    }
    joblib.dump(bundle, target_path, compress=3)
    if target_path == MODEL_ARTIFACT_PATH:
        clear_role_classifier_cache()
    return {
        "path": str(target_path),
        **bundle["metadata"],
    }


def get_role_classifier() -> dict[str, Any] | None:
    """Load the persisted role classifier artifact, or build an in-memory fallback."""
    global _MODEL_CACHE, _MODEL_LOAD_ATTEMPTED
    with _MODEL_LOCK:
        if _MODEL_LOAD_ATTEMPTED:
            return _MODEL_CACHE
        _MODEL_LOAD_ATTEMPTED = True

        if MODEL_ARTIFACT_PATH.exists():
            try:
                loaded = joblib.load(MODEL_ARTIFACT_PATH)
                if isinstance(loaded, dict) and "pipeline" in loaded:
                    _MODEL_CACHE = loaded
                    return _MODEL_CACHE
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to load %s: %s", MODEL_ARTIFACT_PATH, exc)

        try:
            texts, labels, weights, _ = build_training_dataset()
            if len(set(labels)) >= 2:
                pipeline = _build_sklearn_pipeline()
                pipeline.fit(texts, labels, clf__sample_weight=weights)
                _MODEL_CACHE = {
                    "pipeline": pipeline,
                    "classes": [str(c) for c in pipeline.classes_],
                    "metadata": {"total_samples": len(texts), "in_memory": True},
                }
                return _MODEL_CACHE
        except Exception as exc:  # noqa: BLE001
            logger.warning("In-memory role classifier initialization skipped: %s", exc)
        return None


def predict_role_probabilities(
    text: str, skills: list[str] | None = None
) -> dict[str, float]:
    """Return calibrated probability estimates per canonical CareerRole title."""
    bundle = get_role_classifier()
    if not bundle:
        return {}

    query_parts = []
    if skills:
        query_parts.append(f"Skills: {', '.join(skills)}.")
    if text:
        query_parts.append(text[:4000])
    query = " ".join(query_parts).strip()
    if not query:
        return {}

    try:
        pipeline = bundle["pipeline"]
        classes = bundle["classes"]
        probs = pipeline.predict_proba([query])[0]
        return {str(role): round(float(prob), 4) for role, prob in zip(classes, probs)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Role classifier inference error: %s", exc)
        return {}
