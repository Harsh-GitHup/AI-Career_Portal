import logging
import os
import threading

import pypdf
from django.conf import settings
from django.db import close_old_connections, transaction
from django.http import FileResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from rest_framework import generics, status, viewsets
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from ..local_nlp_trainer import register_discovered_role, train_and_save_role_classifier
from ..matching import sync_profile_matches
from ..ml_pipeline import analyze_resume
from ..models import AcademicRecord, ProfileMatch, ResumeAnalysis, StudentProfile
from ..serializers import (
    AcademicRecordSerializer,
    ResumeAnalysisSerializer,
    StudentProfileSerializer,
)
from ..tasks import retrain_role_classifier_task, run_universal_scraper

logger = logging.getLogger(__name__)


def _schedule_role_classifier_retrain() -> None:
    """Queue classifier retraining via Celery, falling back to a daemon thread."""
    try:
        retrain_role_classifier_task.delay()
        return
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Celery retrain unavailable (%s); retraining role classifier in background thread.",
            type(exc).__name__,
        )

    def _run_retrain() -> None:
        try:
            summary = train_and_save_role_classifier()
            logger.info(
                "Background retrain complete: %d samples across %d classes.",
                summary["total_samples"],
                len(summary["class_counts"]),
            )
        except Exception:
            logger.exception("Background role classifier retraining failed.")
        finally:
            close_old_connections()

    threading.Thread(
        target=_run_retrain, name="role-classifier-retrain", daemon=True
    ).start()


class AnonUploadRateThrottle(SimpleRateThrottle):
    """Throttle anonymous resume uploads per client IP."""

    scope = "upload_anon"

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": self.get_ident(request),
        }


class UserUploadRateThrottle(SimpleRateThrottle):
    """Throttle authenticated resume uploads per user ID."""

    scope = "upload_user"

    def get_cache_key(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": str(request.user.pk),
        }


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


def _compute_readiness_score(analysis) -> int:
    num_skills = len(analysis.extracted_skills)
    num_gaps = len(analysis.skill_gaps)
    total_req = num_skills + num_gaps

    skill_score = (num_skills / total_req * 40) if total_req > 0 else 0
    exp_score = min(30, len(analysis.experience) * 10)
    proj_score = min(30, len(analysis.projects) * 10)

    raw_score = 30 + skill_score + exp_score + proj_score - (num_gaps * 2)
    return int(max(35, min(100, raw_score)))


