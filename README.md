# 🚀 CareerAI - AI Career Portal

CareerAI is a Django and Django REST Framework application for resume analysis, career readiness, opportunity discovery, interview preparation, and personalized career guidance.

This document is the updated project guide for the active root application. The active application consists of the Django backend in `career_app/` and `core_project/`, plus the vanilla HTML/CSS/JavaScript frontend in `templates/`.

## ✨ What's New

The current project includes the following architecture, NLP/ML, API, template UI, and security updates:

- **Enforced CSRF Session API & Auth Endpoints:** Uses standard DRF `SessionAuthentication` (removed `CsrfExemptSessionAuthentication`), adds `GET /api/auth/csrf/` (`@ensure_csrf_cookie`) for cross-origin `X-CSRFToken` headers (even with `CSRF_COOKIE_HTTPONLY = True`), `GET /api/auth/me/` for lightweight non-throwing session introspection, configurable CORS (`CORS_ALLOWED_ORIGINS`, `CORS_ALLOWED_ORIGIN_REGEXES`, `CORS_ALLOW_CREDENTIALS`), and `SameSite=None`/`Secure` production cookies behind HTTPS proxies (`SECURE_PROXY_SSL_HEADER`).
- **Production Security, CI/CD & Deployment Config:** Defaults `DEBUG` safely to `False`, fails fast if `DJANGO_SECRET_KEY` is missing or left at `"default-insecure-key"` when `DEBUG=False`, defaults `ALLOWED_HOSTS` strictly (`127.0.0.1,localhost` + auto-appended `RENDER_EXTERNAL_HOSTNAME`), validates passwords on `/api/register/` via `AUTH_PASSWORD_VALIDATORS`, hides internal 500 exception details in `UploadResumeAPIView` when `DEBUG=False`, serves static assets via WhiteNoise, ships `.gitattributes` + LF-enforced `build.sh` + `Procfile` + `render.yaml` (Supabase/Upstash/UploadThing, `autoDeploy: false`), and includes `.github/workflows/ci.yml` (lint, deploy checks, tests, smoke build, and Render Deploy Hook trigger on `main`).
- **Persistent Resume Storage (`UploadThingStorage`):** Optional `career_app/storage.py` backend activates automatically when `UPLOADTHING_TOKEN` (v7 base64 JSON) is set, storing uploaded resume PDFs on UploadThing (`https://<appId>.ufs.sh/f/<fileKey>`) and falling back cleanly to `FileSystemStorage` in local dev/CI.
- **Tracked Sanitized Seed Data:** `career_app/data/core_career_data.json` (`5` roles, `28` skills, `10` courses, `25` interview questions — zero user data) is tracked in git so fresh CI/Render deploys seed reliably (`seed_db` raises `CommandError` if missing).
- **DB-Trained Local NLP Classifier & Multi-Format Resume Parser:** `career_app/local_nlp_trainer.py` (`manage.py train_local_nlp`) trains a `scikit-learn` word + character TF-IDF and balanced `LogisticRegression` classifier (`career_app/ml_models/role_classifier.joblib`) directly from `db.sqlite3` (`CareerRole`, `RoleSkill`, `CourseRecommendation`, `Opportunity`), blended with SpaCy NER (`en_core_web_sm`), domain stack alignment, and `sentence_transformers` (`all-MiniLM-L6-v2`) tie-breaking in `career_app/local_nlp.py`. Handles LinkedIn Plus-Code addresses, two-column bottom-sidebar resumes, apostrophe date ranges, STAR-prefixed bullets, trailing CGPA annotations, and PDF kerning/LaTeX artifacts.
- **Resilient Match Scoring & Upload Validation:** Validates uploaded `.pdf` files (extension, non-empty, `<= 10 MB`, readable text), preserves manually saved `AcademicRecord` rows when a PDF yields no parsed academics, and falls back to synchronous inline `ProfileMatch` scoring (`_sync_profile_matches_inline`) whenever Celery/Redis is unavailable.
- **Career Paths, Curated Courses, & Health APIs:** Adds `GET /api/health/` (database readiness), `GET /api/career-paths/` (`?skills=` supported for unauthenticated previews), `GET /api/courses/` (`?skill=` and `?gaps_only=true`), `deadline` ordering on `GET /api/opportunities/`, and N+1 query elimination via precomputed `cover_letter_opp_ids` and `select_related`/`prefetch_related`.
- **Scraper Domain Guards & Seed Course Links:** `UniversalScraperAdapter` (`_is_relevant_scraped_result`) blocks off-domain Bing bleed-through and non-ASCII SEO spam while unescaping HTML entities, and `seed_db` generates platform search links (`SWAYAM`/`NPTEL`, `Coursera`, `Udemy`, `edX`, `LinkedIn Learning`) for seeded courses missing a direct URL.
- **Request Observability Middleware:** `APIRequestAnalysisMiddleware` attaches `X-Request-ID` headers and logs API method, path, status code, authenticated username, and duration in milliseconds.
- **Updated `templates/` Integration (`templates/index.html` & `templates/static/js/app.js`):** Synchronizes sessions on startup via `/api/auth/me/`, renders structured `projects`, `experience`, and `academic_records` without `[object Object]` coercion, displays `/api/career-paths/` and `/api/courses/` recommendations inside AI Resume Builder, supports `Upcoming Deadline` sorting, passes `profile_id` to `/api/chatbot/`, and resolves relative `/media/...` PDF URLs against the Django backend origin.
- **Hybrid Mock Interview & Persistent Feedback:** Supports Web Speech API voice dictation paired with manual transcript editing and saves Gemini or local evaluation feedback across `StudentProfile` and `ResumeAnalysis`.

