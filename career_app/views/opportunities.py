from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from rest_framework import filters, generics, status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import (
    CareerRole,
    CourseRecommendation,
    Opportunity,
    ProfileMatch,
    StudentProfile,
)
from ..serializers import (
    CourseRecommendationSerializer,
    OpportunitySerializer,
    ProfileMatchSerializer,
)


def _cover_letter_opp_ids_for_user(user) -> set[int]:
    """Precompute opportunity IDs with generated cover letters to avoid N+1 serializer queries."""
    if not user or not user.is_authenticated:
        return set()
    return set(
        ProfileMatch.objects.filter(profile__user=user)
        .exclude(cover_letter="")
        .values_list("opportunity_id", flat=True)
    )


class CoverLetterHistoryAPIView(generics.ListAPIView):
    """Fetch all past generated cover letters for the logged-in user."""

    serializer_class = ProfileMatchSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        return (
            ProfileMatch.objects.filter(
                profile__user=self.request.user, opportunity__is_active=True
            )
            .exclude(cover_letter="")
            .select_related("opportunity")
            .prefetch_related("opportunity__required_skills")
            .order_by("-created_at")
        )

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["cover_letter_opp_ids"] = _cover_letter_opp_ids_for_user(self.request.user)
        return ctx


class OpportunityListAPIView(generics.ListAPIView):
    """Search and filter catalog of opportunities."""

    queryset = Opportunity.objects.filter(is_active=True).prefetch_related(
        "required_skills"
    )
    serializer_class = OpportunitySerializer
    filter_backends = (
        filters.SearchFilter,
        filters.OrderingFilter,
    )
    search_fields = (
        "title",
        "provider",
        "description",
        "required_skills__skill_name",
    )
    ordering_fields = (
        "created_at",
        "title",
        "deadline",
    )
    ordering = ("-created_at",)

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["cover_letter_opp_ids"] = _cover_letter_opp_ids_for_user(self.request.user)
        return ctx

    def get_queryset(self):
        qs = Opportunity.objects.filter(is_active=True).prefetch_related(
            "required_skills"
        )
        opp_type = self.request.query_params.get("type")
        is_free = self.request.query_params.get("is_free")
        provider = self.request.query_params.get("provider")
        ordering_param = self.request.query_params.get("ordering", "").strip()

        if opp_type:
            qs = qs.filter(opportunity_type__icontains=opp_type)
        if provider:
            qs = qs.filter(provider__istartswith=provider)
        if is_free is not None and is_free != "":
            is_free_normalized = is_free.strip().lower()
            if is_free_normalized == "true":
                qs = qs.filter(is_free=True)
            elif is_free_normalized == "false":
                qs = qs.filter(is_free=False)
            else:
                raise DRFValidationError({"is_free": "Must be 'true' or 'false'."})
        if ordering_param == "deadline":
            qs = qs.order_by(F("deadline").asc(nulls_last=True), "-created_at")
        return qs.distinct()


class OpportunityTypesAPIView(APIView):
    def get(self, request, *args, **kwargs):
        types = (
            Opportunity.objects.filter(is_active=True)
            .exclude(opportunity_type="")
            .values_list("opportunity_type", flat=True)
            .distinct()
        )
        return Response(sorted(t for t in types))


class OpportunityProvidersAPIView(APIView):
    def get(self, request, *args, **kwargs):
        raw_providers = (
            Opportunity.objects.filter(is_active=True)
            .exclude(provider="")
            .values_list("provider", flat=True)
            .distinct()
        )

        providers = set()
        for p in raw_providers:
            top_level = p.split(" - ")[0].strip()
            providers.add(top_level)

        return Response(sorted(providers))


