"""Resume section heading detection and line grouping."""

import re

from .constants import (
    _DEGREE_LINE_RE,
    _INSTITUTION_LINE_RE,
    _SECONDARY_EDU_RE,
    _SECTION_ALIASES,
    _SIDEBAR_CONTACT_RE,
)


def _parse_sections_impl(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current_key: str | None = None
    in_edu_sublist = False
    for idx, line in enumerate(lines):
        cleaned_heading = (
            re.sub(r"\s+", " ", re.sub(r"[:\-\s]+$", "", line)).strip().lower()
        )
        # Keep nested Title-Case "Projects:" coursework notes inside education
        if (
            current_key == "education"
            and cleaned_heading in {"projects", "notable projects"}
            and line.rstrip().endswith(":")
            and not line.isupper()
        ):
            in_edu_sublist = True
            continue
        if cleaned_heading in _SECTION_ALIASES:
            in_edu_sublist = False
            current_key = _SECTION_ALIASES[cleaned_heading]
            sections.setdefault(current_key, [])
            continue
        if in_edu_sublist:
            # Resume real education entries after nested "Projects:" coursework sub-bullets
            if (
                _DEGREE_LINE_RE.search(line)
                or _SECONDARY_EDU_RE.search(line)
                or _INSTITUTION_LINE_RE.search(line)
            ):
                in_edu_sublist = False
            else:
                continue
        if ":" in line:
            prefix, rest = line.split(":", 1)
            prefix_key = prefix.strip().lower()
            if prefix_key in _SECTION_ALIASES and rest.strip():
                if current_key == "education" and prefix_key == "projects":
                    continue
                current_key = _SECTION_ALIASES[prefix_key]
                sections.setdefault(current_key, []).append(rest.strip())
                continue
        # Stop bottom-rendered 2-column sidebar contact blocks from leaking into education/certs
        if current_key in {"education", "certifications", "achievements"}:
            if _SIDEBAR_CONTACT_RE.match(line):
                current_key = "sidebar"
                sections.setdefault(current_key, [])
                continue
            if idx + 2 < len(lines) and (
                _SIDEBAR_CONTACT_RE.match(lines[idx + 1])
                or _SIDEBAR_CONTACT_RE.match(lines[idx + 2])
            ):
                current_key = "sidebar"
                sections.setdefault(current_key, [])
                continue
        if current_key is not None:
            sections[current_key].append(line)
    return sections
