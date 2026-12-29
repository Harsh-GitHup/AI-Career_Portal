"""Text and skill normalization helpers for extracted PDF resume content."""

import html
import re

from .constants import (
    _CANONICAL_SKILL_MAP,
    _KERNING_STOP_TAILS,
    _LATEX_PREAMBLE_LINE_RE,
    _PLUS_CODE_RE,
    _PUA_BULLET_RE,
    _SECTION_ALIASES,
)


def _canonicalize_skill(skill: str) -> str:
    cleaned = skill.strip()
    if not cleaned:
        return ""
    return _CANONICAL_SKILL_MAP.get(cleaned.casefold(), cleaned)


def _reconstruct_word_per_line(lines: list[str]) -> list[str]:
    """Rejoin word-per-line PDF extraction tokens back into natural lines cleanly."""
    if len(lines) < 20:
        return lines
    single_word = sum(1 for ln in lines if len(ln.split()) <= 1)
    if (single_word / len(lines)) <= 0.55:
        return lines

    merged: list[str] = []
    buf: list[str] = []

    def flush_buf() -> None:
        if buf:
            merged.append(" ".join(buf))
            buf.clear()

    heading_words = {
        "EDUCATION",
        "EXPERIENCE",
        "PROJECTS",
        "SKILLS",
        "ACTIVITIES",
        "ADDITIONAL",
        "SUMMARY",
        "CERTIFICATIONS",
        "ACHIEVEMENTS",
        "AWARDS",
        "INTERNSHIPS",
        "WORK",
        "UNIVERSITY",
        "TECHNICAL",
    }
    for idx, tok in enumerate(lines):
        if tok in {"•", "●"}:
            flush_buf()
            buf.append("•")
            continue
        if tok.startswith(("• ", "● ")):
            flush_buf()
            buf.append(tok)
            continue
        # Flush finished bullet line if an ALL-CAPS section/project title begins next
        if (
            buf
            and buf[0] == "•"
            and len(buf) > 4
            and tok.isupper()
            and len(tok) >= 3
            and idx + 1 < len(lines)
            and (lines[idx + 1].isupper() or lines[idx + 1] == "-")
        ):
            flush_buf()
        completes_alias = (
            " ".join([*buf, tok]).lower() in _SECTION_ALIASES if buf else False
        )
        is_section_start = (
            tok in heading_words
            and not completes_alias
            and (
                not all(w.isupper() for w in buf)
                or tok.lower() in _SECTION_ALIASES
                or (
                    idx + 1 < len(lines)
                    and f"{tok} {lines[idx + 1]}".lower() in _SECTION_ALIASES
                )
            )
        )
        if buf and is_section_start:
            flush_buf()
            buf.append(tok)
            if " ".join(buf).lower() in _SECTION_ALIASES:
                flush_buf()
            continue
        # Flush before contact separator/email/CGPA when already holding heading/name
        if (
            buf
            and buf[-1] not in {"•"}
            and re.match(
                r"^(?:\+91|cumulative|b\.?tech|m\.?tech|b\.?sc|bca|mca)\b",
                tok,
                re.IGNORECASE,
            )
        ):
            flush_buf()
        # Flush when transitioning from an ALL-CAPS header phrase into normal prose/role text
        if (
            buf
            and len(buf) >= 1
            and buf[0] != "•"
            and not buf[-1].endswith(",")
            and all(re.fullmatch(r"[A-Z0-9&,\-]{1,25}", w) for w in buf)
            and re.match(r"^[A-Z][a-z]", tok)
            and not re.fullmatch(r"\d{2}/\d{4}", tok)
        ):
            flush_buf()
        buf.append(tok)
        # Flush immediately when completing an email, date-range tail, or known heading
        if (
            "@" in tok
            or (
                re.fullmatch(r"(?:0?[1-9]|1[0-2])/\d{4}|\d{4}", tok)
                and len(buf) >= 2
                and buf[0] != "•"
                and buf[-2] == "-"
            )
            or " ".join(buf).lower() in _SECTION_ALIASES
        ):
            flush_buf()
    flush_buf()
    return merged


