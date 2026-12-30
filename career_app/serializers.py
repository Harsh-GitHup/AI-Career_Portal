from rest_framework import serializers

from .models import (
    AcademicRecord,
    CourseRecommendation,
    Opportunity,
    ProfileMatch,
    ResumeAnalysis,
    StudentProfile,
)


class OpportunitySerializer(serializers.ModelSerializer):
    required_skills = serializers.SlugRelatedField(
        many=True, read_only=True, slug_field="skill_name"
    )
    has_cover_letter = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = (
            "id",
            "title",
            "provider",
            "opportunity_type",
            "is_free",
            "stipend_or_cost",
            "mode",
            "location",
            "deadline",
            "url",
            "description",
            "eligibility",
            "required_skills",
            "has_cover_letter",
            "created_at",
        )

    def get_has_cover_letter(self, obj):
        cover_letter_opp_ids = self.context.get("cover_letter_opp_ids")
        if cover_letter_opp_ids is not None:
            return obj.id in cover_letter_opp_ids
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return (
            ProfileMatch.objects.filter(
                profile__user=request.user, opportunity=obj, cover_letter__isnull=False
            )
            .exclude(cover_letter="")
            .exists()
        )


class ProfileMatchSerializer(serializers.ModelSerializer):
    opportunity = OpportunitySerializer(read_only=True)

    class Meta:
        model = ProfileMatch
        fields = (
            "id",
            "relevance_score",
            "matching_skills",
            "reasoning",
            "is_bookmarked",
            "opportunity",
            "cover_letter",
            "created_at",
        )


class AcademicRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = AcademicRecord
        fields = ["id", "degree", "institution", "graduation_year", "cgpa"]


class StudentProfileSerializer(serializers.ModelSerializer):
    academics = AcademicRecordSerializer(many=True, read_only=True)
    first_name = serializers.SerializerMethodField()
    last_name = serializers.SerializerMethodField()
    latest_candidate_name = serializers.SerializerMethodField()

    def get_first_name(self, obj):
        return obj.user.first_name if obj.user else ""

    def get_last_name(self, obj):
        return obj.user.last_name if obj.user else ""

    def get_latest_candidate_name(self, obj):
        if not obj.user_id:
            return ""
        return (
            ResumeAnalysis.objects.filter(user_id=obj.user_id)
            .order_by("-created_at", "-id")
            .values_list("candidate_name", flat=True)
            .first()
            or ""
        )

    class Meta:
        model = StudentProfile
        fields = [
            "id",
            "first_name",
            "last_name",
            "full_name",
            "latest_candidate_name",
            "bio",
            "target_role",
            "current_skills",
            "skill_gaps",
            "resume_improvements",
            "interview_questions",
            "interview_feedbacks",
            "projects",
            "experience",
            "readiness_score",
            "employability_score",
            "academics",
        ]


class ResumeAnalysisSerializer(serializers.ModelSerializer):
    resume_file_url = serializers.SerializerMethodField()

    def get_resume_file_url(self, obj):
        if not obj.resume_file:
            return None
        return f"/api/resume-history/{obj.id}/file/"

    class Meta:
        model = ResumeAnalysis
        fields = (
            "id",
            "candidate_name",
            "resume_file_url",
            "target_role",
            "current_skills",
            "skill_gaps",
            "resume_improvements",
            "interview_questions",
            "interview_feedbacks",
            "projects",
            "experience",
            "readiness_score",
            "created_at",
        )


class CourseRecommendationSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseRecommendation
        fields = ["id", "skill_name", "course_title", "url", "provider"]
