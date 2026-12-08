# Project status

**Current phase:** 1 — Auth & tenancy (planning)
**Completed phases:** 0 (2026-12-08)

## Phase 0 checklist

- [x] Git repository (`main`), monorepo with `backend/` and `frontend/`
- [x] Backend: uv project (Python 3.12), FastAPI app factory, pydantic-settings config
- [x] Structured logging (structlog; JSON in production)
- [x] Sentry hook (off unless `SENTRY_DSN` set; all data collection disabled)
- [x] Async SQLAlchemy session, declarative base with naming conventions, UUID + timestamp mixins
- [x] Alembic wired to settings; migration `0001` enables pgvector
- [x] Health endpoints: `/api/v1/health/live`, `/api/v1/health/ready` (DB + pgvector + Redis, 503 when degraded)
- [x] Celery app with reliability settings (acks_late, reject_on_worker_lost, time limits) + `system.ping`
- [x] Dockerfile (non-root) + docker-compose: db (pgvector/pg16), redis, migrate, api, worker, beat
- [x] Frontend: Next.js 16 (App Router, TS, Tailwind 4), shadcn/ui, TanStack Query, Zod, RHF
- [x] `/api/*` proxy from Next.js to FastAPI; home page shows live system status
- [x] `.env.example` for backend and frontend; `.gitignore` excludes secrets
- [x] Tooling: ruff, mypy (strict), pytest; eslint, tsc, `next build`
- [x] Docs: `docs/architecture.md`, `docs/implementation-roadmap.md`
- [x] `docker compose up --build`: db, redis, api, worker, beat running; readiness HTTP 200 (DB + pgvector + Redis)
- [x] `system.ping` round-trip through the Celery worker returns `pong`; Alembic at `0001 (head)`

## Verified

- Backend: `ruff check` ✓, `ruff format --check` ✓, `mypy --strict` ✓, `pytest` 10/10 ✓
- Frontend: `pnpm lint` ✓, `pnpm typecheck` ✓, `pnpm build` ✓
- Smoke test (no Docker): browser → Next.js proxy → FastAPI works; readiness correctly reports DB/Redis down with HTTP 503

## Known issues

- Local Node is 20.15.0; shadcn CLI wants ≥ 20.18.1. Works, but upgrading to Node 22 LTS is recommended.
- eslint 10 peer-dependency warnings from `eslint-config-next` plugins (scaffold default, lint runs fine).
- Native Windows backend can't use async psycopg (event loop); run the backend in Docker.

## External setup required from you

1. ~~Install Docker Desktop with WSL2~~ ✓ done
2. **Phase 3:** Google Cloud project, Gmail + Pub/Sub APIs, OAuth client, publish app (guide to be written in `docs/google-cloud-setup.md`).
3. **Phase 4:** put your Alibaba Cloud (International) Model Studio key in `backend/.env` as `DASHSCOPE_API_KEY`. Never paste it in chat.

## Technical decisions

See `docs/architecture.md` (D1–D13).