## 🌟 Main Features

### 📄 Resume intelligence

- Upload a PDF resume through the frontend or `POST /api/upload-resume/`.
- Use Gemini when `GOOGLE_API_KEY` is configured.
- Fall back to local processing when Gemini is unavailable, rate-limited, or not configured.
- Extract candidate name, summary, target professions, skills, skill gaps, projects, experience, academic records, resume improvements, and interview questions.
- Calculate a readiness score from the detected skill gaps and store the latest profile state.
- Preserve authenticated analyses in resume history.

### 🌐 Opportunity hub

- Display jobs, internships, courses, government schemes, fellowships, and other normalized opportunities.
- Filter opportunities by search text, opportunity type, and free/paid status.
- Deduplicate normalized records using a SHA-256 URL hash.
- Run external scraping and matching asynchronously through Celery.
- Show ranked profile matches with matching skills and reasoning.
- Bookmark matches and generate a role-specific cover letter for a selected opportunity.

### 🎤 Interview preparation

- Generate resume-specific technical and behavioral questions.
- Record answers with browser speech recognition when supported.
- Submit answers for Gemini evaluation or the local evaluator.
- Store interview feedback against a resume analysis when an analysis ID is supplied.

### 🤖 Career assistant

- Provide authenticated chatbot conversations.
- Include profile context and top opportunity matches in Gemini prompts.
- Use a lightweight local response engine for common resume, interview, learning, and job questions when the external model is unavailable.

### 🎨 Frontend experience (`templates/`)

- Static dashboard interface served from `templates/index.html` and wired via `templates/static/js/app.js`.
- Dashboard, AI resume builder (presentation optimizations, structured projects/experience/academics, career path matches, and curated gap courses), mock interview, opportunity hub (`Upcoming Deadline`, type, provider, search, and pagination), saved matches, and analysis history modal.
- Session synchronization via `GET /api/auth/me/` on load and `profile_id`-aware AI assistant requests (`POST /api/chatbot/`).
- PDF.js resume preview rendered onto canvases, plus backend-origin resolution for archived `/media/` PDFs in Analysis History.
- English/Hindi language controls using Google Translate integration.
- Tailwind CDN utilities, Font Awesome icons, and project CSS in `templates/static/css/style.css`.

## 🏗️ Architecture

```text
Browser
  |
  | static HTML/CSS/JavaScript
  v
Django REST API (/api/)
  |
  +-- Authentication and session cookies
  +-- Resume analysis orchestration
  +-- Local NLP fallback
  +-- Gemini/LangChain integrations
  +-- Opportunity and recommendation queries
  +-- Cover letters, interview evaluation, and chatbot
  |
  +-- SQLite database (development default)
  +-- Celery worker -> Redis -> scrapers and matching tasks
```

### ⚙️ Backend modules