class RecommendedMatchesAPIView(APIView):
    """Retrieves ranked opportunities for the authenticated user's profile."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, *args, **kwargs):
        profile = StudentProfile.objects.filter(user=request.user).first()
        if profile is None:
            return Response({"schemes": [], "opportunities": []})

        matches = list(
            ProfileMatch.objects.filter(profile=profile, opportunity__is_active=True)
            .select_related("opportunity")
            .prefetch_related("opportunity__required_skills")
            .order_by("-is_bookmarked", "-relevance_score")
        )

        schemes_all = [m for m in matches if m.opportunity.opportunity_type == "Scheme"]
        others_all = [m for m in matches if m.opportunity.opportunity_type != "Scheme"]

        # Always preserve every bookmarked item while keeping payload bounded for fast responses
        schemes = [m for m in schemes_all if m.is_bookmarked] + [
            m for m in schemes_all if not m.is_bookmarked
        ][:20]
        others = [m for m in others_all if m.is_bookmarked] + [
            m for m in others_all if not m.is_bookmarked
        ][:25]

        ctx = {
            "request": request,
            "cover_letter_opp_ids": _cover_letter_opp_ids_for_user(request.user),
        }
        return Response(
            {
                "schemes": ProfileMatchSerializer(schemes, many=True, context=ctx).data,
                "opportunities": ProfileMatchSerializer(
                    others, many=True, context=ctx
                ).data,
            }
        )


class CareerPathsAPIView(APIView):
    """Compute ranked career path matches from CareerRole and RoleSkill."""

    permission_classes = (AllowAny,)

    def get(self, request, *args, **kwargs):
        user_skills: list[str] = []
        raw_skills_param = request.query_params.get("skills", "").strip()
        if request.user.is_authenticated:
            profile = StudentProfile.objects.filter(user=request.user).first()
            if profile and isinstance(profile.current_skills, list):
                user_skills = profile.current_skills
        elif raw_skills_param:
            user_skills = [s.strip() for s in raw_skills_param.split(",") if s.strip()]

        normalized_user_skills = {
            str(skill).strip().casefold() for skill in user_skills if str(skill).strip()
        }

        career_paths = []
        roles = CareerRole.objects.prefetch_related("skills").all()
        for role in roles:
            required_skills: list[str] = []
            seen_skills: set[str] = set()
            for role_skill in role.skills.all():
                name = role_skill.skill_name.strip()
                key = name.casefold()
                if name and key not in seen_skills:
                    seen_skills.add(key)
                    required_skills.append(name)

            matching_skills = [
                skill
                for skill in required_skills
                if skill.casefold() in normalized_user_skills
            ]
            missing_skills = [
                skill
                for skill in required_skills
                if skill.casefold() not in normalized_user_skills
            ]
            match_score = (
                round((len(matching_skills) / len(required_skills)) * 100)
                if required_skills
                else 0
            )
            career_paths.append(
                {
                    "id": role.id,
                    "title": role.title,
                    "description": role.description,
                    "match_score": match_score,
                    "required_skills": required_skills,
                    "matching_skills": matching_skills,
                    "missing_skills": missing_skills,
                }
            )

        career_paths.sort(
            key=lambda item: (-item["match_score"], item["title"].casefold())
        )
        return Response(career_paths, status=status.HTTP_200_OK)


class CourseRecommendationListAPIView(generics.ListAPIView):
    """List curated course recommendations, optionally filtered by skill or user gaps."""

    serializer_class = CourseRecommendationSerializer
    permission_classes = (AllowAny,)
    filter_backends = (filters.SearchFilter, filters.OrderingFilter)
    search_fields = ("skill_name", "course_title", "provider")
    ordering_fields = ("skill_name", "course_title", "provider", "id")
    ordering = ("id",)

    def get_queryset(self):
        qs = CourseRecommendation.objects.all()
        skill = self.request.query_params.get("skill", "").strip()
        gaps_only = self.request.query_params.get("gaps_only", "").strip().lower()

        if skill:
            qs = qs.filter(skill_name__icontains=skill)

        if gaps_only == "true":
            if not self.request.user.is_authenticated:
                return qs.none()
            profile = StudentProfile.objects.filter(user=self.request.user).first()
            gaps = (
                [str(g).strip() for g in profile.skill_gaps if str(g).strip()]
                if profile and isinstance(profile.skill_gaps, list)
                else []
            )
            if not gaps:
                return qs.none()
            gap_query = Q()
            for gap in gaps:
                gap_query |= Q(skill_name__iexact=gap)
                if len(gap) > 2:
                    gap_query |= Q(skill_name__icontains=gap)
            qs = qs.filter(gap_query)

        return qs


class ToggleBookmarkAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, opp_id, *args, **kwargs):
        opportunity = get_object_or_404(Opportunity, id=opp_id)
        with transaction.atomic():
            profile, _ = StudentProfile.objects.get_or_create(
                user=request.user, defaults={"target_role": "Undecided"}
            )
            match, _created = ProfileMatch.objects.select_for_update().get_or_create(
                profile=profile,
                opportunity=opportunity,
                defaults={
                    "relevance_score": 50.0,
                    "reasoning": "Manually interacted by user.",
                },
            )
            match.is_bookmarked = not match.is_bookmarked
            match.save(update_fields=["is_bookmarked"])
        return Response(
            {"is_bookmarked": match.is_bookmarked}, status=status.HTTP_200_OK
        )
