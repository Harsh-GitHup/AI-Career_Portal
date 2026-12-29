# AI Career Portal Agent Guide

## Active Project

- The active application is the root Django project: `career_app/`, `core_project/`, `templates/`, `manage.py`, and root configuration.
- `career-readiness-platform/` is archived/reference material. Do not modify it unless the request names it explicitly.
- Start with the smallest relevant module, view, task, adapter, template, or test. Preserve unrelated work-tree changes.
- Treat `.env`, credentials, uploaded media, databases, caches, and generated files as sensitive or local artifacts. Do not print secrets or commit them.

## Source Boundaries

- API routes are defined in [career_app/urls.py](career_app/urls.py); request behavior is primarily in [career_app/views.py](career_app/views.py).
- Domain models and persistence contracts are in [career_app/models.py](career_app/models.py); serializers are in [career_app/serializers.py](career_app/serializers.py).
- Resume analysis and offline fallback logic are in [career_app/ml_pipeline.py](career_app/ml_pipeline.py) and [career_app/local_nlp.py](career_app/local_nlp.py).
- Background scraping and match generation are in [career_app/tasks.py](career_app/tasks.py) and [career_app/adapters/](career_app/adapters/).
- The active frontend is [templates/index.html](templates/index.html) with assets under [templates/static/](templates/static/), not the nested Vite prototype.
- Use [README.md](README.md) for the full setup, API overview, environment variables, and architecture details. Track prioritized audit remediations (Must fix, Should fix, Nice to have) in [docs/TASKS.md](docs/TASKS.md) and enforce guardrails from [docs/RULES.md](docs/RULES.md). Link to them instead of duplicating those details here.

## Validation

From the repository root, use the project-managed environment when available:

```text
uv run python manage.py check
uv run manage.py test
uv run python -m compileall -q career_app core_project manage.py
uvx ruff format --check career_app core_project manage.py
uvx ruff check career_app core_project manage.py
```

Run the narrowest relevant check first. For a focused Django test, use `uv run manage.py test <target>`. Redis is needed for Celery workers, but ordinary API checks and tests should not require a running worker when tasks are mocked or unavailable.

## Change Rules

- When a request says "fix the attached problem" but no diagnostic, file, line, or error text is available, do not guess. Inspect available diagnostics first; if none are accessible, ask for the exact file, line, and message. Confirm the reported symbol or issue exists before editing.
- Fix confirmed root causes with the smallest compatible change; avoid speculative refactors and unnecessary migrations.
- Add or update a focused regression test for behavior that can be tested.
- Keep dependency changes separate from feature fixes. Inspect both `pyproject.toml`/`uv.lock` and `requirements.txt` before changing versions.
- Validate immediately after each substantive edit, then run the relevant broader check before finishing.
- Do not claim success when a check was unavailable or failed; report the exact command and result. Note that SQLite tests hide Postgres `max_length`/dialect errors (such as `ResumeAnalysis.resume_file` keys).

## Audit Guardrails (`main` @ `9bfbe1c`)

- **Security:** Never interpolate error/server text into `innerHTML` (use `textContent` in `showToast()`), never use `"acl": "public-read"` for resumes or enable unauthenticated `SERVE_MEDIA` in production, require `%PDF-` magic bytes + DRF throttling on uploads/auth/AI routes, require verified Google emails in `SocialLoginAPIView`, sanitize `{e!s}` in all production 500s, use explicit serializer fields (not `"__all__"`), and require `len(SECRET_KEY) >= 32` when `DEBUG=False`.
- **Data & Scale:** Wrap multi-write resume uploads in `transaction.atomic()` without overwriting account identity (`full_name`) or saved `interview_feedbacks`; avoid N+1 `update_or_create()` loops and `GET` DB writes; keep `nightly_refresh_all_profiles()` scoped to distinct `target_role` values for authenticated users.
- **512 MB RAM & Lean Code:** Do not load `torch`/`transformers`/`sentence-transformers`/`spacy` inside web request threads by default on Render Free; do not build on dead `career_app/adapters/{base,course_portal,govt_schemes}.py` or re-add unused `google-genai`, `langchain-community`, or `mysqlclient`. Split `views.py`, `local_nlp.py`, and `app.js` by responsibility only as you touch each area.
- **Frontend (`templates/static/js/app.js`):** Reuse `setLoggedInControls()` / `clearLoggedOutControls()`, retry `csrfFetch()` once on `403`, guard async races (`AbortController`/separate recommendations container), clear pagination on empty results, batch DOM writes instead of `innerHTML +=`, and avoid empty `catch {}` blocks.