- `career_app/urls.py`: API routes and DRF router registration.
- `career_app/views.py`: API request handling, validation, authentication boundaries, and inline match fallback.
- `career_app/models.py`: Profiles, academics, opportunities, matches, roles, courses, questions, and resume analyses.
- `career_app/serializers.py`: API response serializers with query-optimized cover letter flags.
- `career_app/middleware.py`: `APIRequestAnalysisMiddleware` for `X-Request-ID` tracing and request duration logging.
- `career_app/ml_pipeline.py`: Gemini/LangChain orchestration, `pdfplumber` layout fallback for word-per-line PDFs, local fallback invocation, and relevance scoring.
- `career_app/storage.py`: Optional `UploadThingStorage` backend for persistent resume PDF storage when `UPLOADTHING_TOKEN` is set.
- `career_app/data/core_career_data.json`: Sanitized catalog seed dataset (`5` roles, `28` skills, `10` courses, `25` interview questions).
- `career_app/local_nlp.py`: Multi-format & word-per-line PDF normalization, stacked name & `MM/YYYY` date extraction, skill extraction, role classification, structured entry parsing, and offline interview/cover-letter helpers.
- `career_app/local_nlp_trainer.py`: `scikit-learn` TF-IDF + `LogisticRegression` trainer/loader backed by `db.sqlite3`.
- `career_app/tasks.py`: Celery scraping, matching, and refresh tasks.
- `career_app/adapters/`: External opportunity source adapters (`universal_scraper.py` with domain/spam filtering, etc.).
- `career_app/management/commands/seed_db.py`: Seed roles, interview questions, and course recommendations with fallback URLs.
- `career_app/management/commands/train_local_nlp.py`: Train and persist `career_app/ml_models/role_classifier.joblib` from `db.sqlite3`.
- `core_project/settings.py`: Django, CORS/CSRF, security headers, REST, WhiteNoise, media, Celery, and logging configuration.
- `core_project/urls.py`: API root (`/`), admin, `/api/`, and configurable `SERVE_MEDIA` routing.
- `core_project/celery.py`: Celery application and scheduled refresh configuration.

### 🖥️ Active frontend modules

- `templates/index.html`: Main application shell and UI views.
- `templates/static/js/app.js`: API calls, state, dashboard rendering, PDF preview, speech recognition, and interactions.
- `templates/static/css/style.css`: Shared frontend styles, scrollbar styling, animation classes, and Google Translate overrides.

## 🗃️ Data Model

- `StudentProfile`: authenticated or anonymous profile, target role, skills, gaps, projects, experience, improvements, questions, and readiness scores.
- `AcademicRecord`: degree, institution, graduation year, and CGPA linked to a student profile.
- `Opportunity`: normalized external or seeded opportunity with provider, type, mode, location, deadline, eligibility, and URL.
- `OpportunitySkill`: skills required by an opportunity.
- `ProfileMatch`: ranked relationship between a profile and an opportunity, including matching skills, reasoning, bookmark state, and cover letter.
- `CareerRole` and `RoleSkill`: seeded role taxonomy used by the local analysis path.
- `CourseRecommendation`: course suggestions associated with a skill.
- `InterviewQuestion`: seeded questions associated with a career role.
- `ResumeAnalysis`: historical analysis result and optional uploaded resume file for an authenticated user.

## 📂 Project Structure

```text
AI-Career_Portal/
├── .github/workflows/
│   └── ci.yml
├── career_app/
│   ├── adapters/
│   ├── data/
│   │   └── core_career_data.json
│   ├── management/commands/
│   │   ├── seed_db.py
│   │   └── train_local_nlp.py
│   ├── migrations/
│   ├── ml_models/
│   │   └── role_classifier.joblib
│   ├── local_nlp.py
│   ├── local_nlp_trainer.py
│   ├── middleware.py
│   ├── ml_pipeline.py
│   ├── models.py
│   ├── serializers.py
│   ├── storage.py
│   ├── tasks.py
│   ├── tests/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── test_unit.py
│   │   ├── test_security.py
│   │   ├── test_integration.py
│   │   └── test_e2e.py
│   ├── urls.py
│   └── views.py
├── core_project/
│   ├── asgi.py
│   ├── celery.py
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
├── templates/
│   ├── index.html
│   └── static/
│       ├── css/style.css
│       └── js/app.js
├── media/resumes/
├── .gitattributes
├── build.sh
├── Procfile
├── render.yaml
├── db.sqlite3
├── manage.py
├── pyproject.toml
├── requirements.txt
├── uv.lock
├── .env.example
└── README.md
```

