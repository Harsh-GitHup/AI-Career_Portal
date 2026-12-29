"""Offline cover letter and interview feedback generators."""

import re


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
