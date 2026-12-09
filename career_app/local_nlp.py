import html
import logging
import os
import re

from .local_nlp_trainer import predict_role_probabilities
from .models import CareerRole, CourseRecommendation, InterviewQuestion, RoleSkill

# Suppress HuggingFace and Transformers Warnings
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"

logger = logging.getLogger(__name__)

# Initialize ML Pipelines lazily so they don't block server startup
_nlp = None
_zero_shot = None
_sentence_model = None

# Ordered list of (Canonical Skill Name, regex pattern) for reliable offline extraction
_SKILL_TAXONOMY: list[tuple[str, str]] = [
    ("Python", r"(?<![a-z0-9])python(?![a-z0-9])"),
    ("JavaScript", r"(?<![a-z0-9])(?:javascript|es6\+?|ecmascript)(?![a-z0-9])"),
    ("TypeScript", r"(?<![a-z0-9])typescript(?![a-z0-9])"),
    ("SQL", r"(?<![a-z0-9])sql(?![a-z0-9])"),
    ("HTML5", r"(?<![a-z0-9])html5?(?![a-z0-9])"),
    ("CSS3", r"(?<![a-z0-9])(?:css3?|scss|sass)(?![a-z0-9])"),
    ("Java", r"(?<![a-z0-9])java(?![a-z0-9])"),
    ("C++", r"(?<![a-z0-9])c\+\+(?![a-z0-9])"),
    ("C#", r"(?<![a-z0-9])c#(?![a-z0-9])"),
    ("Go", r"(?<![a-z0-9])golang(?![a-z0-9])"),
    ("PHP", r"(?<![a-z0-9])php(?![a-z0-9])"),
    ("Django", r"(?<![a-z0-9])django(?![a-z0-9])"),
    (
        "Django REST Framework",
        r"(?<![a-z0-9])(?:django\s+rest\s+framework|drf)(?![a-z0-9])",
    ),
    ("FastAPI", r"(?<![a-z0-9])fastapi(?![a-z0-9])"),
    ("Flask", r"(?<![a-z0-9])flask(?![a-z0-9])"),
    ("Node.js", r"(?<![a-z0-9])node(?:\.?js)?(?![a-z0-9])"),
    ("Express.js", r"(?<![a-z0-9])express(?:\.?js)?(?![a-z0-9])"),
    ("React", r"(?<![a-z0-9])react(?:\.?js)?(?![a-z0-9])"),
    ("Next.js", r"(?<![a-z0-9])next(?:\.?js)?(?![a-z0-9])"),
    ("Angular", r"(?<![a-z0-9])angular(?![a-z0-9])"),
    ("Vue.js", r"(?<![a-z0-9])vue(?:\.?js)?(?![a-z0-9])"),
    ("Tailwind CSS", r"(?<![a-z0-9])tailwind(?:\s*css)?(?![a-z0-9])"),
    ("Bootstrap", r"(?<![a-z0-9])bootstrap(?:\s*5)?(?![a-z0-9])"),
    ("Vite", r"(?<![a-z0-9])vite(?![a-z0-9])"),
    ("Celery", r"(?<![a-z0-9])celery(?![a-z0-9])"),
    ("Socket.IO", r"(?<![a-z0-9])socket\.?io(?![a-z0-9])"),
    ("WebSockets", r"(?<![a-z0-9])websockets?(?![a-z0-9])"),
    ("REST APIs", r"(?<![a-z0-9])rest(?:ful)?\s*apis?(?![a-z0-9])"),
    ("GraphQL", r"(?<![a-z0-9])graphql(?![a-z0-9])"),
    ("JWT", r"(?<![a-z0-9])jwt(?![a-z0-9])"),
    ("OAuth2", r"(?<![a-z0-9])oauth2?(?![a-z0-9])"),
    ("MySQL", r"(?<![a-z0-9])mysql(?![a-z0-9])"),
    ("PostgreSQL", r"(?<![a-z0-9])(?:postgresql|postgres)(?![a-z0-9])"),
    ("SQLite", r"(?<![a-z0-9])sqlite(?![a-z0-9])"),
    ("MongoDB", r"(?<![a-z0-9])mongodb(?![a-z0-9])"),
    ("Redis", r"(?<![a-z0-9])redis(?![a-z0-9])"),
    ("Prisma ORM", r"(?<![a-z0-9])prisma(?:\s+orm)?(?![a-z0-9])"),
    ("Docker", r"(?<![a-z0-9])docker(?![a-z0-9])"),
    ("Kubernetes", r"(?<![a-z0-9])kubernetes(?![a-z0-9])"),
    ("Git", r"(?<![a-z0-9])git(?![a-z0-9])"),
    ("GitHub Actions", r"(?<![a-z0-9])github\s+actions(?![a-z0-9])"),
    ("Linux", r"(?<![a-z0-9])linux(?![a-z0-9])"),
    ("AWS", r"(?<![a-z0-9])(?:aws|amazon\s+web\s+services)(?![a-z0-9])"),
    ("Vercel", r"(?<![a-z0-9])vercel(?![a-z0-9])"),
    ("Agile/Scrum", r"(?<![a-z0-9])(?:agile|scrum)(?![a-z0-9])"),
    ("Machine Learning", r"(?<![a-z0-9])machine\s+learning(?![a-z0-9])"),
    ("Deep Learning", r"(?<![a-z0-9])deep\s+learning(?![a-z0-9])"),
    ("LangChain", r"(?<![a-z0-9])langchain(?![a-z0-9])"),
    ("Pandas", r"(?<![a-z0-9])pandas(?![a-z0-9])"),
    ("NumPy", r"(?<![a-z0-9])numpy(?![a-z0-9])"),
    ("Scikit-learn", r"(?<![a-z0-9])(?:scikit-?learn|sklearn)(?![a-z0-9])"),
    ("TensorFlow", r"(?<![a-z0-9])tensorflow(?![a-z0-9])"),
    ("PyTorch", r"(?<![a-z0-9])pytorch(?![a-z0-9])"),
    ("Statistics", r"(?<![a-z0-9])statistics(?![a-z0-9])"),
    ("Figma", r"(?<![a-z0-9])figma(?![a-z0-9])"),
    ("Adobe XD", r"(?<![a-z0-9])adobe\s+xd(?![a-z0-9])"),
    ("User Research", r"(?<![a-z0-9])user\s+research(?![a-z0-9])"),
    ("Wireframing", r"(?<![a-z0-9])wireframing(?![a-z0-9])"),
    ("Prototyping", r"(?<![a-z0-9])prototyping(?![a-z0-9])"),
    ("AutoCAD", r"(?<![a-z0-9])autocad(?![a-z0-9])"),
    ("SolidWorks", r"(?<![a-z0-9])solidworks(?![a-z0-9])"),
    ("Thermodynamics", r"(?<![a-z0-9])thermodynamics(?![a-z0-9])"),
    ("Manufacturing Processes", r"(?<![a-z0-9])manufacturing\s+processes(?![a-z0-9])"),
    ("Project Management", r"(?<![a-z0-9])project\s+management(?![a-z0-9])"),
    ("Talent Acquisition", r"(?<![a-z0-9])talent\s+acquisition(?![a-z0-9])"),
    ("Employee Relations", r"(?<![a-z0-9])employee\s+relations(?![a-z0-9])"),
    ("Payroll Management", r"(?<![a-z0-9])payroll\s+management(?![a-z0-9])"),
    ("WordPress", r"(?<![a-z0-9])wordpress(?![a-z0-9])"),
    (".NET", r"(?<![a-z0-9])(?:\.net|dotnet)(?![a-z0-9])"),
    ("ASP.NET Core", r"(?<![a-z0-9])asp\.net(?:\s+core)?(?![a-z0-9])"),
    ("ASP.NET MVC", r"(?<![a-z0-9])asp\.net\s+mvc(?![a-z0-9])"),
    ("ADO.NET", r"(?<![a-z0-9])ado\.net(?![a-z0-9])"),
    ("Entity Framework", r"(?<![a-z0-9])entity\s+framework(?:\s+core)?(?![a-z0-9])"),
    ("LINQ", r"(?<![a-z0-9])linq(?![a-z0-9])"),
    ("SQL Server", r"(?<![a-z0-9])(?:microsoft\s+|ms\s+)?sql\s+server(?![a-z0-9])"),
    ("Razor Pages", r"(?<![a-z0-9])razor\s+pages?(?![a-z0-9])"),
    ("ML.NET", r"(?<![a-z0-9])ml\.net(?![a-z0-9])"),
    ("Microservices", r"(?<![a-z0-9])microservices?(?![a-z0-9])"),
    ("jQuery", r"(?<![a-z0-9])jquery(?![a-z0-9])"),
    ("AJAX", r"(?<![a-z0-9])ajax(?![a-z0-9])"),
    ("Firebase", r"(?<![a-z0-9])firebase(?![a-z0-9])"),
    ("Azure", r"(?<![a-z0-9])(?:microsoft\s+)?azure(?![a-z0-9])"),
    ("CI/CD", r"(?<![a-z0-9])ci/cd(?![a-z0-9])"),
    ("Swagger", r"(?<![a-z0-9])swagger(?:\s+ui)?(?![a-z0-9])"),
    ("Postman", r"(?<![a-z0-9])postman(?![a-z0-9])"),
    ("Matplotlib", r"(?<![a-z0-9])matplotlib(?![a-z0-9])"),
    ("Seaborn", r"(?<![a-z0-9])seaborn(?![a-z0-9])"),
    ("SciPy", r"(?<![a-z0-9])scipy(?![a-z0-9])"),
    ("Power BI", r"(?<![a-z0-9])power\s*bi(?![a-z0-9])"),
    ("Tableau", r"(?<![a-z0-9])tableau(?![a-z0-9])"),
    ("Railway", r"(?<![a-z0-9])railway(?![a-z0-9])"),
    ("Labour Laws", r"(?<![a-z0-9])labou?r\s+laws(?![a-z0-9])"),
]

