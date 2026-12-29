import logging

from .ml_pipeline import calculate_opportunity_relevance
from .models import Opportunity, ProfileMatch, StudentProfile

logger = logging.getLogger(__name__)


def sync_profile_matches(profile: StudentProfile) -> int:
    """Recompute and batch-upsert active opportunity matches for a single profile."""
    active_opps = Opportunity.objects.filter(is_active=True).prefetch_related(
        "required_skills"
    )
    candidate_skills = profile.current_skills or []
    target_role = profile.target_role or ""

    rows: list[ProfileMatch] = []
    for opp in active_opps:
        try:
            score, matching_skills, reasoning = calculate_opportunity_relevance(
                candidate_skills=candidate_skills,
                target_role=target_role,
                opportunity=opp,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "Failed to calculate relevance for opportunity %s: %s",
                opp.id,
                e,
            )
            continue

        if score >= 30.0 or opp.opportunity_type == "Scheme":
            rows.append(
                ProfileMatch(
                    profile=profile,
                    opportunity=opp,
                    relevance_score=score,
                    matching_skills=matching_skills,
                    reasoning=reasoning,
                )
            )

    if not rows:
        return 0

    ProfileMatch.objects.bulk_create(
        rows,
        update_conflicts=True,
        unique_fields=["profile", "opportunity"],
        update_fields=["relevance_score", "matching_skills", "reasoning"],
    )
    return len(rows)


def sync_matches_for_role(target_role: str) -> int:
    """Re-score authenticated profiles sharing target_role (case-insensitive exact match)."""
    role = (target_role or "").strip()
    if not role:
        return 0

    profiles = StudentProfile.objects.filter(
        user__isnull=False,
        target_role__iexact=role,
    )
    total_persisted = 0
    for profile in profiles:
        total_persisted += sync_profile_matches(profile)
    return total_persisted
