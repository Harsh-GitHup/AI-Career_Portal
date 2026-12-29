from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from career_app.models import Opportunity, ProfileMatch, StudentProfile


class BaseCareerAppTestCase(TestCase):
    """Shared fixtures for career_app test modules."""

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="testuser", password="testpassword"
        )
        self.profile = StudentProfile.objects.create(
            user=self.user,
            target_role="Software Engineer",
            current_skills=["Python", "Django"],
        )

        self.opportunity = Opportunity.objects.create(
            dedupe_hash="opp1",
            title="Django Developer",
            provider="TechCorp",
            opportunity_type="Job",
            is_free=True,
            url="http://example.com/job1",
        )
        ProfileMatch.objects.create(
            profile=self.profile, opportunity=self.opportunity, relevance_score=85.0
        )
