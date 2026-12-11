# Zesto – Review Insights

## Overview
**Zesto – Review Insights** helps Priya (Product Manager at Zesto) turn hundreds of customer app-store reviews into clear, actionable insights. It imports reviews from CSV, uses an LLM in the background to dynamically discover themes, sub-themes, and sentiment, and presents an interactive dashboard with drill-down into the exact customer reviews behind every metric.

## How to Run
1. Create `.env` from `.env.example` and add your Gemini or OpenAI API key:
   ```bash
   cp .env.example .env
   ```
   Set `GEMINI_API_KEY` (or `OPENAI_API_KEY`) and `LLM_MODEL` (set to `gemini-3.5-flash-lite` in `.env.example`, or `gpt-4o-mini` for OpenAI).
2. Start PostgreSQL, Django backend, and React frontend:
   ```bash
   docker compose up --build
   ```
   - Frontend: http://localhost:3000 (configurable via `WEB_PORT`)
   - Backend health check: http://localhost:8000/api/health (configurable via `API_PORT`)
   - Migrations run automatically on backend startup.
   - The app starts normally even when no LLM key is set and displays a clear banner in the UI.

## Technologies Used
- **Frontend:** React 18, Vite, JavaScript, plain CSS (custom SVG charts)
- **Backend:** Python 3.12, Django 5.1, Django REST Framework
- **Database:** PostgreSQL 16 (with SQLite fallback for local tests)
- **AI:** Google Gemini Developer API (`google-genai` SDK), with OpenAI / Groq / Anthropic REST fallback via `requests`
- **Deployment:** Docker Compose

## Product & Additional Feature
- **User & Decision:** Priya uses the dashboard to spot top customer pain points and strengths across cities, platforms, and ratings, then clicks any theme to read the underlying reviews and prioritize product or operations fixes.
- **Additional Feature — Monthly Review Trends (`GET /api/trends`):** Shows monthly review volume split by positive, negative, and neutral sentiment, along with month-over-month positive-share change. Chosen so Priya can tell at a glance whether customer experience is improving or declining over time after app releases or operational changes.
- **Intentionally Left Out:** Authentication/RBAC, Celery/Redis job queues, multi-workspace support, and the optional `/api/ask` endpoint—kept out to keep the codebase simple and reliable.

## Database Design
Two models in `backend/reviews/models.py`:
- **`Review`**: `review_id` (unique), `date`, `city`, `platform`, `rating`, `review_text`, `processing_status` (`pending` / `running` / `completed` / `failed`), `error_message`.
- **`ThemeClassification`**: `review` (FK to `Review`), `theme`, `sub_theme`, `sentiment` (`positive` / `negative` / `neutral`). One review can have multiple classifications.

## Main API Endpoints
- `GET /api/health` — Returns `200` when Django and PostgreSQL are ready, plus `llm_configured`.
- `POST /api/import` — Multipart CSV upload (`file`, max 1,000 rows), validates columns/rows, skips duplicate `review_id`s, saves reviews, and triggers background classification (`202`).
- `GET /api/export/labels.csv` — Returns `202` (or `503` if failed) while incomplete; returns `200` CSV (`review_id,theme,sub_theme,sentiment`) once all reviews are classified.
- `GET /api/processing-status` — Live classification progress and error state.
- `POST /api/retry-processing` — Resumes pending or failed reviews without reprocessing completed ones.
- `GET /api/themes` — Summary counts, dynamically discovered themes/sub-themes, and filter options (`city`, `platform`, `rating`, `month`).
- `GET /api/themes/<id>/reviews` — Theme drill-down reviews with sub-theme and sentiment filters.
- `GET /api/reviews` — Paginated reviews list with filters.
- `GET /api/trends` — Monthly review counts and sentiment breakdown.

## How AI Classification Works
- **Background Execution:** Classification runs in a background daemon thread (`threading.Thread` with a lock) triggered after `POST /api/import` so uploads return immediately and `GET /api/export/labels.csv` returns `202` until complete. Transient `429`/`5xx` errors retry with exponential backoff, while daily quota exhaustion pauses gracefully and keeps remaining reviews `pending` for `Retry Processing`. A management command (`python manage.py classify_reviews`) is also included.
- **Dynamic Theme Discovery & Prompting:** Reviews are sent in sequential batches of 10 with star ratings and previously discovered themes from earlier batches (never hardcoded from `labels.csv`) so the LLM keeps theme naming consistent while still discovering new topics. The prompt handles multiple themes per review, mixed sentiment, sarcasm, and `NONE / NONE / neutral` for meaningless reviews (`"."`, `"ok"`, `"👍"`, gibberish). All JSON responses are validated before saving.

## Evaluation (`check_labels.py`)
Evaluated on `data/reviews.csv` (300 reviews) against `data/labels.csv`:
```bash
curl -F "file=@data/reviews.csv" http://localhost:8000/api/import
curl -s http://localhost:8000/api/export/labels.csv > my_labels.csv
python3 check_labels.py my_labels.csv
```
- **Theme Precision:** `0.86`
- **Theme Recall:** `0.86`
- **Theme F1 Score:** `0.86`
- **Sentiment Accuracy:** `0.98` (calculated on `395` shared `(review, theme)` pairs)

Two classification mistakes identified in `my_labels.csv`:
1. **`VAL-00020`** — *"Tried the momos today. The box was crushed and the momos was squashed. Sigh. Uninstalling."*
   - **Expected:** `Packaging` → `Packaging Quality` → `negative`
   - **Predicted:** `Food Quality` → `Packaging & Condition` → `negative`
   - **Why:** Packaging damage was incorrectly grouped under `Food Quality` instead of a standalone `Packaging` theme.
2. **`VAL-00299`** — *"The dal makhani tasted stale and had a weird sour smell. But to be honest, payments are smooth, UPI works in one tap. Also, refund went to some wallet instead of my bank account. Mixed experience overall."*
   - **Expected:** `Food Quality` → `negative`; `App Experience` → `positive`; `Customer Support` → `Refunds` → `negative`
   - **Predicted:** `Food Quality` → `negative`; `Payment` → `UPI Payment` → `positive`; `Payment` → `Refunds` → `negative`
   - **Why:** The refund issue was incorrectly grouped under `Payment` instead of `Customer Support`.

## AI Coding Tools Used
- **Antigravity (AI coding assistant):** Used to scaffold and implement the Django models, REST endpoints, LLM batch classification service, React dashboard components, unit tests, and README.

## What Could Be Improved Next
- Persist background tasks in a lightweight DB-backed worker process for multi-worker WSGI deployments.
- Add interactive sub-theme filtering directly from the main overview table and implement the optional `/api/ask` endpoint.
- Add prompt guidance to separate `Packaging` from `Food Quality` and `Refunds` from checkout `Payment` themes.
