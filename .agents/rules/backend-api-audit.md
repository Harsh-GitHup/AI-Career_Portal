---
description: Project guardrails for treating AI-Career_Portal as a backend REST API with templates/ as a separate test frontend, lean [ml] dependencies, private UploadThing storage, and review-branch discipline.
---

# Backend API & Audit Guardrails

- **Backend-API-Only + Separate Test Frontend:** Treat the root Django project (`career_app/`, `core_project/`) strictly as a JSON REST API. Treat `templates/` as a separate vanilla HTML/CSS/JS frontend used for cross-origin testing (e.g., `http://127.0.0.1:3000` -> `http://127.0.0.1:8000/api`)—do not couple API responses to Django templates or introduce a frontend build step in `templates/`.
- **Optional `[ml]` Extra & `requirements.txt`:** `requirements.txt` is compiled from `pyproject.toml` via `uv pip compile pyproject.toml -o requirements.txt`. Keep `torch`, `transformers`, `sentence-transformers`, `spacy`, and `en-core-web-sm` in `[project.optional-dependencies] ml` gated behind `ENABLE_HEAVY_LOCAL_NLP=False` so default Render builds stay lean.
- **UploadThing Private Storage Prerequisite:** Private PDF uploads (`"acl": "private"`) require enabling *Allow Overriding ACL per request* (or default `private`) in the UploadThing dashboard; serve private files only through ownership-checked `GET /api/resume-history/<id>/file/` (`POST /v6/requestFileAccess` signed URLs for UploadThing, `FileResponse` locally).
- **Review Branch Discipline:** Land multi-commit refactors/audits on a dedicated local review branch from current `main` (`git log -n 1 --oneline main`); never push to `origin` unless explicitly requested.
- **Backend/React Contract Parity:** `D:\IMPORTANT\Projects\careerai-frontend` is the primary React SPA; `test/ui:frontend/` is a synced copy (keep `main` and `fix/audit-remediation` free of `frontend/`). Whenever backend response shapes change (`resume_file_url`, `candidate_name`, `persisted`, `profile_id`, `analysis_id`, CSRF), update TypeScript types, API client retries, and tests in `careerai-frontend` and mirror to `test/ui:frontend/`.
- **Test Isolation From Local `.env`:** Any test reloading `core_project/settings.py` must patch `dotenv.load_dotenv` so local `.env` flags (`SERVE_MEDIA`, `ENABLE_HEAVY_LOCAL_NLP`) never leak into assertions.
- **Cross-Origin Dev Cookie Invariant:** Keep `SESSION_COOKIE_SAMESITE` / `CSRF_COOKIE_SAMESITE` at `Lax` whenever `*_COOKIE_SECURE` is `False` (HTTP local dev). Reserve `SameSite=None` strictly for HTTPS production.
