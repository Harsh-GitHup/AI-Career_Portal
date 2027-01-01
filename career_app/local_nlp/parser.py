"""Offline NLP resume parser combining regex heuristics, classifier, and optional ML."""

import logging
import re

from ..local_nlp_trainer import predict_role_probabilities
from ..models import CareerRole, CourseRecommendation
from . import models as _nlp_models
from .constants import (
    _BULLET_PREFIX_RE,
    _CONTEXT_SENSITIVE_SKILLS,
    _DATE_RANGE_RE,
    _DEGREE_LINE_RE,
    _DOMAIN_ROLE_KEYWORDS,
    _DOMAIN_STACK_SKILLS,
    _INSTITUTION_LINE_RE,
    _NOISE_ENTRY_LINE_RE,
    _NON_NAME_WORDS,
    _ROLE_BLOCKED_WORDS,
    _ROLE_NOUN_WORDS,
    _ROLE_PREFIX_NOISE,
    _ROLE_PRESERVE_CASE_TOKENS,
    _ROLE_TITLE_ALIASES,
    _SECONDARY_EDU_RE,
    _SECTION_ALIASES,
    _SIDEBAR_CONTACT_RE,
    _SKILL_TAXONOMY,
    _STAR_CONTINUATION_RE,
)
from .normalization import (
    _canonicalize_skill,
    _clean_candidate_line,
    _normalize_pdf_text,
)
from .sections import _parse_sections_impl

logger = logging.getLogger(__name__)


def _format_role_title(words: list[str]) -> str:
    formatted: list[str] = []
    for word in words:
        lower = word.lower()
        if lower in _ROLE_PRESERVE_CASE_TOKENS:
            formatted.append(_ROLE_PRESERVE_CASE_TOKENS[lower])
        elif "/" in word:
            formatted.append(
                "/".join(
                    _ROLE_PRESERVE_CASE_TOKENS.get(p.lower(), p.capitalize())
                    for p in word.split("/")
                )
            )
        else:
            formatted.append(word.capitalize())
    return " ".join(formatted)


