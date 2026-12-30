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


def sync_matches_for_role(
    target_role: str, exclude_profile_id: int | None = None
) -> int:
    """Re-score authenticated profiles sharing target_role (stripped case-insensitive match)."""
    role_key = (target_role or "").strip().casefold()
    if not role_key:
        return 0

    profiles = StudentProfile.objects.filter(user__isnull=False).exclude(target_role="")
    if exclude_profile_id is not None:
        profiles = profiles.exclude(id=exclude_profile_id)

    total_persisted = 0
    for profile in profiles:
        if (profile.target_role or "").strip().casefold() == role_key:
            total_persisted += sync_profile_matches(profile)
    return total_persisted
