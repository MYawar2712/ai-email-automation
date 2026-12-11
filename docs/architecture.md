# Architecture

## Goal and scope

A multi-tenant AI email automation platform. **v0 is single-user** (the owner's personal Gmail):
the schema is multi-tenant-ready (`organization_id` on every owned row, repository-level
scoping), but multi-user features are deferred to v1. See `implementation-roadmap.md`.

MailPrint (personal writing-style learning from the owner's sent mail) is built on top of this;
see `style-learning-architecture.md`. It runs on its own `learning` queue and `learner` worker.

## System overview

```
 Browser ──► Next.js (localhost:3000) ──/api/* rewrite──► FastAPI (localhost:8000)
                                                            │
                                         ┌──────────────────┼──────────────────┐
                                         ▼                  ▼                  ▼
                                  PostgreSQL+pgvector     Redis      ◄──  Celery worker / beat
                                                                             │
 Gmail ──watch──► Google Pub/Sub ◄──pull── ingest service ──► Celery tasks ───┘
                                                                     │
                                          Groq (gpt-oss LLMs + Prompt Guard)  ·  Jina (embeddings)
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
| D4 | One Celery task per email runs the whole LangGraph graph. Every node persists its result (classification, draft) and re-uses it on retry, instead of a LangGraph checkpointer. Sending is a separate, never-retried task | A checkpointer would write the decrypted email text into checkpoint tables; DB-backed idempotent nodes give the same "resume after failure" without that |
| D5 | LLM: Groq (OpenAI-compatible, free tier): `openai/gpt-oss-120b` for replies, `openai/gpt-oss-20b` for classification/review, `llama-prompt-guard-2-86m` for injection scoring. Embeddings: Jina `jina-embeddings-v3` @ 1024 dims. Both behind provider interfaces | Free, fast, strict JSON-schema output. Jina has no chat models, so the LLM stays on Groq. Embedding model stored per chunk |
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
  modules/       auth, organizations, users, ai_config, email_accounts, emails (ingestion,
                 prefilter, outbound, approvals), automation (policy, settings, audit),
                 knowledge_base (extraction, embeddings, search), validation
  integrations/  email provider interface + gmail/ (OAuth+PKCE, REST client, MIME)
  ai/            LLM providers, prompts, schemas, classifier, interpreter, reply generation
  workflows/     email_pipeline.py (LangGraph graph)
  workers/       celery_app, jobs.py (async job logic), tasks/, runtime.py, pubsub_listener.py
evals/           AI quality scenarios (3 company profiles × 11) + runner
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

## Email pipeline (Phases 3–5)

```
Pub/Sub hint / 2-min timer ─► gmail.sync_account (Redis lock per mailbox)
   History API from stored cursor ─► store (unique per message, body Fernet-encrypted)
   ─► deterministic pre-filter (skip newsletters, no-reply, bounces, tabs, own mail)
   ─► pipeline.process_email (Redis lock per email), LangGraph:
        load ─► screen (Prompt Guard) ─► classify ─► route ─┬─► finish (ignored)
                                                            └─► retrieve (pgvector) ─► generate
                                                                ─► validate ─► decide ─► finish
   finish: Gmail draft + DB draft + status + AI/* label + audit
        require_approval ─► Approvals page (approve / edit / regenerate / reject)
        auto_send ─► scheduled (cancel window) ─► pipeline.send_scheduled_draft
```

- **Decision policy** (`modules/automation/policy.py`) is pure code. The per-category rule
  decides the path; auto-send needs *all* of: global switch on, category not in
  {complaint, invoices_payments, meeting_request}, not escalated, validation passed, both
  confidences ≥ threshold, no missing information, injection score known and ≤ max, no auto-reply
  in the thread within the cooldown, daily cap not reached. Anything else ⇒ approval.
- **Validation** (`modules/validation/validator.py`): deterministic checks (recipient, blocked
  phrases, card/IBAN/secret patterns, placeholders, links or addresses not present in the
  settings/knowledge/email) plus an independent LLM review (rule violations, unsupported claims).
- **At-most-once sending** (`modules/emails/outbound.py`): a draft moves to `sending` with a
  conditional UPDATE (one winner), then Gmail `drafts.send`. A failure marks it `failed` and is
  never retried automatically. The kill switch is re-checked right before an auto-send.
- **Pause** keeps new mail in `received`; resuming queues it.
- **Recovery**: `gmail.reconcile_all` (timer) syncs every mailbox and re-queues emails stuck in
  `received` (>2 min) or `processing` (>30 min). `pipeline.send_due_drafts` (every minute) sends
  scheduled drafts whose delayed task was lost. An expired History cursor falls back to listing
  the last 2 days (still only mail received after connecting).

## Knowledge base (Phase 6)

Upload (PDF/DOCX/TXT/MD ≤10 MB, duplicate by SHA-256 refused) ⇒ text extracted and stored ⇒
`knowledge.index_document` chunks (~1200 chars, 200 overlap, paragraph-aware) and embeds with
Jina ⇒ `knowledge_chunks` (pgvector, HNSW cosine index). Retrieval: top 5 chunks within cosine
distance 0.75, always filtered by `organization_id` and embedding model. Excerpts enter prompts
inside `<<<KNOWLEDGE … KNOWLEDGE>>>` markers as untrusted data.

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