def normalize_discovered_role(
    raw_title: str, existing_titles: list[str] | set[str] | None = None
) -> str | None:
    """Validate and normalize a candidate career role title from a resume or LLM."""
    if not raw_title or not isinstance(raw_title, str):
        return None

    clean = re.sub(r"[\r\n\t]+", " ", raw_title)
    clean = re.sub(
        r"^\s*(?:seeking\s+(?:a|an)\s+|target\s+role\s*[:\-]\s*)",
        "",
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(
        r"\s+(?:role|position|opportunity)\s*$", "", clean, flags=re.IGNORECASE
    )
    clean = re.sub(r"\s+", " ", clean).strip(" |,;:()[]{}\"'•●-–—")
    if not (5 <= len(clean) <= 60):
        return None
    if re.search(r"[@\d]|https?://|www\.|\.com\b", clean, re.IGNORECASE):
        return None
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9/+#&.\-\s]*", clean):
        return None

    # Strip leading seniority/fluff prefixes while keeping meaningful domain words
    words = [w.strip(".,") for w in clean.split() if w.strip(".,")]
    while words and words[0].lower().rstrip(".") in _ROLE_PREFIX_NOISE:
        words.pop(0)
    while (
        words
        and words[-1].lower().rstrip(".") in {"intern", "trainee", "fresher"}
        and len(words) > 2
    ):
        words.pop()
    if not (1 <= len(words) <= 5):
        return None

    lower_tokens = {
        part for w in words for part in re.split(r"[/\-&]", w.lower()) if part
    }
    if lower_tokens & _ROLE_BLOCKED_WORDS:
        return None
    if not (lower_tokens & _ROLE_NOUN_WORDS):
        return None
    if len(words) == 1 and words[0].lower() not in {"sdet"}:
        return None

    collapsed = re.sub(r"\s+", " ", " ".join(words)).strip()
    alias_key = re.sub(
        r"\s+", " ", collapsed.casefold().replace("–", "-").replace("—", "-")
    )
    candidate = _ROLE_TITLE_ALIASES.get(alias_key) or _format_role_title(words)

    if existing_titles:
        existing_map = {
            re.sub(r"[\s\-_/]+", "", t.casefold()): t
            for t in existing_titles
            if isinstance(t, str) and t.strip()
        }
        cand_key = re.sub(r"[\s\-_/]+", "", candidate.casefold())
        if cand_key in existing_map:
            return existing_map[cand_key]
    return candidate


class LocalNLPResumeParser:
    """Offline NLP parser combining regex heuristics, SpaCy NER, and embeddings."""

    def __init__(self, text: str):
        self.text = _normalize_pdf_text(text)
        self.text_lower = self.text.lower()
        self.lines = [line.strip() for line in self.text.split("\n") if line.strip()]
        self.sections = self._parse_sections()
        self.nlp = _nlp_models.get_spacy()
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

    def extract_explicit_role(
        self, existing_titles: list[str] | set[str] | None = None
    ) -> str | None:
        """Detect a candidate's stated job title from header, LinkedIn, sidebar, or summary."""
        if existing_titles is None:
            existing_titles = list(CareerRole.objects.values_list("title", flat=True))

        candidate_name = self.extract_name().casefold()
        raw_candidates: list[str] = []

        # 1. Top header lines before the first section heading
        for line in self.lines[:10]:
            heading_check = re.sub(r"[:\-\s]+$", "", line).strip().lower()
            if heading_check in _SECTION_ALIASES:
                break
            if candidate_name and line.strip().casefold() == candidate_name:
                continue
            for segment in re.split(r"\s*[|•·]\s*|\s+[—–]\s+|\s+-\s+", line):
                seg = segment.strip()
                if seg and seg.casefold() != candidate_name:
                    raw_candidates.append(seg)

        # 2. LinkedIn format: role appears right after name before Summary/Experience
        first_heading = (
            re.sub(r"[:\-\s]+$", "", self.lines[0]).strip().lower()
            if self.lines
            else ""
        )
        if first_heading in {"contact", "top skills", "certifications"}:
            for idx, line in enumerate(self.lines[:40]):
                if candidate_name and candidate_name in line.casefold():
                    for next_line in self.lines[idx + 1 : idx + 3]:
                        for segment in re.split(r"\s*[|•·]\s*", next_line):
                            if segment.strip():
                                raw_candidates.append(segment.strip())
                    break

        # 3. Two-column bottom-sidebar format: role sits right under name above contact lines
        tail_lines = self.lines[-14:] if len(self.lines) > 10 else self.lines
        sidebar_idx = next(
            (i for i, ln in enumerate(tail_lines) if _SIDEBAR_CONTACT_RE.match(ln)),
            None,
        )
        if sidebar_idx is not None:
            for line in tail_lines[max(0, sidebar_idx - 3) : sidebar_idx]:
                if candidate_name and line.strip().casefold() == candidate_name:
                    continue
                for segment in re.split(r"\s*[|•·]\s*", line):
                    if segment.strip():
                        raw_candidates.append(segment.strip())

        # 4. Summary/Objective explicit "seeking a <Role> role/position"
        summary_text = " ".join(self.sections.get("summary", [])[:3])
        if summary_text:
            m = re.search(
                r"\b(?:seeking|targeting|applying\s+for|aspiring)\s+(?:a|an)?\s*([A-Za-z][A-Za-z0-9/+#&.\-\s]{4,45}?)\s+(?:role|position|opportunity)\b",
                summary_text,
                re.IGNORECASE,
            )
            if m:
                raw_candidates.append(m.group(1).strip())

        for raw in raw_candidates:
            normalized = normalize_discovered_role(raw, existing_titles=existing_titles)
            if normalized:
                return normalized
        return None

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
        model = _nlp_models.get_sentence_model()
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
        role_titles = [r.title for r in roles]
        explicit_role = self.extract_explicit_role(existing_titles=role_titles)
        if not roles:
            if explicit_role:
                return [explicit_role, "Software Engineer", "Data Analyst"]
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
        explicit_key = (
            re.sub(r"[\s\-_/]+", "", explicit_role.casefold()) if explicit_role else ""
        )
        matched_existing_explicit = False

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

            explicit_boost = 0.0
            if (
                explicit_key
                and re.sub(r"[\s\-_/]+", "", role.title.casefold()) == explicit_key
            ):
                explicit_boost = 0.35
                matched_existing_explicit = True

            ml_prob = ml_probs.get(role.title, 0.0)
            combined = (
                (overlap_ratio * 0.36)
                + (ml_prob * 0.42)
                + (domain_ratio * 0.14)
                + (kw_hit * 0.14)
                + explicit_boost
            )
            scored_roles.append((combined, role.title))

        # Add light semantic similarity tie-breaker when available
        model = _nlp_models.get_sentence_model()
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
            ranked = [title for _, title in scored_roles[:5]]
            if explicit_role and not matched_existing_explicit:
                return [
                    explicit_role,
                    *[t for t in ranked if t.casefold() != explicit_role.casefold()],
                ][:5]
            return ranked

        # Last-resort zero-shot fallback only when no skill/ML/semantic signal matched
        candidate_labels = [r.title for r in roles]
        classifier = _nlp_models.get_zero_shot()
        if classifier and self.text:
            try:
                result = classifier(self.text[:2000], candidate_labels)
                top_roles = result.get("labels", [])[:5]
                if top_roles:
                    if explicit_role and not matched_existing_explicit:
                        return [explicit_role, *top_roles][:5]
                    return top_roles
            except Exception as e:  # noqa: BLE001
                logger.warning("Zero-shot role classification error: %s", e)

        if explicit_role and not matched_existing_explicit:
            return [explicit_role, *candidate_labels][:5]
        return candidate_labels[:5]

    def find_gaps_and_courses(self, top_role: str, current_skills: list[str]):
        try:
            role_obj = CareerRole.objects.get(title=top_role)
            required = [
                _canonicalize_skill(name)
                for name in role_obj.skills.values_list("skill_name", flat=True)
            ]
        except CareerRole.DoesNotExist:
            required = ["Communication", "Problem Solving", "Git", "Testing"]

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
            model = _nlp_models.get_sentence_model()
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
        model = (
            _nlp_models.get_sentence_model()
            if unresolved_gaps and course_records
            else None
        )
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
            questions = []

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
            clean_part = re.sub(r"\b(?:19|20)\d{2}\b", "", clean_part)
            clean_part = re.sub(r"\b\d+(?:\.\d+)?%", "", clean_part)
            clean_part = re.sub(r"\(\s*\)", "", clean_part)
            clean_part = re.sub(r",\s*,+", ",", clean_part)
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