# Skills that collide with common lowercase English verbs ("to excel", "to render")
_CONTEXT_SENSITIVE_SKILLS: list[tuple[str, str]] = [
    ("Excel", r"(?:\b(?:Microsoft|MS)\s+Excel\b|(?-i:\bExcel\b))"),
    (
        "Render",
        r"(?:Railway\s*[,/]\s*Render|Render\s*[,/]\s*Railway|\bRender\b(?=.{0,60}\b(?:Railway|Vercel|Docker|Cloud|Deploy)))",
    ),
]

_CANONICAL_SKILL_MAP: dict[str, str] = {
    name.casefold(): name for name, _ in _SKILL_TAXONOMY
}
_CANONICAL_SKILL_MAP.update(
    {
        "reactjs": "React",
        "react.js": "React",
        "nextjs": "Next.js",
        "next.js": "Next.js",
        "nodejs": "Node.js",
        "node.js": "Node.js",
        "rest api": "REST APIs",
        "rest apis": "REST APIs",
        "restful apis": "REST APIs",
        "html": "HTML5",
        "css": "CSS3",
        "html/css basics": "HTML/CSS Basics",
        "web api": "REST APIs",
        "restful api": "REST APIs",
        "mssql": "SQL Server",
        "microsoft sql server": "SQL Server",
        "ms sql server": "SQL Server",
        "entity framework core": "Entity Framework",
        "dot net": ".NET",
        "dotnet": ".NET",
        "tailwind": "Tailwind CSS",
        "scikit": "Scikit-learn",
        "ci/cd pipelines": "CI/CD",
        "cicd": "CI/CD",
        "ms excel": "Excel",
        "microsoft excel": "Excel",
        "powerbi": "Power BI",
        "swagger ui": "Swagger",
    }
)

_NON_NAME_WORDS: set[str] = {
    "resume",
    "cv",
    "curriculum",
    "vitae",
    "summary",
    "profile",
    "objective",
    "skills",
    "technical",
    "top",
    "experience",
    "projects",
    "education",
    "certifications",
    "achievements",
    "languages",
    "backend",
    "frontend",
    "databases",
    "devops",
    "tooling",
    "software",
    "engineer",
    "developer",
    "full",
    "stack",
    "fullstack",
    "intern",
    "consultant",
    "analyst",
    "manager",
    "india",
    "sagar",
    "bhopal",
    "noida",
    "delhi",
    "mumbai",
    "bangalore",
    "bengaluru",
    "hyderabad",
    "pune",
    "chennai",
    "remote",
    "hybrid",
    "react",
    "reactjs",
    "next",
    "nextjs",
    "node",
    "nodejs",
    "angular",
    "django",
    "python",
    "typescript",
    "javascript",
    "mysql",
    "docker",
    "mongodb",
    "fastapi",
    "flask",
    "portfolio",
    "linkedin",
    "github",
    "email",
    "phone",
    "sector",
    "lane",
    "road",
    "nagar",
    "petrol",
    "pump",
    "garden",
    "greater",
    "area",
    "uttar",
    "pradesh",
    "madhya",
    "khimlasa",
    "jaipur",
    "vaishali",
    "modinagar",
    "baraut",
    "contact",
    "mobile",
    "location",
    "open",
    "relocate",
    "john",
    "doe",
    "however",
    "introduction",
    "btech",
    "mca",
    "bca",
    "cse",
    "fresher",
    "experienced",
    "driven",
    "motivated",
    "results",
    "oriented",
    "dotnet",
    "azure",
    "cicd",
    "sql",
    "server",
    "rest",
    "apis",
    "githup",
    "com",
    "vercel",
    "app",
    "net",
    "data",
    "ml",
    "tech",
    "computer",
    "science",
    "engineering",
    "challenge",
    "assistant",
    "system",
    "cgpa",
    "gpa",
    "tweak",
    "interface",
    "user",
}

_SECTION_ALIASES: dict[str, str] = {
    "summary": "summary",
    "professional summary": "summary",
    "career summary": "summary",
    "profile": "summary",
    "objective": "summary",
    "career objective": "summary",
    "about me": "summary",
    "skills": "skills",
    "technical skills": "skills",
    "core skills": "skills",
    "top skills": "skills",
    "key skills": "skills",
    "soft skills": "skills",
    "core competencies": "skills",
    "skills & tools": "skills",
    "tools | softwares": "skills",
    "skills summary": "skills",
    "experience": "experience",
    "work experience": "experience",
    "professional experience": "experience",
    "employment": "experience",
    "internships": "experience",
    "work history": "experience",
    "career history": "experience",
    "project": "projects",
    "projects": "projects",
    "university projects": "projects",
    "key projects": "projects",
    "academic projects": "projects",
    "personal projects": "projects",
    "education": "education",
    "educational qualifications": "education",
    "academic qualifications": "education",
    "education details": "education",
    "education & certifications": "education",
    "education and certifications": "education",
    "academic background": "education",
    "academics": "education",
    "qualifications": "education",
    "certifications": "certifications",
    "certificates": "certifications",
    "certifications & training": "certifications",
    "licenses & certifications": "certifications",
    "awards | certifications": "certifications",
    "courses": "certifications",
    "achievements": "achievements",
    "awards": "achievements",
    "awards & achievements": "achievements",
    "awards and achievements": "achievements",
    "honors & achievements": "achievements",
    "honors & awards": "achievements",
    "publications": "achievements",
    "activities": "achievements",
    "extracurricular activities": "achievements",
    "personal details": "personal",
    "personal information": "personal",
    "personal profile": "personal",
    "linkedin | portfolio | github": "extra",
    "additional": "extra",
    "additional information": "extra",
    "declaration": "extra",
    "languages": "extra",
    "hobbies": "extra",
    "interests": "extra",
    "hobbies & interests": "extra",
    "strengths": "extra",
    "key strengths": "extra",
    "references": "extra",
}

_BULLET_PREFIX_RE = re.compile(r"^[•●◦▪▫▸▹◇\-*]\s*")
_DATE_RANGE_RE = re.compile(
    r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(?:'\d{2}|\d{4})\s*[–—\-to]+\s*(?:present|current|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+(?:'\d{2}|\d{4})|'\d{2}|\d{4}))|"
    r"(?:\b(?:0?[1-9]|1[0-2])/\d{4}\s*[–—\-to]+\s*(?:present|current|(?:0?[1-9]|1[0-2])/\d{4}))|"
    r"(?:\b(?:0?[1-9]|1[0-2])/\d{4}\b)",
    re.IGNORECASE,
)
_DEGREE_LINE_RE = re.compile(
    r"\b(?:bachelor|master|b\.?\s*tech|m\.?\s*tech|b\.?\s*e\.?|m\.?\s*e\.?|"
    r"b\.?\s*sc|m\.?\s*sc|b\.?\s*c\.?\s*a|m\.?\s*c\.?\s*a|m\.?\s*b\.?\s*a|"
    r"b\.?\s*com|diploma|ph\.?\s*d|associate)\b",
    re.IGNORECASE,
)
_INSTITUTION_LINE_RE = re.compile(
    r"\b(?:university|institute|college|school|academy|polytechnic|iit|nit|iiit)\b",
    re.IGNORECASE,
)


def _canonicalize_skill(skill: str) -> str:
    cleaned = skill.strip()
    if not cleaned:
        return ""
    return _CANONICAL_SKILL_MAP.get(cleaned.casefold(), cleaned)


_PUA_BULLET_RE = re.compile(r"[\uf0b7\uf0a7\uf0d8\uf0d6\u2022\u25cf]")
_LATEX_PREAMBLE_LINE_RE = re.compile(
    r"^(?:utfcode|utf8\.sty\s+.*|scanner for code utf-8 installed\.|page\s+\d+\s+of\s+\d+)$",
    re.IGNORECASE,
)
_KERNING_STOP_TAILS = {"in", "on", "to", "or", "is", "of", "at", "by", "as", "an"}


