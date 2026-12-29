"""Thread-safe lazy loaders for optional heavy local NLP models."""

import logging
import os
import threading

# Suppress HuggingFace and Transformers warnings when optional ML models are enabled
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"

logger = logging.getLogger(__name__)

_nlp = None
_zero_shot = None
_sentence_model = None

_nlp_lock = threading.Lock()
_zero_shot_lock = threading.Lock()
_sentence_model_lock = threading.Lock()

_TRUTHY_VALUES = {"1", "true", "yes", "on"}


def _is_heavy_local_nlp_enabled() -> bool:
    """Return True only when ENABLE_HEAVY_LOCAL_NLP is explicitly enabled."""
    try:
        from django.conf import settings
    except ImportError:
        settings = None

    if settings is not None and settings.configured:
        value = getattr(settings, "ENABLE_HEAVY_LOCAL_NLP", None)
        if value is not None:
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in _TRUTHY_VALUES

    return os.getenv("ENABLE_HEAVY_LOCAL_NLP", "false").strip().lower() in (
        _TRUTHY_VALUES
    )


def get_spacy():
    """Lazily load en_core_web_sm when ENABLE_HEAVY_LOCAL_NLP is enabled."""
    global _nlp
    if not _is_heavy_local_nlp_enabled():
        return None
    if _nlp is None:
        with _nlp_lock:
            if _nlp is None:
                try:
                    import spacy

                    _nlp = spacy.load("en_core_web_sm")
                except Exception as e:  # noqa: BLE001
                    logger.warning("SpaCy load error: %s", e)
                    return None
    return _nlp


def get_zero_shot():
    """Lazily load the transformers zero-shot pipeline when enabled."""
    global _zero_shot
    if not _is_heavy_local_nlp_enabled():
        return None
    if _zero_shot is None:
        with _zero_shot_lock:
            if _zero_shot is None:
                try:
                    from transformers import pipeline

                    _zero_shot = pipeline(
                        "zero-shot-classification",
                        model="typeform/distilbert-base-uncased-mnli",
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("Transformers zero-shot load error: %s", e)
                    return None
    return _zero_shot


def get_sentence_model():
    """Lazily load SentenceTransformer when ENABLE_HEAVY_LOCAL_NLP is enabled."""
    global _sentence_model
    if not _is_heavy_local_nlp_enabled():
        return None
    if _sentence_model is None:
        with _sentence_model_lock:
            if _sentence_model is None:
                try:
                    from sentence_transformers import SentenceTransformer

                    try:
                        _sentence_model = SentenceTransformer(
                            "all-MiniLM-L6-v2", local_files_only=True
                        )
                    except Exception:  # noqa: BLE001
                        _sentence_model = SentenceTransformer("all-MiniLM-L6-v2")
                except Exception as e:  # noqa: BLE001
                    logger.warning("Sentence-transformers load error: %s", e)
                    return None
    return _sentence_model
