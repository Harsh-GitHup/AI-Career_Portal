"""Offline NLP helpers, lazy model loaders, and resume parser package."""

from .generators import evaluate_local_interview_answer, generate_local_cover_letter
from .models import get_sentence_model, get_spacy, get_zero_shot
from .parser import LocalNLPResumeParser, normalize_discovered_role

__all__ = [
    "LocalNLPResumeParser",
    "evaluate_local_interview_answer",
    "generate_local_cover_letter",
    "get_sentence_model",
    "get_spacy",
    "get_zero_shot",
    "normalize_discovered_role",
]