def _reconstruct_word_per_line(lines: list[str]) -> list[str]:
    """Rejoin word-per-line PDF extraction tokens back into natural lines cleanly."""
    if len(lines) < 20:
        return lines
    single_word = sum(1 for ln in lines if len(ln.split()) <= 1)
    if (single_word / len(lines)) <= 0.55:
        return lines

    merged: list[str] = []
    buf: list[str] = []

    def flush_buf() -> None:
        if buf:
            merged.append(" ".join(buf))
            buf.clear()

    heading_words = {
        "EDUCATION",
        "EXPERIENCE",
        "PROJECTS",
        "SKILLS",
        "ACTIVITIES",
        "ADDITIONAL",
        "SUMMARY",
        "CERTIFICATIONS",
        "ACHIEVEMENTS",
        "AWARDS",
        "INTERNSHIPS",
        "WORK",
        "UNIVERSITY",
        "TECHNICAL",
    }
    for idx, tok in enumerate(lines):
        if tok in {"•", "●"}:
            flush_buf()
            buf.append("•")
            continue
        if tok.startswith(("• ", "● ")):
            flush_buf()
            buf.append(tok)
            continue
        # Flush finished bullet line if an ALL-CAPS section/project title begins next
        if (
            buf
            and buf[0] == "•"
            and len(buf) > 4
            and tok.isupper()
            and len(tok) >= 3
            and idx + 1 < len(lines)
            and (lines[idx + 1].isupper() or lines[idx + 1] == "-")
        ):
            flush_buf()
        completes_alias = (
            " ".join([*buf, tok]).lower() in _SECTION_ALIASES if buf else False
        )
        is_section_start = (
            tok in heading_words
            and not completes_alias
            and (
                not all(w.isupper() for w in buf)
                or tok.lower() in _SECTION_ALIASES
                or (
                    idx + 1 < len(lines)
                    and f"{tok} {lines[idx + 1]}".lower() in _SECTION_ALIASES
                )
            )
        )
        if buf and is_section_start:
            flush_buf()
            buf.append(tok)
            if " ".join(buf).lower() in _SECTION_ALIASES:
                flush_buf()
            continue
        # Flush before contact separator/email/CGPA when already holding heading/name
        if (
            buf
            and buf[-1] not in {"•"}
            and re.match(
                r"^(?:\+91|cumulative|b\.?tech|m\.?tech|b\.?sc|bca|mca)\b",
                tok,
                re.IGNORECASE,
            )
        ):
            flush_buf()
        # Flush when transitioning from an ALL-CAPS header phrase into normal prose/role text
        if (
            buf
            and len(buf) >= 1
            and buf[0] != "•"
            and not buf[-1].endswith(",")
            and all(re.fullmatch(r"[A-Z0-9&,\-]{1,25}", w) for w in buf)
            and re.match(r"^[A-Z][a-z]", tok)
            and not re.fullmatch(r"\d{2}/\d{4}", tok)
        ):
            flush_buf()
        buf.append(tok)
        # Flush immediately when completing an email, date-range tail, or known heading
        if (
            "@" in tok
            or (
                re.fullmatch(r"(?:0?[1-9]|1[0-2])/\d{4}|\d{4}", tok)
                and len(buf) >= 2
                and buf[0] != "•"
                and buf[-2] == "-"
            )
            or " ".join(buf).lower() in _SECTION_ALIASES
        ):
            flush_buf()
    flush_buf()
    return merged


def _normalize_pdf_text(text: str) -> str:
    if not text:
        return ""
    normalized = html.unescape(text)
    normalized = (
        normalized.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    )
    normalized = _PUA_BULLET_RE.sub("• ", normalized)

    raw_non_empty = [ln.strip() for ln in normalized.split("\n") if ln.strip()]
    if raw_non_empty and len(raw_non_empty) >= 20:
        single_ratio = sum(1 for ln in raw_non_empty if len(ln.split()) <= 1) / len(
            raw_non_empty
        )
        if single_ratio > 0.55:
            normalized = "\n".join(_reconstruct_word_per_line(raw_non_empty))

    cleaned_lines: list[str] = []
    for raw_line in normalized.split("\n"):
        stripped = raw_line.strip()
        if _LATEX_PREAMBLE_LINE_RE.match(stripped):
            continue
        # Repair common uppercase kerning splits ("CGP A" -> "CGPA", "A TM" -> "ATM", "B. T ech" -> "B.Tech")
        line = re.sub(r"\bCGP\s+A\b", "CGPA", raw_line)
        line = re.sub(r"\bA\s+TM\b", "ATM", line)
        line = re.sub(r"\b([BM])\.\s*T\s+ech\b", r"\1.Tech", line)
        # Collapse spaced-out single-character runs of 4+ chars ("S e l f" -> "Self")
        line = re.sub(
            r"(?<![A-Za-z])(?:[A-Za-z] ){3,}[A-Za-z](?![A-Za-z])",
            lambda m: m.group(0).replace(" ", ""),
            line,
        )
        # Rejoin split leading capital letter ("T echnical" -> "Technical", "V oice" -> "Voice")
        line = re.sub(
            r"(?<![A-Za-z])([B-HJ-Z])\s+([a-z]{2,})\b",
            lambda m: (
                m.group(0)
                if m.group(2) in _KERNING_STOP_TAILS
                else f"{m.group(1)}{m.group(2)}"
            ),
            line,
        )
        cleaned_lines.append(line)
    normalized = "\n".join(cleaned_lines)

    # Rejoin date ranges split across lines (e.g. "September 2023 –\nDecember 2023")
    normalized = re.sub(
        r"([–—-])\s*\n\s*(\w+\s+\d{4}|Present|Current)",
        r"\1 \2",
        normalized,
        flags=re.IGNORECASE,
    )
    # Rejoin words broken across PDF line wraps (e.g. "elim-\ninating"), preserving common hyphenated prefixes
    _keep_hyphen = {
        "to",
        "end",
        "full",
        "real",
        "low",
        "high",
        "multi",
        "role",
        "pre",
        "non",
        "co",
        "e",
        "up",
    }

    def _rejoin_hyphen(match: re.Match[str]) -> str:
        left, right = match.group(1), match.group(2)
        if left.lower() in _keep_hyphen:
            return f"{left}-{right}"
        return f"{left}{right}"

    normalized = re.sub(
        r"([A-Za-z]{2,})-\s*\n\s*([a-z]{2,})", _rejoin_hyphen, normalized
    )
    return normalized


def generate_local_cover_letter(profile, opportunity) -> str:
    candidate_skills = [skill.strip() for skill in profile.current_skills if skill]
    description = opportunity.description or ""
    matched_skills = [
        skill for skill in candidate_skills if skill.lower() in description.lower()
    ]
    highlighted_skills = matched_skills or candidate_skills[:4]
    skills_text = (
        ", ".join(highlighted_skills) or "relevant technical and collaborative skills"
    )
    candidate_name = profile.full_name or "Candidate"

    return (
        f"Dear Hiring Team at {opportunity.provider},\n\n"
        f"I am writing to apply for the {opportunity.title} position. As a "
        f"{profile.target_role or 'motivated professional'}, I offer experience "
        f"with {skills_text}. These capabilities align with the opportunity's "
        "requirements and would allow me to contribute from the beginning.\n\n"
        "I am particularly interested in this opportunity because it matches my "
        "career direction and gives me the chance to apply my skills to meaningful "
        "work. I would welcome the opportunity to discuss how my background can "
        "support your team.\n\n"
        f"Thank you for your consideration.\n\nSincerely,\n{candidate_name}"
    )


def evaluate_local_interview_answer(question: str, answer: str) -> str:
    normalized_answer = answer.strip()
    answer_words = re.findall(r"\b\w+\b", normalized_answer)
    lower_answer = normalized_answer.lower()
    star_terms = {"situation", "task", "action", "result"}
    star_matches = star_terms.intersection(lower_answer.split())
    rating = 4
    if len(answer_words) >= 40:
        rating += 2
    elif len(answer_words) >= 20:
        rating += 1
    if len(star_matches) >= 2:
        rating += 2
    if any(
        term in lower_answer for term in ("impact", "improved", "increased", "reduced")
    ):
        rating += 1
    rating = min(rating, 10)
    structure_feedback = (
        "The answer shows useful structure; make the situation, action, and result more explicit."
        if len(star_matches) < 3
        else "The answer follows a recognizable STAR structure."
    )
    return (
        f"Rating: {rating}/10. The response addresses the question with "
        f"{len(answer_words)} words. {structure_feedback} "
        "Strengthen it with one specific example, your individual contribution, "
        "and a measurable outcome. End by connecting that experience to the role."
    )


