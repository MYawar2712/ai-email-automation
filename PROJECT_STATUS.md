# Project status

**Current phase:** 2 — Company intelligence (not started)
**Completed phases:** 0 (2026-12-08), 1 (2026-12-08)

## Phase 1 checklist — Auth & tenancy (single user)

- [x] Tables + migration `0002`: `users`, `organizations`, `organization_members` (role enum), `refresh_tokens` (up/down/up verified)
- [x] Argon2id password hashing, timing-equalised login for unknown emails, transparent rehash
- [x] JWT access token (15 min) + opaque refresh token (30 days, only SHA-256 stored)
- [x] Refresh rotation with reuse detection (replay revokes the whole session family; 10 s grace for concurrent tabs)
- [x] httpOnly SameSite=Lax cookies; refresh cookie scoped to `/api/v1/auth`; non-secret `has_session` hint cookie
- [x] CSRF: Origin/Referer check on state-changing requests
- [x] Signup open only until the first account exists (`ALLOW_REGISTRATION` re-opens it); advisory lock prevents a double "first user"
- [x] Organization created at signup; first user is Owner
- [x] Per-request context: membership + active user re-checked on every request
- [x] `OrgScopedRepository` base: every query bound to one organization; cross-tenant add refused
- [x] Role guard (`require_roles`): only owner/admin can rename the organization
- [x] Login rate limit per email (Redis, 10 / 15 min)
- [x] Consistent error format `{"error": {"code", "message"}}`
- [x] Endpoints: `GET /auth/registration-status`, `POST /auth/register|login|refresh|logout`, `GET /auth/me`, `GET|PATCH /organizations/current`, `GET /organizations/current/members`
- [x] Frontend: login + register pages (RHF + Zod), route guard (`src/proxy.ts`), dashboard shell with sidebar, sign-out, auto-refresh on 401, settings page (rename org), placeholder pages for later phases

## Verified

- Backend: ruff ✓, mypy --strict ✓, **pytest 38/38** ✓ — includes real-Postgres/Redis integration tests (separate `email_automation_test` DB, migrations run in the test session): register/login/refresh/reuse/race/logout, rate limiting, CSRF, tenant isolation, role checks, immediate revocation on membership removal
- Frontend: lint ✓, typecheck ✓, production build ✓
- Live stack (Docker + `pnpm dev`): route guard redirects, registration status, 401/invalid-credentials/CSRF responses, Set-Cookie passes through the Next.js proxy, readiness 200
- Not done on the live DB on purpose: registering an account (the first account becomes owner and closes signup — that's for you)

## Phase 0 checklist — Repository & architecture ✓

Compose stack (Postgres+pgvector, Redis, migrate, api, worker, beat), FastAPI + Celery skeleton,
Next.js shell, tooling, docs. Verified in Docker: readiness 200, worker ping round-trip.

## Known issues

- Local Node is 20.15.0; shadcn CLI wants ≥ 20.18.1. Works, but upgrading to Node 22 LTS is recommended.
- eslint 10 peer-dependency warnings from `eslint-config-next` plugins (scaffold default, lint runs fine).
- On Windows, use `127.0.0.1` (not `localhost`) for DB/Redis URLs: `localhost` tries IPv6 first and hangs.
- Native Windows backend can't use async psycopg on the default event loop; run the API in Docker (tests handle this themselves).
- Per-IP login rate limiting deferred until deployed behind a known reverse proxy.

## External setup required from you

1. ~~Install Docker Desktop with WSL2~~ ✓ done
2. **Now:** open http://localhost:3000 and create your account (first account = owner; signup then closes).
3. **Phase 3:** Google Cloud project, Gmail + Pub/Sub APIs, OAuth client, publish app (guide: `docs/google-cloud-setup.md`, to be written).
4. **Phase 4:** put your Alibaba Cloud (International) Model Studio key in `backend/.env` as `DASHSCOPE_API_KEY`. Never paste it in chat.

## Technical decisions

See `docs/architecture.md` (D1–D13, plus the Auth section).
