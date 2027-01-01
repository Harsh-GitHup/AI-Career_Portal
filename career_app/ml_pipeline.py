import logging
import os
import re
import tempfile
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from .local_nlp import LocalNLPResumeParser

logger = logging.getLogger(__name__)
load_dotenv()


class ResumeAnalysis(BaseModel):
    full_name: str = Field(
        default="Candidate", description="Full name detected on the resume"
    )
    target_professions: list[str] = Field(
        description="Top 5 recommended career roles based on resume profile"
    )
    extracted_skills: list[str] = Field(
        description="Normalized list of hard and soft technical skills"
    )
    skill_gaps: list[str] = Field(
        description="Critical skills required for industry entry that are missing"
    )
    recommended_courses: list[str] = Field(
        description="Direct names of government or university certified courses"
    )
    resume_improvements: list[str] = Field(
        description="5 actionable, specific bullet suggestions to improve resume presentation"
    )
    interview_questions: list[str] = Field(
        description="10 technical and behavioral interview questions tailored to the resume"
    )
    summary: str = Field(
        default="", description="A short professional summary of the candidate"
    )
    projects: list[str | dict[str, Any]] = Field(
        default=[], description="List of projects mentioned in the resume"
    )
    experience: list[str | dict[str, Any]] = Field(
        default=[], description="List of work experiences or internships"
    )
    academic_records: list[dict] = Field(
        default=[],
        description="List of dicts containing degree, institution, graduation_year, and cgpa",
    )


def _analyze_resume_locally(resume_text: str) -> ResumeAnalysis:
    parser = LocalNLPResumeParser(resume_text)
    skills = parser.extract_skills()
    target_roles = parser.determine_roles(skills)
    primary_role = target_roles[0] if target_roles else "Junior Analyst"
    skill_gaps, courses = parser.find_gaps_and_courses(primary_role, skills)

    return ResumeAnalysis(
        full_name=parser.extract_name(),
        target_professions=target_roles[:5],
        extracted_skills=skills,
        skill_gaps=skill_gaps[:5],
        recommended_courses=courses[:5],
        resume_improvements=parser.get_improvements(skill_gaps)[:5],
        interview_questions=parser.generate_interview_qs(primary_role),
        summary=parser.extract_summary(),
        projects=parser.extract_projects(),
        experience=parser.extract_experience(),
        academic_records=parser.extract_academic_records(),
    )


def _is_word_per_line_text(text: str) -> bool:
    """Detect PDF text where extract_text placed nearly every word on its own line."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 20:
        return False
    single_word = sum(1 for ln in lines if len(ln.split()) <= 1)
    return (single_word / len(lines)) > 0.55


def _extract_layout_pdf_text(pdf_path: str) -> str:
    """Re-extract PDF pages in layout mode, normalizing column spacing and punctuation."""
    from pypdf import PdfReader

    reader = PdfReader(pdf_path)
    page_texts: list[str] = []
    for page in reader.pages:
        raw = page.extract_text(extraction_mode="layout") or ""
        cleaned_lines: list[str] = []
        for line in raw.splitlines():
            stripped = re.sub(r"\s{2,}", " ", line).strip()
            if not stripped:
                continue
            stripped = re.sub(
                r"(?<!http)(?<!https)([,;:])([A-Za-z0-9])", r"\1 \2", stripped
            )
            stripped = re.sub(
                r"(\d{4})\s*-\s*(Present|Current)",
                r"\1 - \2",
                stripped,
                flags=re.IGNORECASE,
            )
            stripped = re.sub(r"\s+-([A-Z]{2,})", r" - \1", stripped)
            cleaned_lines.append(stripped)
        page_texts.append("\n".join(cleaned_lines))
    return "\n".join(page_texts)


def _extract_raw_pdf_text(file_path: str) -> str:
    """Extract raw text page by page from a PDF file via pypdf."""
    import pypdf

    reader = pypdf.PdfReader(file_path)
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def analyze_resume(uploaded_file_bytes: bytes) -> ResumeAnalysis:
    """Extract text from uploaded PDF bytes and run Gemini or local NLP analysis.

    Lets ``pypdf.errors.PdfReadError`` propagate cleanly and never logs raw resume text.
    """
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as temp_file:
            temp_file.write(uploaded_file_bytes)
            temp_path = temp_file.name

        resume_text = _extract_raw_pdf_text(temp_path)
        if _is_word_per_line_text(resume_text):
            layout_text = _extract_layout_pdf_text(temp_path)
            if layout_text.strip() and not _is_word_per_line_text(layout_text):
                resume_text = layout_text
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

    if not resume_text.strip():
        raise ValueError("Uploaded PDF contains no readable text.")

    api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()

    if not api_key:
        logger.info("GOOGLE_API_KEY is unavailable; using local resume analysis")
        return _analyze_resume_locally(resume_text)

    try:
        from langchain_google_genai import ChatGoogleGenerativeAI

        model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        llm = ChatGoogleGenerativeAI(
            model=model_name,
            google_api_key=api_key,
            temperature=0.1,
            max_retries=3,
        )
        structured_llm = llm.with_structured_output(ResumeAnalysis)
        prompt = f"""
        Analyze the following resume text strictly and return clean structured data.
        1. Detect the candidate's name or assign 'Student'.
        2. Determine the top 5 best matching job titles/professions.
        3. Extract all explicit skills demonstrated in the projects and experience sections.
        4. Detect 5 to 10 critical industry skill gaps needed to succeed in their primary target role.
        5. Suggest actual SWAYAM/NPTEL certified courses for those gaps.
        6. Provide 5 high-impact resume enhancement recommendations, specifically including actionable improvements for their profile summary and projects.
        7. Provide exactly 5 realistic technical and behavioral interview practice questions.
        8. Extract a short professional summary.
        9. Extract all project details.
        10. Extract all work experience.
        11. Extract all academic records (degree, institution, graduation_year, cgpa).

        Resume Content:
        {resume_text}
        """
        return structured_llm.invoke(prompt)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "External resume analysis unavailable (%s); using local fallback.",
            type(e).__name__,
        )
        return _analyze_resume_locally(resume_text)


def calculate_opportunity_relevance(
    candidate_skills: list[str], target_role: str, opportunity
) -> tuple[float, list[str], str]:
    """Calculates relevance score based on skill overlap and target role keyword matching."""
    opp_skills = [s.skill_name for s in opportunity.required_skills.all()]
    if not opp_skills:
        # If no skills assigned, assign neutral baseline
        return 50.0, [], "General career alignment."

    c_skills_lower = {s.lower().strip() for s in candidate_skills}
    matches = [s for s in opp_skills if s.lower().strip() in c_skills_lower]

    overlap_ratio = len(matches) / max(len(opp_skills), 1)
    base_score = overlap_ratio * 70.0  # Max 70 points for direct skill match

    # Title relevance boost (up to 30 points)
    role_words = [w.lower() for w in target_role.split() if len(w) > 3]
    role_boost = 0.0
    for word in role_words:
        if word in opportunity.title.lower() or word in opportunity.description.lower():
            role_boost = 30.0
            break

    final_score = round(min(base_score + role_boost, 100.0), 1)
    reasoning = f"Matched {len(matches)} of {len(opp_skills)} required competencies ({', '.join(matches[:3])})."

    return final_score, matches, reasoning
