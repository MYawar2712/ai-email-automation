# Architecture

## Goal and scope

A multi-tenant AI email automation platform. **v0 is single-user** (the owner's personal Gmail):
the schema is multi-tenant-ready (`organization_id` on every owned row, repository-level
scoping), but multi-user features are deferred to v1. See `implementation-roadmap.md`.

## System overview

```
 Browser ──► Next.js (localhost:3000) ──/api/* rewrite──► FastAPI (localhost:8000)
                                                            │
                                         ┌──────────────────┼──────────────────┐
                                         ▼                  ▼                  ▼
                                  PostgreSQL+pgvector     Redis      ◄──  Celery worker / beat
                                                                             │
 Gmail ──watch──► Google Pub/Sub ◄──pull── ingestion worker ─────────────────┘
                                                             │
                                     Alibaba DashScope (Qwen LLM + text-embedding-v4)
```

- **Modular monolith.** One backend codebase; the API, the worker and beat are the same image
  started with different commands.
- **Frontend** never talks to FastAPI directly from the browser: Next.js rewrites `/api/*` to the
  backend, so auth cookies stay same-site.

## Key decisions (v0)

| # | Decision | Why |
|---|----------|-----|
| D1 | Runs locally via Docker Compose; Next.js runs natively in dev | Personal v0, zero hosting cost, fast hot-reload |
| D2 | Gmail OAuth app: External, published *In production* without verification | Avoids Testing-mode 7-day refresh-token expiry; verification only needed for public launch |
| D3 | Pub/Sub **pull** subscription (not push webhook) | No public HTTPS endpoint or OIDC verification needed; works on localhost. Ingestion sits behind an interface so push can be added later |
| D4 | One Celery task per email runs the whole LangGraph graph with a Postgres checkpointer; separate tasks only for side effects (fetch, draft, send) and scheduled jobs | Avoids two competing orchestrators; retries resume mid-graph; sends are idempotent |
| D5 | LLM: Qwen via DashScope OpenAI-compatible API (International endpoint); embeddings: `text-embedding-v4` @ 1024 dims; behind a provider abstraction | One key/bill; swap providers via config. Embedding model + dimension stored per chunk |
| D6 | Email bodies stored, app-level encrypted, 90-day retention (configurable) | Inbox search/thread view need bodies; limits sensitive data at rest |
| D7 | Tenant isolation: `organization_id` everywhere + repository scoping in v0; Postgres RLS in v1 | Single-user v0; schema avoids a rewrite later |
| D8 | Auth: httpOnly Secure SameSite cookies, Argon2id, rotating refresh tokens stored in DB | No tokens readable by JS |
| D9 | Config = structured tables + immutable version snapshots with diff; NL interpreter proposes a diff the user must apply | History, rollback, no silent changes |
| D10 | Deterministic pre-filter before any LLM call (Primary inbox only; skip newsletters, no-reply, bounces, OOO, self) | Cost, and never reply to robots |
| D11 | Validation = deterministic checks + one LLM review; any failure ⇒ draft only, never send | LLM can never override policy |
| D12 | Auto-send rails: global pause, daily cap (~20), ≤1 auto-reply/thread/24h, 5-min cancel window | Prevent loops and runaway sending |
| D13 | Draft-only by default; only new mail after connect is processed; app applies `AI/*` Gmail labels | Safety; visibility inside Gmail |

## Backend layout

```
backend/app/
  core/          settings, logging, observability (Sentry with all data collection off)
  api/           dependencies, health checks, routes/
  database/      Base + mixins, session factory, models/ (registered for Alembic)
  modules/       domain modules (auth, organizations, company_profiles, …) — from Phase 1
  integrations/  email provider interface + gmail/ — Phase 3
  ai/            providers, prompts, schemas, classifiers, retrieval, generation, validation — Phase 4
  workflows/     LangGraph graph, nodes, state — Phase 4
  workers/       celery_app + tasks/
migrations/      Alembic (every schema change)
```

## Auth and tenancy (Phase 1)

- **Cookies only.** `access_token` (JWT, 15 min, path `/`), `refresh_token` (opaque, 30 days,
  path `/api/v1/auth`), both httpOnly + SameSite=Lax (+ Secure in production). `has_session` is a
  non-secret hint used only by `frontend/src/proxy.ts` for redirects.
- **Refresh rotation.** Each refresh revokes the presented token and issues a new one in the same
  family. Presenting an already-rotated token outside a 10 s grace window revokes the whole family.
- **Per-request context.** `get_current_context` decodes the access token, then re-loads user +
  membership + organization, so deactivation or removal takes effect immediately.
- **Tenant scoping.** Organization-owned data is read/written only through `OrgScopedRepository`
  subclasses constructed with the context's `organization_id`. Routes act on "the current
  organization"; there are no endpoints that take another organization's id.
- **CSRF.** SameSite=Lax plus an Origin/Referer allow-list (`CORS_ORIGINS`) on non-GET requests.
- **Signup** is open only while no users exist (or `ALLOW_REGISTRATION=true`).

## Reliability rules

- Celery: `acks_late`, `reject_on_worker_lost`, prefetch 1, soft/hard time limits, JSON only.
- Every externally-triggered unit of work has an idempotency key (`processed_events`, unique
  provider message id per mailbox, unique send key per draft).
- Webhook/notification payloads are hints only: always re-fetch state from Gmail's History API.

## Security rules

- Secrets only via environment (`backend/.env`, git-ignored). OAuth tokens encrypted at rest,
  never returned by the API or logged.
- Health and error responses expose exception *types* only, never messages.
- Email content, attachments, quoted text and retrieved documents are untrusted LLM input.

## Platform notes

- Developing on Windows: the backend is meant to run in Docker (Linux). Running it natively on
  Windows works for the API, but async psycopg cannot use the Windows default event loop, so the
  database check reports "unreachable" there. Use Docker for real runs.