## 📋 Requirements

- Python 3.11 or newer.
- `uv` recommended, or Python `pip` with a virtual environment.
- Redis for Celery workers and asynchronous opportunity refreshes.
- Optional Gemini API key for cloud AI responses.
- Optional Adzuna and YouTube API credentials for those opportunity sources.
- Optional spaCy `en_core_web_sm` model for the local NLP path.

## 🛠️ Installation

```bash
git clone https://github.com/Harsh-GitHup/AI-Career_Portal.git
cd AI-Career_Portal
uv sync
```

With pip:

```bash
python -m venv .venv
.venv\\Scripts\\activate
python -m pip install -r requirements.txt
```

## 🔐 Configuration

Copy `.env.example` to `.env` and replace the placeholder values. Do not commit `.env` or expose its secrets.

```env
DJANGO_SECRET_KEY=replace-this-in-development
DEBUG=True
ALLOWED_HOSTS=127.0.0.1,localhost

GOOGLE_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.8-flash

# Optional UploadThing v7 Token (base64 JSON) for persistent resume PDF storage
# UPLOADTHING_TOKEN=

REDIS_URL=redis://127.0.0.1:6379/0
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0

ADZUNA_APP_ID=your-adzuna-app-id
ADZUNA_APP_KEY=your-adzuna-app-key
YOUTUBE_API_KEY=your-youtube-api-key
```

Configuration notes:

- `DEBUG` defaults safely to `False` if omitted; `.env.example` sets `DEBUG=True` for local HTTP development.
- `GOOGLE_API_KEY` is optional. Without it, resume analysis and supported assistant features use local NLP/ML fallbacks.
- `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND` default to `REDIS_URL` (supporting Upstash `rediss://` TLS URLs) or `redis://127.0.0.1:6379/0`. If Redis is unavailable during resume upload, match scoring runs synchronously via `_sync_profile_matches_inline`.
- `UPLOADTHING_TOKEN` is optional. When set, `STORAGES["default"]` switches to `career_app.storage.UploadThingStorage`; otherwise uploads use local `FileSystemStorage`.
- SQLite is the default development database at `db.sqlite3` (override with `DATABASE_URL` in production, e.g., Supabase Free Postgres with `?sslmode=require`).
- CORS and CSRF default to local development origins (`http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`, `http://127.0.0.1:5173`) and support `CORS_ALLOWED_ORIGIN_REGEXES`, `RENDER_EXTERNAL_HOSTNAME`, `SESSION_COOKIE_SAMESITE`, and `CSRF_COOKIE_SAMESITE`.
- `SERVE_MEDIA` defaults to `True` so uploaded resume previews remain accessible across `/media/`; `SECURE_SSL_REDIRECT` and `SECURE_HSTS_SECONDS` (`31536000` default) activate automatically when `DEBUG=False`.
- The project timezone is `Asia/Kolkata`.
- Replace `DJANGO_SECRET_KEY`, restrict `ALLOWED_HOSTS`, and deploy behind HTTPS before going live.

## 🗄️ Database Initialization & Local NLP Training

```bash
uv run manage.py migrate
uv run manage.py seed_db
uv run manage.py train_local_nlp
```

`train_local_nlp` builds a stratified-validated TF-IDF + `LogisticRegression` artifact (`career_app/ml_models/role_classifier.joblib`) directly from seeded `CareerRole`, `RoleSkill`, `CourseRecommendation`, `InterviewQuestion`, and filtered `Opportunity` records in `db.sqlite3`.

To seed from another compatible JSON file:

```bash
uv run manage.py seed_db --file path/to/core_career_data.json
```

## ▶️ Running Locally

### 🔌 Django API

```bash
uv run manage.py runserver
```

- API: `http://127.0.0.1:8000/api/`
- Admin: `http://127.0.0.1:8000/admin/`
- Development media: `http://127.0.0.1:8000/media/`

### 🌍 Static frontend

In a separate terminal:

```bash
uv run python -m http.server 3000 -d templates
```

Open `http://127.0.0.1:3000` in a browser. The frontend calls the API at `http://127.0.0.1:8000` and sends credentials for session authentication.