def get_spacy():
    global _nlp
    if _nlp is None:
        try:
            import spacy

            _nlp = spacy.load("en_core_web_sm")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"SpaCy load error: {e}")
            return None
    return _nlp


def get_zero_shot():
    global _zero_shot
    if _zero_shot is None:
        try:
            from transformers import pipeline

            _zero_shot = pipeline(
                "zero-shot-classification",
                model="typeform/distilbert-base-uncased-mnli",
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Transformers zero-shot load error: {e}")
            return None
    return _zero_shot


def get_sentence_model():
    global _sentence_model
    if _sentence_model is None:
        try:
            from sentence_transformers import SentenceTransformer

            try:
                _sentence_model = SentenceTransformer(
                    "all-MiniLM-L6-v2", local_files_only=True
                )
            except Exception:  # noqa: BLE001
                _sentence_model = SentenceTransformer("all-MiniLM-L6-v2")
        except Exception as e:  # noqa: BLE001
            logger.warning("Sentence-transformers load error: %s", e)
            return None
    return _sentence_model


_STAR_CONTINUATION_RE = re.compile(
    r"^(?:challenge|action|result|problem|solution|impact|approach|outcome|"
    r"tech\s*stack|technologies|tools|environment|responsibilities|"
    r"key\s+contributions|self[\s\-]*project)\s*(?:[:\-–—]|$)",
    re.IGNORECASE,
)
_NOISE_ENTRY_LINE_RE = re.compile(
    r"^(?:[\-–—•●*]*\s*)?(?:github\s+link|check\s+my\s+lo[cr]|live\s+demo|live\s+link|"
    r"demo\s+link|view\s+project|source\s+code|repository)\s*(?:[:\-–—].*)?$",
    re.IGNORECASE,
)
_SIDEBAR_CONTACT_RE = re.compile(
    r"^(?:email|phone|mobile|location|address|website)\s*(?:[:\s]|$)|"
    r"^(?:https?://)?(?:www\.)?(?:linkedin|github)\.com/|"
    r"^\+?\d[\d\s\-]{7,}$|"
    r"^\S+@\S+\.\S+$|"
    r"^\((?:full[\s\-]*stack|backend|frontend|python|web|software|data).*?\)$",
    re.IGNORECASE,
)
_SECONDARY_EDU_RE = re.compile(
    r"\b(?:10th|12th|class\s*(?:x|xii|10|12)|senior\s+secondary|higher\s+secondary|"
    r"high\s*school|intermediate|matriculation|cbse|icse)\b",
    re.IGNORECASE,
)
_PLUS_CODE_RE = re.compile(r"\b[A-Z0-9]{4,8}\+[A-Z0-9]{2,}\b")

_DOMAIN_ROLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Full Stack Web Developer": (
        "full stack",
        "fullstack",
        "backend",
        "back-end",
        "frontend",
        "front-end",
        "web developer",
        "python developer",
        ".net developer",
        "dotnet developer",
        "software engineer",
        "software developer",
    ),
    "Data Scientist / ML Engineer": (
        "data scientist",
        "data analyst",
        "data analytics",
        "machine learning",
        "ml engineer",
        "ai engineer",
        "business intelligence",
    ),
    "UI/UX Designer": (
        "ui/ux",
        "ui ux",
        "ux designer",
        "ui designer",
        "product designer",
    ),
    "Mechanical Design Engineer": (
        "mechanical",
        "cad engineer",
        "design engineer",
        "autocad",
        "solidworks",
    ),
    "Human Resources (HR) Executive": (
        "human resources",
        "hr executive",
        "talent acquisition",
        "recruiter",
        "customer support",
        "technical support",
    ),
}

_DOMAIN_STACK_SKILLS: dict[str, set[str]] = {
    "Full Stack Web Developer": {
        "python",
        "django",
        "django rest framework",
        "flask",
        "fastapi",
        "javascript",
        "typescript",
        "react",
        "next.js",
        "angular",
        "vue.js",
        "node.js",
        "express.js",
        "html5",
        "css3",
        "tailwind css",
        "bootstrap",
        "c#",
        ".net",
        "asp.net core",
        "asp.net mvc",
        "ado.net",
        "entity framework",
        "linq",
        "sql server",
        "razor pages",
        "ajax",
        "jquery",
        "firebase",
        "mysql",
        "postgresql",
        "mongodb",
        "redis",
        "celery",
        "rest apis",
        "jwt",
        "docker",
        "microservices",
        "azure",
        "git",
    },
    "Data Scientist / ML Engineer": {
        "python",
        "pandas",
        "numpy",
        "scikit-learn",
        "tensorflow",
        "pytorch",
        "machine learning",
        "deep learning",
        "matplotlib",
        "seaborn",
        "scipy",
        "statistics",
        "excel",
        "power bi",
        "tableau",
        "sql",
        "ml.net",
    },
    "UI/UX Designer": {
        "figma",
        "adobe xd",
        "user research",
        "wireframing",
        "prototyping",
        "html/css basics",
    },
    "Mechanical Design Engineer": {
        "autocad",
        "solidworks",
        "thermodynamics",
        "manufacturing processes",
    },
    "Human Resources (HR) Executive": {
        "talent acquisition",
        "employee relations",
        "payroll management",
        "labour laws",
        "communication",
    },
}