class UploadResumeAPIView(APIView):
    """Parses resume PDF, stores profile in DB for signed-in users, and queues match scoring."""

    permission_classes = (AllowAny,)
    throttle_classes = (AnonUploadRateThrottle, UserUploadRateThrottle)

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

        pdf_bytes = resume_file.read()
        if not pdf_bytes.startswith(b"%PDF-"):
            return Response(
                {"error": "Uploaded file is not a valid PDF document."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        resume_file.seek(0)

        try:
            analysis = analyze_resume(pdf_bytes)
            target_role = (
                analysis.target_professions[0]
                if analysis.target_professions
                else "Junior Analyst"
            )
            readiness_score = _compute_readiness_score(analysis)
            candidate_name = str(analysis.full_name or "")[:255]

            if not request.user.is_authenticated:
                return Response(
                    {
                        "profile_id": None,
                        "analysis_id": None,
                        "persisted": False,
                        "full_name": analysis.full_name,
                        "candidate_name": analysis.full_name,
                        "target_role": target_role,
                        "readiness_score": readiness_score,
                        "extracted_skills": analysis.extracted_skills,
                        "current_skills": analysis.extracted_skills,
                        "skill_gaps": analysis.skill_gaps,
                        "recommended_courses": analysis.recommended_courses,
                        "resume_improvements": analysis.resume_improvements,
                        "interview_questions": analysis.interview_questions,
                        "bio": analysis.summary,
                        "projects": analysis.projects,
                        "experience": analysis.experience,
                        "academic_records": analysis.academic_records,
                        "academics": analysis.academic_records,
                    },
                    status=status.HTTP_200_OK,
                )

            role_created = False
            with transaction.atomic():
                profile, _ = StudentProfile.objects.get_or_create(user=request.user)
                resolved_role, role_created = register_discovered_role(
                    target_role,
                    analysis.extracted_skills,
                    source="resume",
                )
                if resolved_role:
                    target_role = resolved_role

                existing_name = (profile.full_name or "").strip()
                if (
                    not existing_name or existing_name == "Student"
                ) and candidate_name.strip():
                    profile.full_name = candidate_name

                profile.target_role = target_role
                profile.current_skills = analysis.extracted_skills
                profile.skill_gaps = analysis.skill_gaps
                profile.resume_improvements = analysis.resume_improvements
                profile.interview_questions = analysis.interview_questions
                if not isinstance(profile.interview_feedbacks, dict):
                    profile.interview_feedbacks = {}
                profile.bio = analysis.summary
                profile.projects = analysis.projects
                profile.experience = analysis.experience
                profile.readiness_score = readiness_score
                profile.save()

                analysis_record = ResumeAnalysis.objects.create(
                    user=request.user,
                    candidate_name=candidate_name,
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

                if analysis.academic_records:
                    profile.academics.all().delete()
                    for record in analysis.academic_records:
                        try:
                            with transaction.atomic():
                                AcademicRecord.objects.create(
                                    student=profile,
                                    degree=str(record.get("degree", "Unknown Degree"))[
                                        :150
                                    ],
                                    institution=str(
                                        record.get("institution", "Unknown Institution")
                                    )[:200],
                                    graduation_year=int(
                                        record.get("graduation_year", 2024)
                                    ),
                                    cgpa=float(record.get("cgpa", 0.0)),
                                )
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(
                                "Failed to save academic record %s: %s", record, exc
                            )

                ProfileMatch.objects.filter(
                    profile=profile, is_bookmarked=False, cover_letter=""
                ).delete()
                if role_created and getattr(settings, "AUTO_RETRAIN_ON_NEW_ROLE", True):
                    transaction.on_commit(_schedule_role_classifier_retrain)

            # Trigger Celery scraper after commit, or score active catalog inline if Redis is down
            try:
                run_universal_scraper.delay(profile.id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Background tasks skipped (Redis may be down); running inline match scoring: %s",
                    exc,
                )
                with transaction.atomic():
                    sync_profile_matches(profile)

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
                    "analysis_id": analysis_record.id,
                    "persisted": True,
                    "full_name": profile.full_name,
                    "candidate_name": analysis.full_name,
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

        except pypdf.errors.PdfReadError as exc:
            payload = {
                "error": "Failed to parse the uploaded PDF. Please ensure it is a valid, readable PDF."
            }
            if settings.DEBUG:
                payload["details"] = str(exc)
            return Response(payload, status=status.HTTP_400_BAD_REQUEST)
        except ValueError as exc:
            msg = str(exc)
            if "pdf" in msg.lower() or "text" in msg.lower():
                error_msg = "Uploaded PDF contains no readable text."
            else:
                error_msg = "Invalid resume upload."
            payload = {"error": error_msg}
            if settings.DEBUG:
                payload["details"] = msg
            return Response(payload, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.exception("Resume upload processing failed")
            payload = {"error": "Failed to process the uploaded resume."}
            if settings.DEBUG:
                payload["details"] = str(exc)
            return Response(payload, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ResumeAnalysisHistoryAPIView(generics.ListAPIView):
    """Fetch all past resume analysis results for the logged-in user."""

    serializer_class = ResumeAnalysisSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        return ResumeAnalysis.objects.filter(user=self.request.user).order_by(
            "-created_at"
        )


class ResumeAnalysisFileAPIView(APIView):
    """Serve an uploaded resume PDF privately to its owner via signed redirect or FileResponse."""

    permission_classes = (IsAuthenticated,)

    def get(self, request, analysis_id, *args, **kwargs):
        analysis = get_object_or_404(ResumeAnalysis, id=analysis_id, user=request.user)
        if not analysis.resume_file:
            return Response(
                {"error": "Resume file not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        storage = analysis.resume_file.storage
        if hasattr(storage, "get_signed_url"):
            try:
                signed_url = storage.get_signed_url(
                    analysis.resume_file.name, expires_in=300
                )
                if not signed_url:
                    raise RuntimeError("Signed URL was empty.")
            except Exception:
                logger.exception(
                    "Failed to generate signed URL for resume analysis %s", analysis.id
                )
                return Response(
                    {"error": "Unable to retrieve resume file."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            return HttpResponseRedirect(signed_url)

        try:
            fh = analysis.resume_file.open("rb")
        except FileNotFoundError:
            return Response(
                {"error": "Resume file not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        filename = os.path.basename(analysis.resume_file.name) or "resume.pdf"
        return FileResponse(
            fh,
            as_attachment=False,
            filename=filename,
            content_type="application/pdf",
        )