### ⚡ Celery worker

Start Redis first. On Windows, use the solo pool:

```bash
uv run celery -A core_project worker --loglevel=info -P solo
```

For scheduled refreshes, run Celery Beat separately:

```bash
uv run celery -A core_project beat --loglevel=info
```

The API can still serve synchronous requests when Redis is unavailable, but background scraping and matching will be skipped or retried.

## 🔗 API Reference

Root URL (`/` -> `api_root`) returns service metadata, and all feature endpoints are prefixed with `/api/` (including `GET /api/health/` for database connectivity health checks).

### 🔑 Authentication

| Method | Route                | Purpose                                                     |
| ------ | -------------------- | ----------------------------------------------------------- |
| `GET`  | `/api/auth/csrf/`    | Issue CSRF cookie and return `csrfToken` for `X-CSRFToken` headers   |
| `GET`  | `/api/auth/me/`      | Inspect current session state and profile without 401/403            |
| `POST` | `/api/register/`     | Create an account (validated via `AUTH_PASSWORD_VALIDATORS`)         |
| `POST` | `/api/login/`        | Start a session with username and password                  |
| `POST` | `/api/logout/`       | End the current session                                     |
| `POST` | `/api/social-login/` | Verify a Google OAuth ID token and start a session          |

### 📑 Profile and resume

| Method                  | Route                  | Purpose                                                  |
| ----------------------- | ---------------------- | -------------------------------------------------------- |
| `GET/POST/PATCH/DELETE` | `/api/profiles/`       | Manage the authenticated user's profile                  |
| `GET/POST/PATCH/DELETE` | `/api/academics/`      | Manage academic records scoped to the authenticated user |
| `POST`                  | `/api/upload-resume/`  | Analyze a `.pdf` (<= 10 MB) and update profile data      |
| `GET`                   | `/api/resume-history/` | List historical resume analyses                          |

### 🎯 Opportunities, career paths, and courses

| Method | Route                                 | Purpose                                                |
| ------ | ------------------------------------- | ------------------------------------------------------ |
| `GET`  | `/api/opportunities/`                 | List active opportunities (`is_active=True`)           |
| `GET`  | `/api/opportunities/types/`           | List distinct active opportunity types                 |
| `GET`  | `/api/opportunities/providers/`       | List normalized active opportunity providers           |
| `GET`  | `/api/career-paths/`                  | Score career roles (`?skills=` optional for guests)    |
| `GET`  | `/api/courses/`                       | List curated courses (`?skill=`, `?gaps_only=true`)    |
| `GET`  | `/api/recommendations/`               | Get active ranked matches (preserves bookmarked items) |
| `POST` | `/api/bookmark/<opp_id>/`             | Toggle a match bookmark for an opportunity ID          |
| `POST` | `/api/cover-letter/<opportunity_id>/` | Generate or return a saved cover letter                |
| `GET`  | `/api/cover-letter-history/`          | List active saved cover letters for the current user   |

Opportunity list query parameters include:

- `search`: search title, provider, description, and required skills.
- `type`: filter by opportunity type, case-insensitively.
- `provider`: filter by opportunity provider name (`istartswith`).
- `is_free`: filter with `true` or `false`.
- `ordering`: sort by `-created_at`, `title`, or `deadline` (soonest deadlines first, nulls last).

### 💬 Interview and assistant

| Method | Route                      | Purpose                                                         |
| ------ | -------------------------- | --------------------------------------------------------------- |
| `GET`  | `/api/health/`             | Database health check (`200 ok` / `503 degraded`)               |
| `POST` | `/api/interview-evaluate/` | Evaluate a question and answer using Gemini or a local fallback |
| `POST` | `/api/chatbot/`            | Ask the authenticated contextual assistant (`profile_id` opt.)  |

Authenticated endpoints require the session created by login, registration, or social login. The `templates/` frontend uses `credentials: 'include'` for cross-origin local development.

## 📤 Resume Upload Response

A successful `POST /api/upload-resume/` returns the updated profile summary, including:

