# Implementation roadmap

v0 is built as a **thin end-to-end path first** (personal Gmail → AI draft in Gmail), then widened.
The original 8-phase spec is kept, but reordered and trimmed for v0.

| Phase | Name | v0 deliverable |
|-------|------|----------------|
| 0 | Repository & architecture | Compose stack (Postgres+pgvector, Redis, API, worker, beat), Next.js shell with live health page, lint/type/test tooling, docs |
| 1 | Auth & tenancy (single user) | Email/password login, httpOnly cookie JWT + rotating refresh, one organization, `organization_id` scoping in repositories |
| 2 | Company intelligence | Profile tables, communication prefs, rules, categories; NL instruction interpreter → proposed diff → apply; version history + rollback |
| 3 | Gmail integration | Google Cloud setup doc; OAuth connect/disconnect; encrypted tokens; fetch message/thread; create draft; send reply with threading headers; `users.watch` + daily renewal; Pub/Sub pull subscriber; History sync; startup reconciliation; `AI/*` labels |
| 4 | AI email intelligence | Normalization, deterministic pre-filter, classification (Pydantic schema), context retrieval, decision engine (deterministic policy), response generation, validation; LangGraph graph run in one Celery task with idempotent, DB-persisted nodes; **result = draft in Gmail** |
| 5 | Automation & approval | Per-category rules, approval queue (approve/edit/reject/regenerate), auto-send with rails (pause, daily cap, 1/thread/24h, 5-min cancel), idempotent send, audit log |
| 6 | Knowledge base | Upload PDF/DOCX/TXT/MD, extract, chunk, embed (Jina jina-embeddings-v3), pgvector search, delete/re-index |
| 7 | UI completion | Inbox, thread view, AI settings, approval center, integration & automation settings, dashboard with real stats |
| 8 | Hardening | AI eval set (≥30 scenarios), failure-recovery tests; *later:* backups, deployment to a small VM |

## Deferred to v1 (multi-user SaaS)

Postgres RLS, RBAC UI, invitations, organization switcher, forgot-password, analytics,
Google app verification + CASA assessment, push Pub/Sub webhook, Outlook provider.

## Definition of done for v0

You can: log in → describe your business and tone in plain language → review/apply the parsed
settings → connect Gmail → receive an email → see a correctly-labelled, on-tone draft reply in
Gmail → optionally enable auto-send for a category and see it send exactly once, within the rails.
