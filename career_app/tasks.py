import logging

from celery import shared_task
from django.db import transaction

from .matching import sync_matches_for_role, sync_profile_matches
from .models import Opportunity, OpportunitySkill, StudentProfile

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3)
def run_universal_scraper(self, profile_id: int, sync_role_peers: bool = False):
    """Fetches live opportunities for a given student profile and stores them."""
    try:
        from .adapters.universal_scraper import UniversalScraperAdapter

        profile = StudentProfile.objects.get(id=profile_id)
        adapter = UniversalScraperAdapter()
        raw_records = adapter.fetch_all(profile.target_role)
        records_saved = 0
        for norm in raw_records:
            skills = norm.pop("skills", [])
            # Guard: skip records with empty or malformed URLs / titles
            if not norm.get("url") or not norm.get("title"):
                continue
            with transaction.atomic():
                opp, _created = Opportunity.objects.update_or_create(
                    dedupe_hash=norm["dedupe_hash"], defaults=norm
                )
                for s in skills:
                    if s and s.strip():
                        OpportunitySkill.objects.get_or_create(
                            opportunity=opp, skill_name=s.strip()
                        )
            records_saved += 1
        logger.info(
            "Successfully processed %d universal opportunities for profile #%s.",
            records_saved,
            profile_id,
        )

        # Trigger match scoring after fresh data ingestion
        calculate_matches_for_profile.delay(profile_id)

        if sync_role_peers and (profile.target_role or "").strip():
            peer_matches = sync_matches_for_role(
                profile.target_role, exclude_profile_id=profile_id
            )
            logger.info(
                "Synced %d peer matches for role %r (excluding profile #%s).",
                peer_matches,
                profile.target_role,
                profile_id,
            )

    except StudentProfile.DoesNotExist:
        logger.error("Profile %s not found for universal scraper task.", profile_id)
    except Exception as exc:
        logger.exception("Error executing universal scraper for profile %s", profile_id)
        raise self.retry(exc=exc, countdown=60)


@shared_task(bind=True, max_retries=3)
def calculate_matches_for_profile(self, profile_id: int):
    """Calculates relevance scores between a student profile and active catalog listings."""
    try:
        profile = StudentProfile.objects.get(id=profile_id)
        matched = sync_profile_matches(profile)
        logger.info(
            "Completed match generation for profile #%s: %d matches persisted.",
            profile_id,
            matched,
        )
    except StudentProfile.DoesNotExist:
        logger.error("Profile %s not found for match calculation.", profile_id)
    except Exception as exc:
        logger.exception("Error calculating matches for profile %s", profile_id)
        raise self.retry(exc=exc, countdown=60)


@shared_task
def nightly_refresh_all_profiles():
    """Beat task: refreshes opportunity data once per distinct authenticated target role nightly."""
    seen_roles: set[str] = set()
    queued_count = 0
    for pid, raw_role in (
        StudentProfile.objects.filter(user__isnull=False)
        .exclude(target_role="")
        .order_by("id")
        .values_list("id", "target_role")
    ):
        role_key = (raw_role or "").strip().casefold()
        if not role_key or role_key in seen_roles:
            continue
        seen_roles.add(role_key)
        run_universal_scraper.delay(pid, sync_role_peers=True)
        queued_count += 1
    logger.info(
        "Nightly refresh: queued %d role scraping jobs.",
        queued_count,
    )


@shared_task(bind=True, max_retries=2)
def retrain_role_classifier_task(self):
    """Retrain the local scikit-learn role classifier from updated DB records."""
    from .local_nlp_trainer import train_and_save_role_classifier

    try:
        summary = train_and_save_role_classifier()
        logger.info(
            "Retrained role classifier: %d samples across %d classes (CV acc=%s).",
            summary["total_samples"],
            len(summary["class_counts"]),
            summary["cv_accuracy"],
        )
        return summary
    except Exception as exc:
        logger.exception("Failed to retrain local role classifier.")
        raise self.retry(exc=exc, countdown=60)
