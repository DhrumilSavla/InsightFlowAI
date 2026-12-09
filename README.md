# InsightFlow AI

**Turn your data into decisions.** Upload a CSV or Excel file and InsightFlow profiles it, helps you clean it, picks the KPIs and charts that fit the data, flags statistical anomalies, writes plain-language findings, answers questions about the data, and exports PDF, Excel and CSV reports.

![Dashboard generated from an uploaded sales file](docs/screenshots/dashboard.png)

## Features

- **Upload anything tabular.** CSV, XLS and XLSX files, with automatic encoding, delimiter and worksheet detection. The original file is never modified.
- **Profiling and data quality.** Every column gets a detected type, missing-value and distinct counts, a distribution summary and an overall quality score.
- **Guided cleaning.** Suggested fixes (duplicates, outliers, missing values) plus custom steps, written to a separate copy with full history and one-click reset.
- **Automatic dashboards.** KPIs and charts chosen from the columns that exist, with filters, chart-type switching and saved dashboards.
- **Insights you can check.** Findings, trends, anomalies and recommendations computed from the data. An optional LLM may reword them, but every number it writes is verified against the computed results.
- **Chat with your data.** Plain-English questions become validated, allow-listed query plans that run on a sandboxed DuckDB, never generated code. The chat handles:
  - breakdowns, top-N and trends with period-over-period change;
  - two-level grouping ("most profitable region and city");
  - date ranges, comparisons, and "how is this calculated?" formulas.
- **Reports.** PDF, Excel and CSV exports generated as background jobs.

## Screenshots

| | |
|---|---|
| ![Landing page](docs/screenshots/landing.png) **Landing page** | ![Datasets](docs/screenshots/datasets.png) **Datasets:** drag-and-drop upload |
| ![Overview](docs/screenshots/overview.png) **Overview:** column types and data quality | ![Cleaning](docs/screenshots/clean.png) **Clean:** suggested and custom operations |
| ![Dashboard](docs/screenshots/dashboard.png) **Dashboard:** KPIs and recommended charts | ![Insights](docs/screenshots/insights.png) **Insights:** findings, anomalies, recommendations |
| ![Chat](docs/screenshots/chat.png) **Chat:** a two-level answer (region, then product) | ![Reports](docs/screenshots/reports.png) **Reports:** PDF, Excel and CSV exports |

The screenshots use the synthetic `backend/sample_data/sales.csv`.

| Layer | Stack |
|---|---|
| API | FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (SQLite for local dev), JWT auth |
| Analytics | pandas, NumPy, DuckDB (sandboxed, for chat queries), Parquet working copies |
| Jobs | Celery + Redis, or in-process background tasks when Celery is off |
| Reports | ReportLab (PDF), openpyxl (Excel), CSV |
| AI (optional) | OpenAI or Gemini for wording only; a rule-based engine is always available |
| Web | Next.js 16 (App Router), TypeScript, Tailwind CSS 4, Recharts |

## Quick start with Docker

```bash
cp .env.example .env
# set SECRET_KEY and POSTGRES_PASSWORD in .env
docker compose up --build
```

- App: http://localhost:3000
- API docs: http://localhost:8000/docs

Compose starts PostgreSQL 16, Redis 7, the API (it runs `alembic upgrade head` on start), a Celery worker and the web app. Uploads and reports are kept in named volumes shared by the API and the worker.

If the app is served from another host, set `PUBLIC_API_URL` (built into the frontend) and `CORS_ORIGINS` in `.env`, then rebuild.

## Local development

Requires Python 3.12+ and Node 22+.

**API**

```bash
cd backend
python -m venv .venv
.venv/Scripts/activate          # Windows; use `source .venv/bin/activate` on macOS/Linux
pip install -r requirements-dev.txt
cp .env.example .env            # optional; defaults use SQLite and no Redis
alembic upgrade head
uvicorn app.main:app --reload
```

**Web**

```bash
cd frontend
npm install
cp .env.example .env.local      # optional; defaults to http://localhost:8000/api/v1
npm run dev
```

**Celery (optional).** Set `CELERY_ENABLED=true` and `REDIS_URL`, then run `celery -A app.workers.celery_app worker --loglevel=info` from `backend/`. With Celery off, ingestion and report jobs run in the API process, and their status is still tracked through `/tasks/{id}/status`.

## Tests and checks

```bash
cd backend && pytest            # 66 tests: auth, ingestion, profiling, cleaning, analytics, AI guardrails, chat planning, dashboards, reports
cd frontend && npm run lint && npm run build
```

## Sample data

`backend/sample_data/` contains four datasets that exercise different paths. Regenerate them with `python sample_data/generate_samples.py`.

| File | What it tests |
|---|---|
| `sales.csv` | Revenue, cost and units over time; duplicate rows; one extreme order |
| `employees.xlsx` | Two sheets (the sheet picker); hire dates; salary; booleans |
| `marketing.csv` | Semicolon delimiter and cp1252 encoding; spend, clicks, conversions (CTR, ROAS) |
| `inventory.csv` | Costs stored as text (`$1,234.00`), inconsistent categories, stock and reorder levels |

## Configuration

All settings are environment variables; see [`backend/.env.example`](backend/.env.example) for the full list. The ones that matter most:

