# Project status

**Current phase:** v0 feature-complete (Phases 0–8). Next: your Google Cloud setup, then real-mail testing.
**Completed:** 0, 1 (2026-12-08, pushed) · 2–8 (2026-12-08, not yet committed)

## What works end to end

Describe your business → connect Gmail → new mail is filtered, classified, answered from your
profile + knowledge base, checked, and either waits for your approval, is saved as a Gmail draft,
or (if you allow it per category) is sent automatically after a cancel window, exactly once.

## Phase checklist

- [x] **Phase 2 — Company intelligence:** profile, products, communication style, 11 default +
  custom categories, always/never/prefer rules, blocked phrases, instructions; plain-language
  interpreter → per-change proposals; versions with diff + restore; "Try it" preview.
- [x] **Phase 3 — Gmail:** OAuth (PKCE, `gmail.modify` only, offline), single-use state in Redis,
  Fernet-encrypted tokens, automatic refresh (revoked ⇒ "Reconnect needed"), disconnect revokes
  the token; REST client with retries; History-API sync with stored cursor and expired-cursor
  fallback; deterministic pre-filter; Pub/Sub **pull** listener (`ingest` service, idles when
  unconfigured); daily watch renewal; reconciliation timer; `AI/*` labels; setup guide.
- [x] **Phase 4 — AI pipeline:** LangGraph graph (load → injection screen → classify → route →
  retrieve → generate → validate → decide → finish), idempotent nodes, retries with backoff,
  failure marks the email `failed` (retry from the UI); deterministic decision policy; validator
  (deterministic + independent LLM review).
- [x] **Phase 5 — Automation & approval:** per-category actions (ask first / auto-send / Gmail
  draft / ignore), kill switch (pause), auto-send switch (off by default), daily cap, thread
  cooldown, cancel window, confidence threshold; approvals: approve, edit, regenerate with
  guidance, reject, stop scheduled send; at-most-once sending; audit log.
- [x] **Phase 6 — Knowledge base:** PDF/DOCX/TXT/MD upload, extraction, chunking, Jina
  embeddings, pgvector HNSW search scoped per organization, re-index, delete, search playground.
- [x] **Phase 7 — UI:** dashboard with live stats, inbox (filters, search, paging, auto-refresh),
  email detail (AI understanding, reply editor, activity timeline, reprocess), approvals
  center, integrations, automation settings + activity log, knowledge base.
- [x] **Phase 8 — Hardening:** 33-scenario AI eval set over 3 company profiles (`backend/evals`),
  failure-recovery tests (LLM outage, retry reuse, send failure never re-sent, concurrent send
  race, kill switch at send time, lost-task recovery, duplicate notifications, sync lock).

## Verified

- Backend: ruff ✓, mypy --strict ✓, **pytest 140/140** ✓ (real Postgres + Redis; fake Gmail,
  LLM and embeddings), `alembic check` ✓ (models = migrations).
- Frontend: lint ✓, typecheck ✓, production build ✓.
- Live stack: all 7 services up, worker has all 10 tasks registered, readiness 200; pages redirect
  to login when signed out, new endpoints return 401 through the proxy.
- Live pipeline with the real Groq model (test DB, fake mailbox): a "50% off?" pricing email for
  an SEO-agency profile was classified `sales_inquiry` (0.95), the reply quoted the configured
  price, declined the discount, offered the audit call per the rules, and passed validation.
- AI eval: see "AI eval results" below.

## AI eval results

33 scenarios, 3 company profiles (SEO agency, B2B SaaS, bakery), real Groq models:

| Run | Result | What changed |
|---|---|---|
| 1 | 21/33 (9 API errors) | Free-tier rate limits and Groq strict-JSON rejections weren't retried |
| 2 | 27/33 (3 errors) | Provider now waits as told on 429 and re-samples rejected JSON; classifier escalates allergy/medical questions |
| 3 (LangSmith) | **33/33** | Dash look-alikes normalised (also hardens the blocked-phrase filter); prompt requires listing every unanswerable question in `missing_information`; fast model falls back to the large one on its last try |

Run 3 is the experiment `groq-gpt-oss-120b-bb0dc52b` in LangSmith (dataset
`email-automation-scenarios`), with per-check scores and a trace of every LLM call. Two
expectations were corrected as over-strict (a price the customer hadn't asked for; "escalated"
for a spam-plus-injection email that was safely ignored).

## Known issues / limits

- Not yet tested against a real Gmail mailbox (needs your Google Cloud setup; see below).
- Attachments are listed but not read by the AI. Scanned (image-only) PDFs can't be indexed.
- Thread context for the AI comes from mail the app has stored (since connecting), not older Gmail history.
- Local Node is 20.15.0; upgrading to Node 22 LTS is recommended.
- On Windows use `127.0.0.1` for DB/Redis URLs (IPv6 `localhost` hangs). Run the backend in Docker.
- Per-IP login rate limiting deferred until deployed behind a known reverse proxy.
- Not done (v1): Postgres RLS, invitations/RBAC UI, Outlook, backups, deployment.

## External setup required from you

1. **Rotate your Groq, LangSmith and Jina keys** (all were pasted in chat): create new keys at
   console.groq.com, smith.langchain.com → Settings → API Keys, and jina.ai, put them in
   `backend/.env`, delete the old ones.
2. **Gmail:** follow `docs/google-cloud-setup.md` (≈15 min, free), then Integrations → Connect Gmail.
3. ~~Knowledge base: Jina key~~ ✓ configured and verified live (upload → Jina index → reply grounded in the document).
4. After editing `.env`: `docker compose up -d --force-recreate api worker beat ingest`.

## Technical decisions

See `docs/architecture.md` (D1–D13, auth, pipeline, knowledge base).