- `profile_id`
- `full_name`
- `target_role`
- `readiness_score`
- `extracted_skills` (and `current_skills`)
- `skill_gaps`
- `recommended_courses`
- `resume_improvements`
- `interview_questions`
- `bio`
- `projects` (structured objects `{title, tech_stack, duration, description}` or strings)
- `experience` (structured objects `{title, company, duration, description}` or strings)
- `academic_records` (and `academics`)

The upload flow updates existing academic records only when the uploaded PDF yields parsed education entries, stores an authenticated history entry, refreshes stale unbookmarked/un-lettered matches, and triggers Celery scraping (or synchronous inline match scoring when Redis is unavailable).

## 🧪 Testing and Quality Checks

Run the Django configuration check:

```bash
uv run python manage.py check
uv run python manage.py check --deploy
```

Run the full test suite or target individual layers for fast feedback:

```bash
uv run manage.py test
uv run manage.py test career_app.tests.test_unit
uv run manage.py test career_app.tests.test_security
uv run manage.py test career_app.tests.test_integration
uv run manage.py test career_app.tests.test_e2e
```

Run Python syntax validation:

```bash
uv run python -m compileall -q career_app core_project manage.py
```

Run formatting and lint checks:

```bash
uvx ruff format --check career_app core_project manage.py
uvx ruff check career_app core_project manage.py
```

Apply Ruff formatting only when intentionally updating formatting:

```bash
uvx ruff format career_app core_project manage.py
```

The 46 tests split across `career_app/tests/` cover:

- `test_unit.py` (6): Celery fail-fast configuration, scraper domain/spam guards, DB-trained TF-IDF + `LogisticRegression` classifier, multi-format resume parsing, and word-per-line + `MM/YYYY` PDF extraction.
- `test_security.py` (13): authentication boundaries (`profiles`, `auth/me`), enforced DRF CSRF + `/api/auth/csrf/`, `AUTH_PASSWORD_VALIDATORS` enforcement on `/api/register/`, sanitized 500 error responses on `/api/upload-resume/` when `DEBUG=False`, `UploadThingStorage` token parsing & presigned upload, user-scoped histories, Google OAuth configuration & token guards, unauthenticated `user_id` spoofing prevention, non-PDF/empty upload rejection, CORS/CSRF dev origins, and production deploy security checks (`DEBUG=False`).
- `test_integration.py` (24): registration/login, opportunity search/filtering/`deadline` ordering/active-only types & providers, `/api/health/` tracing headers, `/api/career-paths/`, `/api/courses/` (`skill` & `gaps_only`), academic CRUD, recommendations & bookmarks, and chatbot/cover-letter/interview local fallbacks.
- `test_e2e.py` (3): end-to-end resume upload persistence (profile, academics, inline match scoring) through downstream career path & recommendation endpoints.

Waitress / Gunicorn deployment helper files (`Procfile`, `build.sh`, `render.yaml`) are included at the repository root. Note: when testing `manage.py check --deploy` locally while `.env` sets `DEBUG=True`, temporarily override `DEBUG=False` in the shell (e.g., `$env:DEBUG="False"; uv run manage.py check --deploy`).

## 🛡️ Security and Operational Notes

- Never commit `.env`, API keys, uploaded resumes, local databases, or generated caches.
- Keep authenticated querysets scoped to the current user.
- Use HTTPS and secure cookies in production.
- Replace the development `SECRET_KEY` and wildcard hosts before deployment.
- Configure a real database and persistent media storage for production.
- Redis is required for reliable background scraping and scheduled refreshes.
- External provider calls should be treated as optional because quota, network, and provider model availability can change.
- Uploaded documents should be valid, readable PDFs and should be validated before production use at the deployment boundary.
- **Production Server:** The application is pre-configured with `whitenoise` for robust static file serving and WSGI request handling.
  - **Linux/Mac/WSL:** Run it in production with `uv run gunicorn core_project.wsgi:application --bind 0.0.0.0:8000`.
  - **Windows:** Gunicorn does not support Windows natively. You can use `waitress` instead: `uv add waitress` then `uv run waitress-serve --listen=127.0.0.1:8000 core_project.wsgi:application`.

## 🤝 Contributing

1. Make a focused change in the active root application.
2. Preserve unrelated worktree changes and archived material.
3. Run the narrowest relevant test first.
4. Run Django checks and formatting/lint checks before opening a pull request.
5. Document API, model, configuration, or setup changes.

## 📜 License

See [LICENSE](LICENSE).
