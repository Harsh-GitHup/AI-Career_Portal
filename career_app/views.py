import logging
import os

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import F, Q
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from rest_framework import filters, generics, status, viewsets
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .local_nlp import evaluate_local_interview_answer, generate_local_cover_letter
from .ml_pipeline import analyze_resume, calculate_opportunity_relevance
from .models import (
    AcademicRecord,
    CareerRole,
    CourseRecommendation,
    Opportunity,
    ProfileMatch,
    ResumeAnalysis,
    StudentProfile,
)
from .serializers import (
    AcademicRecordSerializer,
    CourseRecommendationSerializer,
    OpportunitySerializer,
    ProfileMatchSerializer,
    ResumeAnalysisSerializer,
    StudentProfileSerializer,
)
from .tasks import run_universal_scraper

logger = logging.getLogger(__name__)


def _cover_letter_opp_ids_for_user(user) -> set[int]:
    """Precompute opportunity IDs with generated cover letters to avoid N+1 serializer queries."""
    if not user or not user.is_authenticated:
        return set()
    return set(
        ProfileMatch.objects.filter(profile__user=user)
        .exclude(cover_letter="")
        .values_list("opportunity_id", flat=True)
    )


def _sync_profile_matches_inline(profile: StudentProfile) -> int:
    """Compute ProfileMatch rows synchronously against active catalog opportunities."""
    active_opps = Opportunity.objects.filter(is_active=True).prefetch_related(
        "required_skills"
    )
    matched = 0
    for opp in active_opps:
        score, matching_skills, reasoning = calculate_opportunity_relevance(
            candidate_skills=profile.current_skills or [],
            target_role=profile.target_role or "",
            opportunity=opp,
        )
        if score >= 30.0 or opp.opportunity_type == "Scheme":
            ProfileMatch.objects.update_or_create(
                profile=profile,
                opportunity=opp,
                defaults={
                    "relevance_score": score,
                    "matching_skills": matching_skills,
                    "reasoning": reasoning,
                },
            )
            matched += 1
    return matched


class StudentProfileViewSet(viewsets.ModelViewSet):
    serializer_class = StudentProfileSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return StudentProfile.objects.none()
        return StudentProfile.objects.filter(user=self.request.user)


class AcademicRecordViewSet(viewsets.ModelViewSet):
    serializer_class = AcademicRecordSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        if not self.request.user.is_authenticated:
            return AcademicRecord.objects.none()
        return AcademicRecord.objects.filter(student__user=self.request.user).order_by(
            "-id"
        )

    def perform_create(self, serializer):
        profile, _ = StudentProfile.objects.get_or_create(
            user=self.request.user, defaults={"target_role": "Undecided"}
        )
        serializer.save(student=profile)


