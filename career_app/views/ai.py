import logging
import os

from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..local_nlp import evaluate_local_interview_answer, generate_local_cover_letter
from ..models import Opportunity, ProfileMatch, ResumeAnalysis, StudentProfile

logger = logging.getLogger(__name__)


class ChatbotAPIView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "ai"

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

        api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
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


class GenerateCoverLetterAPIView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "ai"

    def post(self, request, opp_id, *args, **kwargs):
        opportunity = get_object_or_404(Opportunity, id=opp_id)
        profile = get_object_or_404(StudentProfile, user=request.user)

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

        api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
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
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Cover letter provider unavailable; using local fallback: %s",
                    type(exc).__name__,
                )

        if not cover_letter:
            cover_letter = generate_local_cover_letter(profile, opportunity)

        try:
            match.cover_letter = cover_letter
            match.save(update_fields=["cover_letter"])
            return Response({"cover_letter": cover_letter}, status=status.HTTP_200_OK)
        except Exception as exc:
            logger.exception("Failed to generate cover letter")
            payload = {"error": "Failed to generate cover letter."}
            if settings.DEBUG:
                payload["details"] = str(exc)
            return Response(payload, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class InterviewEvaluationAPIView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_scope = "ai"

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

        if analysis_id is not None:
            analysis = ResumeAnalysis.objects.filter(
                id=analysis_id, user=request.user
            ).first()
            if analysis is None:
                return Response(
                    {"error": "Resume analysis not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        else:
            analysis = (
                ResumeAnalysis.objects.filter(user=request.user)
                .order_by("-created_at")
                .first()
            )

        feedback = None
        api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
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
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Interview evaluation provider unavailable; using local fallback: %s",
                    type(exc).__name__,
                )

        if not feedback:
            feedback = evaluate_local_interview_answer(question, answer)

        try:
            profile = StudentProfile.objects.filter(user=request.user).first()
            if profile:
                if not isinstance(profile.interview_feedbacks, dict):
                    profile.interview_feedbacks = {}
                profile.interview_feedbacks[question] = {
                    "answer": answer,
                    "feedback": feedback,
                }
                profile.save(update_fields=["interview_feedbacks"])

            if analysis:
                if not isinstance(analysis.interview_feedbacks, dict):
                    analysis.interview_feedbacks = {}

                analysis.interview_feedbacks[question] = {
                    "answer": answer,
                    "feedback": feedback,
                }
                analysis.save(update_fields=["interview_feedbacks"])

            return Response({"feedback": feedback}, status=status.HTTP_200_OK)
        except Exception as exc:
            logger.exception("Failed to save interview evaluation")
            payload = {"error": "Failed to save interview evaluation."}
            if settings.DEBUG:
                payload["details"] = str(exc)
            return Response(payload, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