| Variable | Default | Notes |
|---|---|---|
| `SECRET_KEY` | dev value | Must be set (32+ characters) when `ENVIRONMENT=production`; the API will not start otherwise |
| `DATABASE_URL` | SQLite file | `postgresql+psycopg://user:pass@host:5432/db` for PostgreSQL |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated |
| `MAX_UPLOAD_MB`, `MAX_ROWS`, `MAX_COLUMNS` | 50, 1,000,000, 300 | Upload limits |
| `CELERY_ENABLED`, `REDIS_URL` | false | Background workers |
| `LLM_PROVIDER` | `none` | `openai` or `gemini`, plus the matching API key |
| `GEMINI_MODEL`, `GEMINI_FALLBACK_MODELS` | `gemini-flash-latest`, `gemini-flash-lite-latest` | Tried in order when a model is busy |
| `LLM_MAX_REQUESTS_PER_MINUTE`, `LLM_MAX_REQUESTS_PER_DAY` | 8, 200 | Caps that keep usage inside free-tier quotas; the rule-based engine answers beyond them |

## How it works

1. **Upload.** The API checks the extension, size and file signature, detects the CSV encoding and delimiter, and asks which sheet to use when a workbook has more than one. The original file is never modified; a typed Parquet copy is made for analysis.
2. **Profile.** Each column gets a detected type (numeric, categorical, datetime, boolean, identifier, text) plus missing values, distinct counts, distribution statistics and outliers. Column names are read for meaning: "revenue" is a currency measure, "hire_date" describes an attribute rather than an event, and "stock" must not be summed over time.
3. **Clean.** Suggested and custom operations (deduplicate, fill or drop missing values, convert types, parse dates, trim, standardize categories, cap, flag or remove outliers, rename or drop columns) are written to a separate cleaned copy. The full history is kept, and the cleaned copy can be reset to the original at any time.
4. **Analyse.** KPIs are chosen from the columns that exist: totals, averages, distinct entities, average order value, conversion rate, CTR, ROAS, margin and period-over-period change. Each KPI is reported as *calculated*, *suggested* (its inputs are uncertain) or *unavailable* (with the reason). Charts are recommended the same way. Anomalies come from IQR and Z-score tests, missing-value spikes and time-series breaks, and are always labelled as *potential* statistical anomalies.
5. **Explain.** The rule-based insight engine writes findings, risks, opportunities and recommendations from the computed results. If an LLM is configured **and** the user has opted in under Settings, the model may reword them, but it only receives aggregates, never raw rows. Every number in its output is checked against the computed evidence, and any unverified statement is dropped.
6. **Ask.** Chat questions are turned into a plan using allow-listed operations (aggregate, top-N, trend, compare, distribution, correlation and similar). The plan is validated against the real columns and run on a read-only, memory-limited DuckDB with a timeout. No generated code or SQL is ever executed. Follow-up questions keep the earlier context. When the language model is unavailable or rejects a question it could have answered, a rule-based planner takes over. Formulas shown in answers are written by the platform from the plan, not by the model.
7. **Share.** Dashboards save the chosen KPIs, charts, chart types and filters as JSON and are recalculated from the current data each time they open. Reports are generated as background jobs and downloaded with authentication. Spreadsheet exports neutralise formula injection.

## API overview

All routes are under `/api/v1` and require a bearer token, except register, login and health. Resources belonging to another user return 404.

| Area | Routes |
|---|---|
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` |
| Account | `GET/PATCH /users/me`, `GET /app/info` |
| Datasets | `POST /datasets/upload`, `GET /datasets`, `GET/PATCH/DELETE /datasets/{id}`, `GET /datasets/{id}/preview`, `GET /datasets/{id}/sheets`, `POST /datasets/{id}/select-sheet`, `GET /datasets/{id}/profile` |
| Cleaning | `POST /datasets/{id}/clean`, `GET /datasets/{id}/clean/suggestions`, `POST /datasets/{id}/clean/reset`, `GET /datasets/{id}/clean/history` |
| Analytics | `POST /analytics/{id}/generate`, `GET /analytics/{id}/{summary,kpis,charts,anomalies,full,filters}` (optional `filters` JSON query parameter) |
| Insights | `POST /insights/{id}/generate`, `GET /insights/{id}` |
| Chat | `POST /chat/{id}`, `GET /chat/{id}/history` |
| Dashboards | `POST/GET /dashboards`, `GET/PUT/DELETE /dashboards/{id}` |
| Reports | `POST /reports/{dataset_id}/generate`, `GET /reports/{dataset_id}`, `GET /reports/{report_id}/download`, `DELETE /reports/file/{report_id}` |
| Jobs | `GET /tasks/{task_id}/status` |

Errors share one shape: `{"error": {"code", "message", "details"}}`.

## Project layout

```
backend/
  app/api/v1/      routers
  app/core/        config, security, rate limiting, errors, dependencies
  app/database/    engine, base, Alembic migrations
  app/models/      SQLAlchemy models
  app/schemas/     request and response models
  app/services/    loader, profiler, cleaner, KPI, chart, statistics, anomaly, query, dashboard, report engines
  app/ai/          LLM providers, insight agent (grounding check), data chat agent
  app/workers/     Celery app and tasks
  sample_data/     demo datasets and their generator
  tests/
frontend/
  src/app/         landing, auth, /app (datasets, dataset workspace, dashboards, settings)
  src/components/  UI kit, charts, analytics widgets, workspace tabs
  src/lib/         API client, auth context, types, formatting
```

## Known limits

- Rate limits and the parsed-data cache are kept in memory per API process. Run one process, or move both to Redis, if limits must be exact across replicas.
- Analysis is in-memory, so the practical file size is bounded by `MAX_ROWS`, `MAX_UPLOAD_MB` and the container's RAM.
- Refreshing access tokens is not implemented: when a session expires (12 hours by default), the user signs in again. Logout revokes all of the user's tokens.
