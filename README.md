# AI Email Automation

AI-powered email automation: connect Gmail, describe your business and tone in plain language,
and get on-brand replies drafted (and, where you allow it, sent).

Status: see [PROJECT_STATUS.md](PROJECT_STATUS.md). Design: [docs/architecture.md](docs/architecture.md).

## Run locally

Prerequisites: Docker Desktop (WSL2), Node 20+ with pnpm, Python 3.12 with uv (only for running tests outside Docker).

```bash
cp backend/.env.example backend/.env          # then edit if needed
cp frontend/.env.example frontend/.env.local

docker compose up --build                     # db, redis, migrations, api, worker, beat, ingest
cd frontend && pnpm install && pnpm dev       # http://localhost:3000
```

API docs (development): http://localhost:8000/docs

Connect Gmail: follow [docs/google-cloud-setup.md](docs/google-cloud-setup.md).
Knowledge base: put a free Jina key in `backend/.env` as `JINA_API_KEY`.

## AI quality evaluation

33 scenarios across 3 company profiles, run against the real model (needs `GROQ_API_KEY`):

```bash
cd backend && uv run python -m evals.run_evals         # local report
cd backend && uv run python -m evals.langsmith_eval    # same, recorded as a LangSmith experiment
```

The LangSmith run (needs `LANGSMITH_API_KEY`) syncs the scenarios into the dataset
`email-automation-scenarios`, traces every LLM call, and scores each run per check. Only the
synthetic scenarios are sent; live mail is never traced.

## Checks

```bash
cd backend  && uv sync && uv run ruff check . && uv run ruff format --check . && uv run mypy app tests && uv run pytest
cd frontend && pnpm lint && pnpm typecheck && pnpm build
```