def _normalize_pdf_text(text: str) -> str:
    if not text:
        return ""
    normalized = html.unescape(text)
    normalized = (
        normalized.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    )
    normalized = _PUA_BULLET_RE.sub("• ", normalized)

    raw_non_empty = [ln.strip() for ln in normalized.split("\n") if ln.strip()]
    if raw_non_empty and len(raw_non_empty) >= 20:
        single_ratio = sum(1 for ln in raw_non_empty if len(ln.split()) <= 1) / len(
            raw_non_empty
        )
        if single_ratio > 0.55:
            normalized = "\n".join(_reconstruct_word_per_line(raw_non_empty))

    cleaned_lines: list[str] = []
    for raw_line in normalized.split("\n"):
        stripped = raw_line.strip()
        if _LATEX_PREAMBLE_LINE_RE.match(stripped):
            continue
        # Repair common uppercase kerning splits ("CGP A" -> "CGPA", "A TM" -> "ATM", "B. T ech" -> "B.Tech")
        line = re.sub(r"\bCGP\s+A\b", "CGPA", raw_line)
        line = re.sub(r"\bA\s+TM\b", "ATM", line)
        line = re.sub(r"\b([BM])\.\s*T\s+ech\b", r"\1.Tech", line)
        # Collapse spaced-out single-character runs of 4+ chars ("S e l f" -> "Self")
        line = re.sub(
            r"(?<![A-Za-z])(?:[A-Za-z] ){3,}[A-Za-z](?![A-Za-z])",
            lambda m: m.group(0).replace(" ", ""),
            line,
        )
        # Rejoin split leading capital letter ("T echnical" -> "Technical", "V oice" -> "Voice")
        line = re.sub(
            r"(?<![A-Za-z])([B-HJ-Z])\s+([a-z]{2,})\b",
            lambda m: (
                m.group(0)
                if m.group(2) in _KERNING_STOP_TAILS
                else f"{m.group(1)}{m.group(2)}"
            ),
            line,
        )
        cleaned_lines.append(line)
    normalized = "\n".join(cleaned_lines)

    # Rejoin date ranges split across lines (e.g. "September 2023 –\nDecember 2023")
    normalized = re.sub(
        r"([–—-])\s*\n\s*(\w+\s+\d{4}|Present|Current)",
        r"\1 \2",
        normalized,
        flags=re.IGNORECASE,
    )
    # Rejoin words broken across PDF line wraps (e.g. "elim-\ninating"), preserving common hyphenated prefixes
    _keep_hyphen = {
        "to",
        "end",
        "full",
        "real",
        "low",
        "high",
        "multi",
        "role",
        "pre",
        "non",
        "co",
        "e",
        "up",
    }

    def _rejoin_hyphen(match: re.Match[str]) -> str:
        left, right = match.group(1), match.group(2)
        if left.lower() in _keep_hyphen:
            return f"{left}-{right}"
        return f"{left}{right}"

    normalized = re.sub(
        r"([A-Za-z]{2,})-\s*\n\s*([a-z]{2,})", _rejoin_hyphen, normalized
    )
    return normalized


def _clean_candidate_line(line: str) -> list[str]:
    if _PLUS_CODE_RE.search(line):
        return []
    if re.search(
        r"\b(?:lane\s+no|sector\s+\d+|near\s+\w+|petrol\s+pump|pin\s*code)\b",
        line,
        re.IGNORECASE,
    ):
        return []
    stripped_contacts = re.sub(r"\S+@\S+", " ", line)
    stripped_contacts = re.sub(
        r"(?:https?://)?(?:www\.)?(?:linkedin|github)\.com\S*|harshkesharwani\.vercel\.app\S*",
        " ",
        stripped_contacts,
        flags=re.IGNORECASE,
    )
    stripped_contacts = re.sub(r"\+?\d[\d\s\-()]{6,}", " ", stripped_contacts)
    results: list[str] = []
    for part in re.split(r"\s*[|•●—–◇]\s*|\s+-\s+|,", stripped_contacts):
        part_clean = re.sub(r"\s+John\s+Doe$", "", part.strip(), flags=re.IGNORECASE)
        part_clean = re.sub(r"[^A-Za-z\s'.]", " ", part_clean).strip()
        part_clean = re.sub(r"\s+", " ", part_clean)
        if part_clean:
            results.append(part_clean.title() if part_clean.isupper() else part_clean)
    return results