class UploadResumeAPIView(APIView):
    """Parses resume PDF, stores profile in DB, and queues match scoring."""

    def post(self, request, *args, **kwargs):
        resume_file = request.FILES.get("resume")
        if not resume_file:
            return Response(
                {"error": "No PDF file supplied."}, status=status.HTTP_400_BAD_REQUEST
            )
        if not str(getattr(resume_file, "name", "")).lower().endswith(".pdf"):
            return Response(
                {"error": "Only PDF files (.pdf) are supported."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if getattr(resume_file, "size", 0) == 0:
            return Response(
                {"error": "Uploaded PDF file is empty."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if getattr(resume_file, "size", 0) > 10 * 1024 * 1024:
            return Response(
                {"error": "PDF file size must be 10 MB or smaller."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # 1. AI Parsing Pipeline
            pdf_bytes = resume_file.read()
            resume_file.seek(0)
            analysis = analyze_resume(pdf_bytes)

            # 2. Persist to DB (bind only to authenticated user; never trust client-supplied user_id)
            user_obj = request.user if request.user.is_authenticated else None

            if user_obj:
                profile, _ = StudentProfile.objects.get_or_create(user=user_obj)
                profile.full_name = analysis.full_name
            else:
                profile = StudentProfile.objects.create(full_name=analysis.full_name)

            profile.target_role = (
                analysis.target_professions[0]
                if analysis.target_professions
                else "Junior Analyst"
            )
            profile.current_skills = analysis.extracted_skills
            profile.skill_gaps = analysis.skill_gaps
            profile.resume_improvements = analysis.resume_improvements
            profile.interview_questions = analysis.interview_questions
            profile.interview_feedbacks = {}  # Clear previous feedbacks on new upload
            profile.bio = analysis.summary
            profile.projects = analysis.projects
            profile.experience = analysis.experience

            # Dynamic Readiness Calculation based on evidence
            num_skills = len(analysis.extracted_skills)
            num_gaps = len(analysis.skill_gaps)
            total_req = num_skills + num_gaps

            skill_score = (num_skills / total_req * 40) if total_req > 0 else 0
            exp_score = min(30, len(analysis.experience) * 10)
            proj_score = min(30, len(analysis.projects) * 10)

            raw_score = 30 + skill_score + exp_score + proj_score - (num_gaps * 2)
            profile.readiness_score = int(max(35, min(100, raw_score)))
            profile.save()

            # Record History
            if user_obj:
                ResumeAnalysis.objects.create(
                    user=user_obj,
                    resume_file=resume_file,
                    target_role=profile.target_role,
                    current_skills=profile.current_skills,
                    skill_gaps=profile.skill_gaps,
                    resume_improvements=profile.resume_improvements,
                    interview_questions=profile.interview_questions,
                    projects=profile.projects,
                    experience=profile.experience,
                    readiness_score=profile.readiness_score,
                )

            # Save academic records only when the resume yielded parsed records
            if analysis.academic_records:
                profile.academics.all().delete()
                for record in analysis.academic_records:
                    try:
                        AcademicRecord.objects.create(
                            student=profile,
                            degree=str(record.get("degree", "Unknown Degree"))[:150],
                            institution=str(
                                record.get("institution", "Unknown Institution")
                            )[:200],
                            graduation_year=int(record.get("graduation_year", 2024)),
                            cgpa=float(record.get("cgpa", 0.0)),
                        )
                    except Exception as e:  # noqa: BLE001
                        logger.warning(f"Failed to save academic record {record}: {e}")

            # Refresh stale unbookmarked/un-lettered matches before queueing or inline scoring
            ProfileMatch.objects.filter(
                profile=profile, is_bookmarked=False, cover_letter=""
            ).delete()

            # 3. Trigger Celery Asynchronous Scraper, or score active catalog inline if Redis is down
            try:
                run_universal_scraper.delay(profile.id)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Background tasks skipped (Redis may be down); running inline match scoring: %s",
                    e,
                )
                _sync_profile_matches_inline(profile)

            academics_payload = [
                {
                    "id": r.id,
                    "degree": r.degree,
                    "institution": r.institution,
                    "graduation_year": r.graduation_year,
                    "cgpa": float(r.cgpa),
                }
                for r in profile.academics.all()
            ]

            return Response(
                {
                    "profile_id": profile.id,
                    "full_name": profile.full_name,
                    "target_role": profile.target_role,
                    "readiness_score": profile.readiness_score,
                    "extracted_skills": profile.current_skills,
                    "current_skills": profile.current_skills,
                    "skill_gaps": profile.skill_gaps,
                    "recommended_courses": analysis.recommended_courses,
                    "resume_improvements": profile.resume_improvements,
                    "interview_questions": profile.interview_questions,
                    "bio": profile.bio,
                    "projects": profile.projects,
                    "experience": profile.experience,
                    "academic_records": academics_payload,
                    "academics": academics_payload,
                },
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            logger.exception("Resume upload processing failed")
            error_msg = str(e)
            status_code = status.HTTP_500_INTERNAL_SERVER_ERROR

            # Map known errors to appropriate HTTP responses
            if (
                "429" in error_msg
                or "ResourceExhausted" in error_msg
                or "quota" in error_msg.lower()
            ):
                status_code = status.HTTP_429_TOO_MANY_REQUESTS
                error_msg = "AI provider rate limit exceeded. Please wait about 30 seconds and try again."
            elif "404" in error_msg or "NOT_FOUND" in error_msg:
                status_code = status.HTTP_502_BAD_GATEWAY
                error_msg = "AI provider model not found or currently unavailable."
            elif "API_KEY" in error_msg or "api_key" in error_msg:
                status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
                error_msg = (
                    "Server configuration error: Google API Key is missing or invalid."
                )
            elif (
                "PDF" in error_msg.upper()
                or "decode" in error_msg.lower()
                or "EOF" in error_msg
            ):
                status_code = status.HTTP_400_BAD_REQUEST
                error_msg = "Failed to parse the uploaded PDF. Please ensure it is a valid, readable text PDF."
            elif not settings.DEBUG and status_code >= 500:
                error_msg = "Failed to process the uploaded resume."

            payload = {"error": error_msg}
            if settings.DEBUG:
                payload["details"] = str(e)
            return Response(payload, status=status_code)


class ResumeAnalysisHistoryAPIView(generics.ListAPIView):
    """Fetch all past resume analysis results for the logged-in user."""

    serializer_class = ResumeAnalysisSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        return ResumeAnalysis.objects.filter(user=self.request.user).order_by(
            "-created_at"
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
            qs = qs.filter(is_free=(is_free.lower() == "true"))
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
        try:
            profile = StudentProfile.objects.get(user=request.user)
        except StudentProfile.DoesNotExist:
            profile = StudentProfile.objects.create(
                user=request.user, target_role="Undecided"
            )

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


class SocialLoginAPIView(APIView):
    def post(self, request, *args, **kwargs):
        if not settings.GOOGLE_CLIENT_ID:
            return Response(
                {"error": "Google login is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        token = request.data.get("token")
        if not token:
            return Response(
                {"error": "Token is required"}, status=status.HTTP_400_BAD_REQUEST
            )

        try:
            idinfo = id_token.verify_oauth2_token(
                token,
                google_requests.Request(),
                audience=settings.GOOGLE_CLIENT_ID,
            )
            email = idinfo["email"]
            name = idinfo.get("name", "Student")

            user, _created = User.objects.get_or_create(
                username=email, defaults={"email": email, "first_name": name}
            )
            StudentProfile.objects.get_or_create(
                user=user,
                defaults={"full_name": name, "target_role": "Student"},
            )
            login(request, user)
            return Response(
                {
                    "message": "Successfully logged in",
                    "user_id": user.id,
                    "username": user.username,
                    "email": user.email,
                }
            )
        except ValueError:
            return Response(
                {"error": "Invalid token"}, status=status.HTTP_401_UNAUTHORIZED
            )


class ChatbotAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, *args, **kwargs):
        message = str(request.data.get("message") or "").strip()
        if not message:
            return Response(
                {"error": "Message is required"}, status=status.HTTP_400_BAD_REQUEST
            )

        context_msg = "You are a helpful CareerAI chatbot."
        profile_id = None
        try:
            profile = StudentProfile.objects.get(user=request.user)
            profile_id = profile.id
            context_msg += (
                f"\nThe user is targeting {profile.target_role}."
                f"\nCurrent skills: {', '.join(profile.current_skills)}."
                f"\nSkill gaps: {', '.join(profile.skill_gaps)}."
            )
            matched_opportunities = (
                ProfileMatch.objects.filter(profile=profile)
                .select_related("opportunity")
                .order_by("-relevance_score")[:3]
            )
            opportunity_context = [
                f"{match.opportunity.title} ({match.opportunity.provider}): "
                f"{match.opportunity.description[:240]}"
                for match in matched_opportunities
            ]
            if opportunity_context:
                context_msg += "\nTop matched opportunities:\n- " + "\n- ".join(
                    opportunity_context
                )
        except StudentProfile.DoesNotExist:
            pass

        api_key = os.getenv("GOOGLE_API_KEY")
        model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        if api_key:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model=model_name, google_api_key=api_key, temperature=0.7
            )
            try:
                response = llm.invoke(f"{context_msg}\n\nUser: {message}\nAI:")
                content = response.content
                if isinstance(content, list):
                    content = "".join(
                        p.get("text", "") if isinstance(p, dict) else str(p)
                        for p in content
                    )
                return Response({"response": content})
            except Exception:  # noqa: BLE001, S110
                # API failed (likely 429 quota exhausted). Fallback to local heuristic.
                pass

        # --- LOCAL NLP FALLBACK ---
        local_context = "I am CareerAI, your local career assistant! "
        profile_obj = None
        if profile_id:
            profile_obj = StudentProfile.objects.filter(id=profile_id).first()
            if profile_obj:
                local_context += f"I see you're targeting {profile_obj.target_role or 'your next role'}. "

        msg_lower = message.lower()
        if any(word in msg_lower for word in ["hello", "hi", "hey"]):
            ai_text = f"{local_context}How can I help you with your career goals today?"
        elif any(
            word in msg_lower for word in ["gap", "skill", "missing", "readiness"]
        ):
            if profile_obj and profile_obj.skill_gaps:
                gaps_list = ", ".join(profile_obj.skill_gaps[:5])
                ai_text = (
                    f"{local_context}Your current readiness score is "
                    f"{profile_obj.readiness_score}/100. Focus on closing these skill gaps: "
                    f"{gaps_list}. Open the Courses tab to find matched learning paths."
                )
            else:
                ai_text = "Upload your resume PDF in My Profile so I can evaluate your skills, skill gaps, and readiness score."
        elif any(word in msg_lower for word in ["resume", "cv"]):
            ai_text = "I recommend highlighting your technical skills at the top of your resume and quantifying your achievements with metrics."
        elif any(word in msg_lower for word in ["interview", "prep"]):
            ai_text = "For interviews, always use the STAR method (Situation, Task, Action, Result) to structure your behavioral answers."
        elif any(word in msg_lower for word in ["course", "learn", "study"]):
            ai_text = "I recommend checking out SWAYAM or NPTEL for certified courses. Open the Courses tab to filter courses by your missing skills."
        elif any(word in msg_lower for word in ["job", "internship", "scheme"]):
            ai_text = "You can browse the Jobs & Internships and Govt. Schemes tabs to see opportunities matched to your profile."
        else:
            ai_text = (
                f"{local_context}I am running on my offline assistant right now—ask me about "
                "your resume, skill gaps, courses, mock interview prep, or matched opportunities."
            )

        return Response({"response": ai_text})


class LoginAPIView(APIView):
    def post(self, request, *args, **kwargs):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        if not username or not password:
            return Response(
                {"error": "Username and password are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = authenticate(username=username, password=password)
        if user is not None:
            login(request, user)
            return Response(
                {
                    "message": "Successfully logged in",
                    "user_id": user.id,
                    "username": user.username,
                },
                status=status.HTTP_200_OK,
            )
        else:
            return Response(
                {"error": "Invalid username or password"},
                status=status.HTTP_401_UNAUTHORIZED,
            )


class RegisterAPIView(APIView):
    def post(self, request, *args, **kwargs):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        email = str(request.data.get("email") or "").strip()

        if not username or not password:
            return Response(
                {"error": "Username and password are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if User.objects.filter(username=username).exists():
            return Response(
                {"error": "Username already exists"}, status=status.HTTP_400_BAD_REQUEST
            )

        try:
            validate_password(password, user=User(username=username, email=email))
        except ValidationError as exc:
            return Response(
                {"error": " ".join(exc.messages), "errors": list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = User.objects.create_user(
            username=username, email=email, password=password
        )
        StudentProfile.objects.create(user=user, target_role="Student")

        login(request, user)
        return Response(
            {
                "message": "Registration successful",
                "user_id": user.id,
                "username": user.username,
            },
            status=status.HTTP_201_CREATED,
        )


class LogoutAPIView(APIView):
    def post(self, request, *args, **kwargs):
        logout(request)
        return Response(
            {"message": "Successfully logged out"}, status=status.HTTP_200_OK
        )


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CSRFTokenAPIView(APIView):
    """Issue a CSRF cookie and return the token for cross-origin X-CSRFToken headers."""

    permission_classes = (AllowAny,)

    def get(self, request, *args, **kwargs):
        return Response({"csrfToken": get_token(request)}, status=status.HTTP_200_OK)


class HealthCheckAPIView(APIView):
    """Lightweight health check for Render and load balancers."""

    permission_classes = (AllowAny,)

    def get(self, request, *args, **kwargs):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception as exc:  # noqa: BLE001
            logger.error("Health check database failure: %s", exc)
            return Response(
                {"status": "degraded", "database": "error"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"status": "ok", "database": "ok"}, status=status.HTTP_200_OK)


class AuthMeAPIView(APIView):
    """Return current session authentication state without raising 401/403."""

    permission_classes = (AllowAny,)

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return Response(
                {
                    "authenticated": False,
                    "user_id": None,
                    "username": None,
                    "email": None,
                    "profile": None,
                },
                status=status.HTTP_200_OK,
            )

        profile = (
            StudentProfile.objects.filter(user=request.user)
            .prefetch_related("academics")
            .first()
        )
        return Response(
            {
                "authenticated": True,
                "user_id": request.user.id,
                "username": request.user.username,
                "email": request.user.email,
                "profile": (
                    StudentProfileSerializer(profile).data if profile else None
                ),
            },
            status=status.HTTP_200_OK,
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


# get_object_or_404 is imported at the top of the file


class ToggleBookmarkAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, opp_id, *args, **kwargs):
        opportunity = get_object_or_404(Opportunity, id=opp_id)
        profile, _ = StudentProfile.objects.get_or_create(
            user=request.user, defaults={"target_role": "Undecided"}
        )
        match, _created = ProfileMatch.objects.get_or_create(
            profile=profile,
            opportunity=opportunity,
            defaults={
                "relevance_score": 50.0,
                "reasoning": "Manually interacted by user.",
            },
        )
        match.is_bookmarked = not match.is_bookmarked
        match.save()
        return Response(
            {"is_bookmarked": match.is_bookmarked}, status=status.HTTP_200_OK
        )


class GenerateCoverLetterAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, opp_id, *args, **kwargs):
        opportunity = get_object_or_404(Opportunity, id=opp_id)
        profile = get_object_or_404(StudentProfile, user=request.user)

        # Check if we already have a generated cover letter for this match
        match, _created = ProfileMatch.objects.get_or_create(
            profile=profile,
            opportunity=opportunity,
            defaults={
                "relevance_score": 50.0,
                "reasoning": "Interacted via cover letter generation.",
            },
        )

        if match.cover_letter:
            return Response(
                {"cover_letter": match.cover_letter}, status=status.HTTP_200_OK
            )

        api_key = os.getenv("GOOGLE_API_KEY")
        model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        cover_letter = None
        if api_key:
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI

                llm = ChatGoogleGenerativeAI(
                    model=model_name, google_api_key=api_key, temperature=0.7
                )
                prompt = f"""
                Write a professional cover letter for the following job opportunity.
                Candidate Name: {profile.full_name}
                Target Role: {profile.target_role}
                Candidate Skills: {", ".join(profile.current_skills)}

                Job Title: {opportunity.title}
                Company/Provider: {opportunity.provider}
                Job Description: {opportunity.description}

                The cover letter should be concise, professional, and highlight the alignment between the candidate's skills and the job requirements.
                """
                response = llm.invoke(prompt)
                cover_letter = response.content
                if isinstance(cover_letter, list):
                    cover_letter = "".join(
                        p.get("text", "") if isinstance(p, dict) else str(p)
                        for p in cover_letter
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Cover letter provider unavailable; using local fallback: %s", e
                )

        if not cover_letter:
            cover_letter = generate_local_cover_letter(profile, opportunity)

        try:
            match.cover_letter = cover_letter
            match.save(update_fields=["cover_letter"])

            return Response({"cover_letter": cover_letter}, status=status.HTTP_200_OK)
        except Exception as e:  # noqa: BLE001
            return Response(
                {"error": f"Failed to generate cover letter: {e!s}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class InterviewEvaluationAPIView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, *args, **kwargs):
        question = str(request.data.get("question") or "").strip()
        answer = str(request.data.get("answer") or "").strip()

        if not question or not answer:
            return Response(
                {"error": "Question and answer are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_analysis_id = request.data.get("analysis_id")
        analysis_id = None
        if raw_analysis_id not in (None, ""):
            try:
                analysis_id = int(raw_analysis_id)
            except (TypeError, ValueError):
                return Response(
                    {"error": "analysis_id must be a valid integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        feedback = None
        api_key = os.getenv("GOOGLE_API_KEY")
        model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        if api_key:
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI

                llm = ChatGoogleGenerativeAI(
                    model=model_name, google_api_key=api_key, temperature=0.7
                )
                response = llm.invoke(f"""
                You are an expert technical interviewer evaluating a candidate's answer.
                Question: {question}
                Candidate's Answer: {answer}
                Evaluate the candidate's answer in 5-6 concise sentences. Identify
                strengths, missing points, and give a rating out of 10.
                """)
                feedback = response.content
                if isinstance(feedback, list):
                    feedback = "".join(
                        p.get("text", "") if isinstance(p, dict) else str(p)
                        for p in feedback
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Interview evaluation provider unavailable; using local fallback: %s",
                    e,
                )

        if not feedback:
            feedback = evaluate_local_interview_answer(question, answer)

        try:
            # Update StudentProfile
            profile = StudentProfile.objects.filter(user=request.user).first()
            if profile:
                if not isinstance(profile.interview_feedbacks, dict):
                    profile.interview_feedbacks = {}
                profile.interview_feedbacks[question] = {
                    "answer": answer,
                    "feedback": feedback,
                }
                profile.save(update_fields=["interview_feedbacks"])

            if analysis_id:
                analysis = ResumeAnalysis.objects.filter(
                    id=analysis_id, user=request.user
                ).first()
            else:
                analysis = (
                    ResumeAnalysis.objects.filter(user=request.user)
                    .order_by("-created_at")
                    .first()
                )

            if analysis:
                if not isinstance(analysis.interview_feedbacks, dict):
                    analysis.interview_feedbacks = {}

                # Store both answer and feedback, keyed by the question text
                analysis.interview_feedbacks[question] = {
                    "answer": answer,
                    "feedback": feedback,
                }
                analysis.save(update_fields=["interview_feedbacks"])

            return Response({"feedback": feedback}, status=status.HTTP_200_OK)
        except Exception as e:  # noqa: BLE001
            return Response(
                {"error": f"Failed to save interview evaluation: {e!s}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