def _parse_sections_impl(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current_key: str | None = None
    in_edu_sublist = False
    for idx, line in enumerate(lines):
        cleaned_heading = (
            re.sub(r"\s+", " ", re.sub(r"[:\-\s]+$", "", line)).strip().lower()
        )
        # Keep nested Title-Case "Projects:" coursework notes inside education
        if (
            current_key == "education"
            and cleaned_heading in {"projects", "notable projects"}
            and line.rstrip().endswith(":")
            and not line.isupper()
        ):
            in_edu_sublist = True
            continue
        if cleaned_heading in _SECTION_ALIASES:
            in_edu_sublist = False
            current_key = _SECTION_ALIASES[cleaned_heading]
            sections.setdefault(current_key, [])
            continue
        if in_edu_sublist:
            # Resume real education entries after nested "Projects:" coursework sub-bullets
            if (
                _DEGREE_LINE_RE.search(line)
                or _SECONDARY_EDU_RE.search(line)
                or _INSTITUTION_LINE_RE.search(line)
            ):
                in_edu_sublist = False
            else:
                continue
        if ":" in line:
            prefix, rest = line.split(":", 1)
            prefix_key = prefix.strip().lower()
            if prefix_key in _SECTION_ALIASES and rest.strip():
                if current_key == "education" and prefix_key == "projects":
                    continue
                current_key = _SECTION_ALIASES[prefix_key]
                sections.setdefault(current_key, []).append(rest.strip())
                continue
        # Stop bottom-rendered 2-column sidebar contact blocks from leaking into education/certs
        if current_key in {"education", "certifications", "achievements"}:
            if _SIDEBAR_CONTACT_RE.match(line):
                current_key = "sidebar"
                sections.setdefault(current_key, [])
                continue
            if idx + 2 < len(lines) and (
                _SIDEBAR_CONTACT_RE.match(lines[idx + 1])
                or _SIDEBAR_CONTACT_RE.match(lines[idx + 2])
            ):
                current_key = "sidebar"
                sections.setdefault(current_key, [])
                continue
        if current_key is not None:
            sections[current_key].append(line)
    return sections


def _clean_candidate_line(line: str) -> list[str]:
    if _PLUS_CODE_RE.search(line):
        return []
    if re.search(
        r"\b(?:lane\s+no|sector\s+\d+|near\s+\w+|petrol\s+pump|pin\s*code)\b",
        line,
        re.IGNORECASE,
    ):
        return []
    stripped_contacts = re.sub(r"\S+@\S+", " ", line)
    stripped_contacts = re.sub(
        r"(?:https?://)?(?:www\.)?(?:linkedin|github)\.com\S*|harshkesharwani\.vercel\.app\S*",
        " ",
        stripped_contacts,
        flags=re.IGNORECASE,
    )
    stripped_contacts = re.sub(r"\+?\d[\d\s\-()]{6,}", " ", stripped_contacts)
    results: list[str] = []
    for part in re.split(r"\s*[|•●—–◇]\s*|\s+-\s+|,", stripped_contacts):
        part_clean = re.sub(r"\s+John\s+Doe$", "", part.strip(), flags=re.IGNORECASE)
        part_clean = re.sub(r"[^A-Za-z\s'.]", " ", part_clean).strip()
        part_clean = re.sub(r"\s+", " ", part_clean)
        if part_clean:
            results.append(part_clean.title() if part_clean.isupper() else part_clean)
    return results


class LocalNLPResumeParser:
    """Offline NLP parser combining regex heuristics, SpaCy NER, and embeddings."""

    def __init__(self, text: str):
        self.text = _normalize_pdf_text(text)
        self.text_lower = self.text.lower()
        self.lines = [line.strip() for line in self.text.split("\n") if line.strip()]
        self.sections = self._parse_sections()
        self.nlp = get_spacy()
        # Only run SpaCy on the top header/summary region by default for speed & accuracy
        self.doc = self.nlp(self.text[:2500]) if self.nlp and self.text else None

    def _parse_sections(self) -> dict[str, list[str]]:
        return _parse_sections_impl(self.lines)

    @staticmethod
    def _is_plausible_person_name(candidate: str) -> bool:
        clean = re.sub(r"\s+", " ", candidate).strip()
        if not (3 <= len(clean) <= 45):
            return False
        if re.search(r"[@/\d]", clean):
            return False
        words = [w.strip(".,") for w in clean.split() if w.strip(".,")]
        if not (1 <= len(words) <= 4):
            return False
        if len(words) == 1 and len(words[0]) < 4:
            return False
        for w in words:
            if not re.fullmatch(r"[A-Za-z][A-Za-z'.]*", w):
                return False
            if w.lower() in _NON_NAME_WORDS:
                return False
        return True

    def _pick_name_from_lines(self, lines: list[str]) -> str | None:
        candidates: list[str] = []
        raw_parts_per_line: list[list[str]] = []
        for line in lines:
            heading_check = re.sub(r"[:\-\s]+$", "", line).strip().lower()
            if (
                heading_check in _SECTION_ALIASES
                or _DEGREE_LINE_RE.search(line)
                or _INSTITUTION_LINE_RE.search(line)
                or _SECONDARY_EDU_RE.search(line)
                or re.search(r"\b(?:cgpa|gpa)\b", line, re.IGNORECASE)
            ):
                continue
            parts = _clean_candidate_line(line)
            if parts:
                raw_parts_per_line.append(parts)
                candidates.extend(parts)

        # Combine consecutive single-word lines (2 to 4 words: e.g. "Harsh" + "Kesharwani" or "Suniksha" + "Ben" + "Patel")
        merged_singles: list[str] = []
        run: list[str] = []
        for part_group in raw_parts_per_line:
            w = part_group[0]
            if len(w.split()) == 1:
                run.append(w)
            else:
                if len(run) >= 2:
                    for span in (4, 3, 2):
                        if len(run) >= span:
                            cand = " ".join(run[:span])
                            if self._is_plausible_person_name(cand):
                                merged_singles.append(cand)
                run = []
        if len(run) >= 2:
            for span in (4, 3, 2):
                if len(run) >= span:
                    cand = " ".join(run[:span])
                    if self._is_plausible_person_name(cand):
                        merged_singles.append(cand)

        # 1. Deterministic 2-4 word name
        for cand in [*candidates, *merged_singles]:
            words = cand.split()
            if 2 <= len(words) <= 4 and self._is_plausible_person_name(cand):
                return cand.title()

        # 2. SpaCy NER over cleaned candidate lines
        if self.nlp and candidates:
            header_doc = self.nlp("\n".join(candidates[:8]))
            for ent in header_doc.ents:
                if ent.label_ == "PERSON" and self._is_plausible_person_name(ent.text):
                    return re.sub(r"\s+", " ", ent.text).strip().title()

        # 3. Single-word fallback
        for cand in candidates:
            if self._is_plausible_person_name(cand):
                return cand.title()
        return None

    def extract_name(self) -> str:
        # 1. Check strict top header before major narrative sections (Summary/Skills/Experience/Projects)
        top_header_lines: list[str] = []
        first_heading = (
            re.sub(r"[:\-\s]+$", "", self.lines[0]).strip().lower()
            if self.lines
            else ""
        )
        for line in self.lines[:10]:
            heading_check = re.sub(r"[:\-\s]+$", "", line).strip().lower()
            if heading_check in _SECTION_ALIASES:
                break
            top_header_lines.append(line)

        if top_header_lines:
            picked = self._pick_name_from_lines(top_header_lines)
            if picked:
                return picked

        # 2. LinkedIn Profile.pdf format: Contact/Top Skills/Certifications precede Name + Title + Summary
        if first_heading in {
            "contact",
            "top skills",
            "certifications",
            "summary",
            "professional summary",
        }:
            # Scan lines before Experience/Projects/Education; skip URLs/cert titles
            pre_body: list[str] = []
            for line in self.lines[:45]:
                heading_check = re.sub(r"[:\-\s]+$", "", line).strip().lower()
                if heading_check in {
                    "summary",
                    "professional summary",
                    "experience",
                    "projects",
                    "education",
                }:
                    if heading_check == "summary" and pre_body:
                        break
                    if heading_check != "summary":
                        break
                if len(line.split()) <= 4 and "|" not in line and ":" not in line:
                    pre_body.append(line)
            # Prefer a 2-3 word candidate near the bottom of pre_body (LinkedIn puts Name right above Title/Summary)
            for line in reversed(pre_body):
                picked = self._pick_name_from_lines([line])
                if picked and len(picked.split()) >= 2:
                    return picked

        # 3. Two-column bottom-sidebar format: Name appears near end right above Role/Email/Phone
        tail_lines = self.lines[-14:] if len(self.lines) > 10 else self.lines
        sidebar_idx = next(
            (i for i, ln in enumerate(tail_lines) if _SIDEBAR_CONTACT_RE.match(ln)),
            None,
        )
        if sidebar_idx is not None:
            window = list(reversed(tail_lines[max(0, sidebar_idx - 4) : sidebar_idx]))
            picked = self._pick_name_from_lines(window)
            if picked:
                return picked

        picked_tail = self._pick_name_from_lines(tail_lines)
        if picked_tail:
            return picked_tail

        return "Student"

    def extract_skills(self) -> list[str]:
        found_by_key: dict[str, str] = {}

        def add_skill(raw_skill: str) -> None:
            canonical = _canonicalize_skill(raw_skill)
            if not canonical:
                return
            key = canonical.casefold()
            if key not in found_by_key:
                found_by_key[key] = canonical

        # 1. Rich regex taxonomy matching (handles React.js, Next.js, C++, REST APIs, etc.)
        for canonical_name, pattern in _SKILL_TAXONOMY:
            if re.search(pattern, self.text_lower):
                add_skill(canonical_name)
        for canonical_name, pattern in _CONTEXT_SENSITIVE_SKILLS:
            if re.search(pattern, self.text, flags=re.IGNORECASE):
                add_skill(canonical_name)

        # 2. Match against database RoleSkill & CourseRecommendation catalog
        catalog_skills: set[str] = set()
        for role in CareerRole.objects.prefetch_related("skills").all():
            for skill_obj in role.skills.all():
                catalog_skills.add(skill_obj.skill_name)
        for skill_name in CourseRecommendation.objects.values_list(
            "skill_name", flat=True
        ):
            if skill_name:
                catalog_skills.add(skill_name)

        for skill in catalog_skills:
            if re.search(r"\b" + re.escape(skill.lower()) + r"\b", self.text_lower):
                add_skill(skill)

        # 3. Semantic fallback against catalog skills only if very few skills matched directly
        if len(found_by_key) < 3 and self.doc and catalog_skills:
            stops = {"The", "And", "For", "With", "This", "That", "Are", "Was"}
            chunks = [
                chunk.text.strip()
                for chunk in self.doc.noun_chunks
                if 1 <= len(chunk.text.split()) <= 4
                and chunk.text.title() not in stops
                and not re.search(r"\d", chunk.text)
            ]
            for matched in self._semantic_skill_matches(chunks, catalog_skills):
                add_skill(matched)

        return sorted(found_by_key.values(), key=str.casefold)[:40]

    def _semantic_skill_matches(
        self, candidates: list[str], catalog_skills: set[str]
    ) -> set[str]:
        model = get_sentence_model()
        if not model or not candidates or not catalog_skills:
            return set()
        try:
            skill_list = sorted(catalog_skills, key=str.casefold)
            embeddings = model.encode(
                candidates + skill_list,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            candidate_vectors = embeddings[: len(candidates)]
            skill_vectors = embeddings[len(candidates) :]
            matches = set()
            for _candidate, candidate_vector in zip(candidates, candidate_vectors):
                scores = [
                    sum(
                        left * right
                        for left, right in zip(candidate_vector, skill_vector)
                    )
                    for skill_vector in skill_vectors
                ]
                best_index = max(range(len(scores)), key=scores.__getitem__)
                if scores[best_index] >= 0.68:
                    matches.add(_canonicalize_skill(skill_list[best_index]))
            return matches
        except Exception as e:  # noqa: BLE001
            logger.warning("Semantic skill extraction error: %s", e)
            return set()

    def determine_roles(self, skills: list[str]) -> list[str]:
        roles = list(CareerRole.objects.prefetch_related("skills").all())
        if not roles:
            return ["Software Engineer", "Data Analyst"]

        normalized_skills = {_canonicalize_skill(s).casefold() for s in skills if s}
        header_and_summary = " ".join(
            self.lines[:10]
            + self.lines[-8:]
            + self.sections.get("summary", [])
            + self.sections.get("experience", [])[:6]
        ).lower()
        ml_probs = predict_role_probabilities(self.text, skills)

        scored_roles: list[tuple[float, str]] = []
        max_overlap_ratio = 0.0

        for role in roles:
            role_skills = [
                _canonicalize_skill(s.skill_name).casefold() for s in role.skills.all()
            ]
            # Avoid letting lone generic "Project Management" push non-mechanical resumes into Mechanical Engineering
            if role.title == "Mechanical Design Engineer":
                has_cad_domain = bool(
                    normalized_skills
                    & {
                        "autocad",
                        "solidworks",
                        "thermodynamics",
                        "manufacturing processes",
                    }
                )
                effective_role_skills = (
                    role_skills
                    if has_cad_domain
                    else [s for s in role_skills if s != "project management"]
                )
            else:
                effective_role_skills = role_skills

            if effective_role_skills:
                overlap_count = sum(
                    1 for rs in effective_role_skills if rs in normalized_skills
                )
                overlap_ratio = overlap_count / len(effective_role_skills)
            else:
                overlap_ratio = 0.0
            max_overlap_ratio = max(max_overlap_ratio, overlap_ratio)

            # Domain keyword & extended skill family alignment
            kw_phrases = _DOMAIN_ROLE_KEYWORDS.get(role.title, ())
            kw_hit = 1.0 if any(kw in header_and_summary for kw in kw_phrases) else 0.0
            domain_set = _DOMAIN_STACK_SKILLS.get(role.title, set())
            domain_hits = len(normalized_skills & domain_set)
            domain_ratio = min(1.0, domain_hits / 6.0) if domain_set else 0.0

            ml_prob = ml_probs.get(role.title, 0.0)
            combined = (
                (overlap_ratio * 0.36)
                + (ml_prob * 0.42)
                + (domain_ratio * 0.14)
                + (kw_hit * 0.14)
            )
            scored_roles.append((combined, role.title))

        # Add light semantic similarity tie-breaker when available
        model = get_sentence_model()
        if model and self.text:
            try:
                candidate_snippet = (
                    " ".join(self.sections.get("summary", []))
                    + " Skills: "
                    + ", ".join(skills)
                ).strip() or self.text[:1500]
                role_texts = [
                    f"{role.title}: {', '.join(s.skill_name for s in role.skills.all())}"
                    for role in roles
                ]
                embeddings = model.encode(
                    [candidate_snippet, *role_texts],
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
                cand_vec = embeddings[0]
                updated_scores: list[tuple[float, str]] = []
                for (base_score, title), role_vec in zip(scored_roles, embeddings[1:]):
                    sim = sum(left * right for left, right in zip(cand_vec, role_vec))
                    updated_scores.append((base_score + max(0.0, sim) * 0.08, title))
                scored_roles = updated_scores
            except Exception as e:  # noqa: BLE001
                logger.warning("Semantic role classification error: %s", e)

        if (
            max_overlap_ratio > 0
            or ml_probs
            or any(score > 0.08 for score, _ in scored_roles)
        ):
            scored_roles.sort(key=lambda item: (-item[0], item[1].casefold()))
            return [title for _, title in scored_roles[:5]]

        # Last-resort zero-shot fallback only when no skill/ML/semantic signal matched
        candidate_labels = [r.title for r in roles]
        classifier = get_zero_shot()
        if classifier and self.text:
            try:
                result = classifier(self.text[:2000], candidate_labels)
                top_roles = result.get("labels", [])[:5]
                if top_roles:
                    return top_roles
            except Exception as e:  # noqa: BLE001
                logger.warning("Zero-shot role classification error: %s", e)

        return candidate_labels[:5]

    def find_gaps_and_courses(self, top_role: str, current_skills: list[str]):
        try:
            role_obj = CareerRole.objects.get(title=top_role)
            required = [
                _canonicalize_skill(name)
                for name in role_obj.skills.values_list("skill_name", flat=True)
            ]
        except CareerRole.DoesNotExist:
            required = [
                _canonicalize_skill(name)
                for name in RoleSkill.objects.values_list("skill_name", flat=True)
                .distinct()
                .order_by("skill_name")[:10]
            ]
            if not required:
                required = ["Communication", "Problem Solving"]

        current = [
            _canonicalize_skill(skill)
            for skill in current_skills
            if skill and skill.strip()
        ]
        current_normalized = {skill.casefold() for skill in current}
        missing = [
            skill for skill in required if skill.casefold() not in current_normalized
        ]

        if current and missing:
            model = get_sentence_model()
            if model:
                try:
                    embeddings = model.encode(
                        current + missing,
                        normalize_embeddings=True,
                        show_progress_bar=False,
                    )
                    current_vectors = embeddings[: len(current)]
                    missing_vectors = embeddings[len(current) :]
                    semantically_missing = []
                    for skill, vector in zip(missing, missing_vectors):
                        similarity = max(
                            sum(
                                left * right
                                for left, right in zip(vector, current_vector)
                            )
                            for current_vector in current_vectors
                        )
                        if similarity < 0.80:
                            semantically_missing.append(skill)
                    missing = semantically_missing
                except Exception as e:  # noqa: BLE001
                    logger.warning("Semantic gap analysis error: %s", e)

        missing = missing[:5]
        gaps = [_canonicalize_skill(skill) for skill in missing]
        courses = []
        course_records = list(CourseRecommendation.objects.all())
        exact_courses = {
            _canonicalize_skill(course.skill_name).casefold(): course
            for course in course_records
        }
        semantic_courses = []
        for gap in missing:
            course = exact_courses.get(gap.casefold())
            if course:
                semantic_courses.append(course)

        unresolved_gaps = [
            gap for gap in missing if gap.casefold() not in exact_courses
        ]
        model = get_sentence_model() if unresolved_gaps and course_records else None
        if model and unresolved_gaps:
            try:
                course_skills = [course.skill_name for course in course_records]
                embeddings = model.encode(
                    unresolved_gaps + course_skills,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
                gap_vectors = embeddings[: len(unresolved_gaps)]
                course_vectors = embeddings[len(unresolved_gaps) :]
                for _gap, gap_vector in zip(unresolved_gaps, gap_vectors):
                    scores = [
                        sum(
                            left * right
                            for left, right in zip(gap_vector, course_vector)
                        )
                        for course_vector in course_vectors
                    ]
                    best_index = max(range(len(scores)), key=scores.__getitem__)
                    if scores[best_index] >= 0.60:
                        semantic_courses.append(course_records[best_index])
            except Exception as e:  # noqa: BLE001
                logger.warning("Semantic course matching error: %s", e)

        for course in semantic_courses[:5]:
            provider = course.provider or "Online Platform"
            courses.append(f"{provider}: {course.course_title}")
        return gaps, courses

    def generate_interview_qs(self, top_role: str) -> list[str]:
        questions = []
        try:
            role_obj = CareerRole.objects.get(title=top_role)
            questions = [q.question_text for q in role_obj.questions.all()][:5]
        except CareerRole.DoesNotExist:
            questions = [
                q.question_text for q in InterviewQuestion.objects.order_by("?")[:5]
            ]

        fallback_questions = [
            f"Which project best demonstrates your readiness for a {top_role} role?",
            f"How would you approach a difficult technical problem in a {top_role} role?",
            "Describe a measurable result you achieved and how you validated it.",
            "Tell me about a time you received difficult feedback and acted on it.",
            f"What would you learn first to become more effective as a {top_role}?",
        ]
        for question in fallback_questions:
            if len(questions) >= 5:
                break
            if question not in questions:
                questions.append(question)
        return questions[:5]

    def get_improvements(self, gaps: list[str]) -> list[str]:
        improvements = []
        evidence_text = " ".join(
            self.sections.get("projects", []) + self.sections.get("experience", [])
        ).lower()
        for gap in gaps:
            if gap.lower() in evidence_text:
                suggestion = (
                    f"Quantify the existing {gap} work with a concrete metric, tool, "
                    "and outcome in the relevant bullet."
                )
            else:
                suggestion = (
                    f"Add a project or experience bullet demonstrating {gap}, "
                    "including the approach, your contribution, and the result."
                )
            improvements.append(suggestion)

        general_suggestions = [
            "Start each experience and project bullet with a strong action verb and a measurable result.",
            "Add a concise professional summary that names your target role and strongest competencies.",
            "Use consistent dates, headings, and bullet formatting so the resume is easy to scan and parse.",
            "Move the most relevant skills and projects near the top of the resume for the target role.",
            "Replace generic claims with evidence such as scale, speed, quality, users, or business impact.",
        ]
        for suggestion in general_suggestions:
            if len(improvements) >= 5:
                break
            improvements.append(suggestion)
        return improvements[:5]

    def _extract_section(self, section_name: str) -> list[str]:
        canonical = _SECTION_ALIASES.get(section_name.lower(), section_name.lower())
        return list(self.sections.get(canonical, []))

    @staticmethod
    def _group_structured_entries(
        raw_lines: list[str], kind: str
    ) -> list[dict[str, str]]:
        """Group wrapped PDF lines and bullets into cohesive structured entry dicts."""
        if not raw_lines:
            return []

        entries: list[dict] = []
        current: dict | None = None

        def flush_current() -> None:
            nonlocal current
            if not current:
                return
            bullets = current.get("bullets", [])
            entry: dict[str, str] = {"title": current["title"]}
            if current.get("subtitle"):
                entry["tech_stack" if kind == "project" else "company"] = current[
                    "subtitle"
                ]
            if current.get("duration"):
                entry["duration"] = current["duration"]
            if bullets:
                entry["description"] = " ".join(bullets)
            entries.append(entry)
            current = None

        for line in raw_lines:
            is_bullet = bool(_BULLET_PREFIX_RE.match(line))
            clean_line = _BULLET_PREFIX_RE.sub("", line).strip()
            if not clean_line:
                continue
            if _NOISE_ENTRY_LINE_RE.match(clean_line) or clean_line.startswith("#"):
                continue

            # Strip trailing inline link/placeholder text (e.g. "– GitHub Link", "Check My LOR")
            clean_line = re.sub(
                r"\s*[–—\-]*\s*(?:github\s+link|check\s+my\s+lo[cr]|live\s+demo|live\s+link)$",
                "",
                clean_line,
                flags=re.IGNORECASE,
            ).strip()
            if not clean_line:
                continue

            # Attach "USED TECHNOLOGIES — ..." into subtitle instead of starting a new entry
            tech_prefix = re.match(
                r"^(?:used\s+technologies|technologies\s+used|tech\s*stack)\s*[:\-–—]\s*(.+)$",
                clean_line,
                re.IGNORECASE,
            )
            if tech_prefix and current is not None:
                tech_val = tech_prefix.group(1).strip()
                if tech_val:
                    current["subtitle"] = (
                        f"{current['subtitle']} · {tech_val}".strip(" ·")
                        if current.get("subtitle")
                        else tech_val
                    )
                continue

            # Treat STAR prefixes & explicit accomplishment labels ("UI/UX Optimization: ...") as bullets
            if current is not None and (
                _STAR_CONTINUATION_RE.match(clean_line)
                or re.match(
                    r"^(?!https?:)[A-Z][A-Za-z/& \-]{2,32}:\s+.{15,}$", clean_line
                )
            ):
                if (
                    clean_line.lower().replace("-", "").replace(" ", "")
                    == "selfproject"
                ):
                    current.setdefault("subtitle", "Self-Project")
                else:
                    current["bullets"].append(clean_line)
                continue

            # Standalone "(Remote)" / location badge
            if current is not None and clean_line.lower().strip(" /()") in {
                "remote",
                "hybrid",
                "on-site",
            }:
                if (
                    current.get("duration")
                    and "remote" not in current["duration"].lower()
                ):
                    current["duration"] = (
                        f"{current['duration']} ({clean_line.strip(' /()')})"
                    )
                elif not current.get("subtitle"):
                    current["subtitle"] = clean_line.strip(" /()")
                continue

            # Standalone location qualifier following header/duration before bullets
            if (
                current is not None
                and not current["bullets"]
                and re.fullmatch(
                    r"[A-Za-z]+(?:,\s*[A-Za-z]+)?(?:\s*\(Remote\))?",
                    clean_line,
                    re.IGNORECASE,
                )
                and len(clean_line) <= 30
            ):
                if not current.get("subtitle"):
                    current["subtitle"] = clean_line.strip(" /()")
                continue

            if is_bullet:
                if current is None:
                    current = {"title": clean_line, "bullets": []}
                else:
                    current["bullets"].append(clean_line)
                continue

            # Numbered continuation items inside an active description (e.g. "1. Responsive cards | ...")
            if (
                current is not None
                and current["bullets"]
                and re.match(r"^\d+\.\s+", clean_line)
                and not _DATE_RANGE_RE.search(clean_line)
            ):
                current["bullets"].append(clean_line)
                continue

            # Wrapped continuation of a bullet sentence (never swallow a new role/project header)
            if (
                current is not None
                and current["bullets"]
                and not _DATE_RANGE_RE.search(clean_line)
                and "|" not in clean_line
                and not re.search(
                    r"(?:github|gitlab)\.com/\S+", clean_line, re.IGNORECASE
                )
                and not re.search(
                    r"\s+[—–]\s+.*\b(?:intern|developer|engineer|analyst|manager|trainee|consultant)\b",
                    clean_line,
                    re.IGNORECASE,
                )
                and (clean_line[0].islower() or current["bullets"][-1][-1] not in ".!?")
            ):
                current["bullets"][-1] = f"{current['bullets'][-1]} {clean_line}"
                continue

            # Experience / project role subtitle pair line (e.g. "CODESOFT, Virtual" -> "Data Science Intern", "RESTAURANT..." -> "Flask Developer")
            if (
                current is not None
                and not current["bullets"]
                and not current.get("subtitle")
                and not _DATE_RANGE_RE.search(clean_line)
                and "|" not in clean_line
                and "." not in clean_line
                and 1 <= len(clean_line.split()) <= 5
                and (
                    kind == "experience"
                    or (
                        kind == "project"
                        and re.search(
                            r"\b(?:developer|engineer|architect|lead|intern|scientist|analyst)\b",
                            clean_line,
                            re.IGNORECASE,
                        )
                    )
                )
            ):
                current["subtitle"] = clean_line
                continue

            # Standalone date range following a role header
            if (
                current is not None
                and not current["bullets"]
                and not current.get("duration")
                and _DATE_RANGE_RE.search(clean_line)
                and len(clean_line) <= 65
            ):
                current["duration"] = clean_line
                continue

            # Narrative prose line immediately following a short/titled header starts description bullets
            if (
                current is not None
                and not _DATE_RANGE_RE.search(clean_line)
                and "|" not in clean_line
                and len(clean_line.split()) >= 6
                and not clean_line.isupper()
                and (
                    clean_line.endswith((".", ":", "—", "-"))
                    or re.match(
                        r"^(?:this|in this|the|a|an|built|developed|engineered|designed|implemented|created|worked)\b",
                        clean_line,
                        re.IGNORECASE,
                    )
                )
            ):
                if current["bullets"] and current["bullets"][-1][-1] not in ".!?:—-":
                    current["bullets"][-1] = f"{current['bullets'][-1]} {clean_line}"
                else:
                    current["bullets"].append(clean_line)
                continue

            # Ignore stray single-letter wrap fragments (e.g. broken heading "PROJECT" / "S")
            if len(clean_line) <= 2 and clean_line.isalpha():
                continue

            # Wrapped header continuation before bullets start
            if (
                current is not None
                and not current["bullets"]
                and "|" not in clean_line
                and len(clean_line.split()) <= 5
                and (
                    clean_line.lower().endswith("demo")
                    or clean_line.lower() in {"css", "mysql"}
                    or re.fullmatch(r"[A-Za-z]+\s+\d{4}", clean_line)
                    or clean_line.lower()
                    in {"intern", "developer", "engineer", "trainee"}
                )
            ):
                cleaned_cont = re.sub(
                    r"\bLive Demo\b", "", clean_line, flags=re.IGNORECASE
                ).strip()
                if cleaned_cont:
                    if current.get("subtitle"):
                        current["subtitle"] = (
                            f"{current['subtitle']} {cleaned_cont}".strip()
                        )
                    else:
                        current["title"] = f"{current['title']} {cleaned_cont}".strip()
                continue

            # Otherwise, start a new cohesive entry
            flush_current()
            # Clean trailing github/url slugs from project title lines
            header_source = re.sub(
                r"\s+(?:https?://)?(?:github|gitlab)\.com/\S+$",
                "",
                clean_line,
                flags=re.IGNORECASE,
            ).strip()
            date_match = _DATE_RANGE_RE.search(header_source)
            duration = ""
            header_text = header_source
            if date_match:
                duration = date_match.group(0).strip()
                header_text = (
                    header_source[: date_match.start()].strip(" |-–—")
                    or header_source[date_match.end() :].strip(" |-–—")
                    or header_source
                )

            if "|" in header_text:
                parts = [p.strip() for p in header_text.split("|") if p.strip()]
                title = parts[0]
                subtitle = " · ".join(parts[1:]) if len(parts) > 1 else ""
                subtitle = re.sub(
                    r"\bLive Demo\b", "", subtitle, flags=re.IGNORECASE
                ).strip(" ·")
            else:
                title = re.sub(
                    r"\bLive Demo\b", "", header_text, flags=re.IGNORECASE
                ).strip()
                subtitle = ""

            current = {
                "title": title,
                "subtitle": subtitle,
                "duration": duration,
                "bullets": [],
            }

        flush_current()
        return entries

    def extract_summary(self) -> str:
        summary_lines = self.sections.get("summary", [])
        return (
            " ".join(summary_lines)
            if summary_lines
            else "No professional summary detected."
        )

    def extract_projects(self) -> list[dict[str, str]]:
        return self._group_structured_entries(
            self.sections.get("projects", []), kind="project"
        )

    def extract_experience(self) -> list[dict[str, str]]:
        return self._group_structured_entries(
            self.sections.get("experience", []), kind="experience"
        )

    def extract_academic_records(self) -> list[dict]:
        edu_lines = [
            _BULLET_PREFIX_RE.sub("", line).strip()
            for line in self.sections.get("education", [])
            if line.strip()
            and not re.match(
                r"^(?:certifications|relevant\s+coursework|stream|extracurricular|notable\s+projects)\s*:",
                line.strip(),
                re.IGNORECASE,
            )
        ]
        if not edu_lines:
            return []

        records: list[dict] = []
        current_degree = ""
        current_institution = ""
        current_year: int | None = None
        current_cgpa = 0.0

        def flush_record() -> None:
            nonlocal current_degree, current_institution, current_year, current_cgpa
            if not (current_degree or current_institution):
                return
            records.append(
                {
                    "degree": (current_degree or "Degree")[:150],
                    "institution": (current_institution or "Institution")[:200],
                    "graduation_year": current_year
                    if current_year is not None
                    else 2024,
                    "cgpa": current_cgpa,
                }
            )
            current_degree = ""
            current_institution = ""
            current_year = None
            current_cgpa = 0.0

        for line in edu_lines:
            if _SIDEBAR_CONTACT_RE.match(line):
                break

            line_cgpa = 0.0
            cgpa_match = re.search(
                r"(?:cgpa|gpa)\s*[:\-]?\s*(\d+(?:\.\d+)?)(?:\s*/\s*(?:10|4(?:\.0)?))?",
                line,
                re.IGNORECASE,
            )
            if not cgpa_match:
                cgpa_match = re.search(
                    r"\b(\d+(?:\.\d+)?)\s*(?:/\s*(?:10|4(?:\.0)?)\s*)?(?:cgpa|gpa)\b",
                    line,
                    re.IGNORECASE,
                )
            if not cgpa_match:
                cgpa_match = re.search(r"\b(\d+(?:\.\d+)?)\s*/\s*10\b", line)
            if cgpa_match:
                try:
                    parsed_cgpa = round(float(cgpa_match.group(1)), 2)
                    if 0.0 < parsed_cgpa <= 10.0:
                        line_cgpa = parsed_cgpa
                except ValueError:
                    pass

            year_matches = re.findall(r"\b((?:19|20)\d{2})\b|'([2-9]\d)\b", line)
            resolved_years = [
                int(full) if full else 2000 + int(short) for full, short in year_matches
            ]
            line_year: int | None = resolved_years[-1] if resolved_years else None

            # Strip inline CGPA / percentage / year / date range annotations cleanly
            clean_part = re.sub(
                r"(?:cumulative\s+)?(?:cgpa|gpa)\s*[:\-]?\s*\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)?",
                "",
                line,
                flags=re.IGNORECASE,
            )
            clean_part = re.sub(
                r"\b\d+(?:\.\d+)?\s*(?:/\s*\d+(?:\.\d+)?\s*)?(?:cgpa|gpa)\b",
                "",
                clean_part,
                flags=re.IGNORECASE,
            )
            clean_part = re.sub(
                r"\(?\s*(?:graduated|expected(?:\s+graduation)?|class of)\s*[:\-]?\s*(?:(?:[A-Za-z]+|\d{1,2}/)\s*)?\d{4}\s*\)?",
                "",
                clean_part,
                flags=re.IGNORECASE,
            )
            clean_part = _DATE_RANGE_RE.sub("", clean_part)
            clean_part = re.sub(r"\b\d+(?:\.\d+)?%", "", clean_part)
            clean_part = re.sub(r"\(\s*\)", "", clean_part)
            clean_part = re.sub(r"\s{2,}", " ", clean_part).strip(" ,|-–—·")
            if not clean_part:
                if line_cgpa:
                    current_cgpa = line_cgpa
                if line_year is not None:
                    current_year = line_year
                continue

            has_degree = bool(_DEGREE_LINE_RE.search(clean_part))
            has_secondary = bool(_SECONDARY_EDU_RE.search(clean_part))
            has_inst = bool(_INSTITUTION_LINE_RE.search(clean_part))

            # Join wrapped degree lines ("Bachelor of Technology in" -> "Computer Science")
            if (
                current_degree
                and not has_degree
                and not has_secondary
                and not has_inst
                and current_year is None
                and current_degree.lower().rstrip().endswith(("in", "of", "and"))
            ):
                current_degree = f"{current_degree} {clean_part}".strip()
                if line_cgpa:
                    current_cgpa = line_cgpa
                if line_year is not None:
                    current_year = line_year
                continue

            # Join wrapped institution lines (e.g. "Corporate Institute of Science and" -> "Technology, Bhopal")
            if (
                current_institution
                and not current_degree
                and not has_degree
                and not has_secondary
                and current_year is None
                and (
                    current_institution.lower().endswith(("and", "of", "the", ","))
                    or clean_part[0].islower()
                    or clean_part.lower().startswith(
                        ("technology", "school", "science")
                    )
                )
            ):
                current_institution = f"{current_institution} {clean_part}".strip()
                if line_cgpa:
                    current_cgpa = line_cgpa
                if line_year is not None:
                    current_year = line_year
                continue
            if (
                current_degree
                and _SECONDARY_EDU_RE.search(current_degree)
                and current_year is None
                and clean_part.lower().startswith(("school", "college", "academy"))
            ):
                current_degree = f"{current_degree} {clean_part}".strip()
                if line_cgpa:
                    current_cgpa = line_cgpa
                if line_year is not None:
                    current_year = line_year
                continue

            # Single line containing both Degree and Institution separated by dash, pipe, or comma
            # Only split when the institution segment is not purely a location tail (e.g. "- India", ", Bhopal, Madhya")
            if (
                (has_degree or has_secondary)
                and has_inst
                and re.search(r"\s+[—–-]\s+|\s*\|\s*|,\s+", clean_part)
            ):
                sep_pattern = (
                    r"\s+[—–-]\s+|\s*\|\s*"
                    if re.search(r"\s+[—–-]\s+|\s*\|\s*", clean_part)
                    else r",\s+"
                )
                parts = re.split(sep_pattern, clean_part, maxsplit=1)
                p0, p1 = parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""
                p0_is_edu = bool(_INSTITUTION_LINE_RE.search(p0))
                p1_is_edu = bool(
                    _DEGREE_LINE_RE.search(p1)
                    or _SECONDARY_EDU_RE.search(p1)
                    or _INSTITUTION_LINE_RE.search(p1)
                )
                if p0_is_edu and (
                    _DEGREE_LINE_RE.search(p1) or _SECONDARY_EDU_RE.search(p1)
                ):
                    flush_record()
                    current_institution, current_degree = p0, p1
                    if line_cgpa:
                        current_cgpa = line_cgpa
                    if line_year is not None:
                        current_year = line_year
                    continue
                if (
                    _DEGREE_LINE_RE.search(p0) or _SECONDARY_EDU_RE.search(p0)
                ) and p1_is_edu:
                    flush_record()
                    current_degree, current_institution = p0, p1
                    if line_cgpa:
                        current_cgpa = line_cgpa
                    if line_year is not None:
                        current_year = line_year
                    continue

            if has_degree or has_secondary:
                if (current_degree or current_institution) and (
                    current_year is not None or (current_degree and current_institution)
                ):
                    flush_record()
                current_degree = clean_part
            elif has_inst:
                if (
                    current_institution and (current_degree or current_year is not None)
                ) or (current_degree and current_institution):
                    flush_record()
                current_institution = clean_part
            elif (
                current_degree
                and not current_institution
                and not _DATE_RANGE_RE.fullmatch(clean_part)
                and not re.fullmatch(
                    r"(?:[A-Za-z]+\s+)?\d{4}\s*[–—\-]\s*(?:[A-Za-z]+\s+)?\d{4}",
                    clean_part,
                )
            ):
                current_institution = clean_part

            if line_cgpa:
                current_cgpa = line_cgpa
            if line_year is not None:
                current_year = line_year

        flush_record()

        if not records and edu_lines:
            records.append(
                {
                    "degree": " ".join(edu_lines)[:150],
                    "institution": "Institution",
                    "graduation_year": 2024,
                    "cgpa": 0.0,
                }
            )

        # Put primary university degree(s) before secondary/high-school records
        records.sort(
            key=lambda r: (
                1
                if _SECONDARY_EDU_RE.search(r["degree"])
                or _SECONDARY_EDU_RE.search(r["institution"])
                else 0
            )
        )
        return records
