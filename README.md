# AI Email Automation

AI-powered email automation: connect Gmail, describe your business and tone in plain language,
and get on-brand replies drafted (and, where you allow it, sent).

Status: see [PROJECT_STATUS.md](PROJECT_STATUS.md). Design: [docs/architecture.md](docs/architecture.md).

## Run locally

Prerequisites: Docker Desktop (WSL2), Node 20+ with pnpm, Python 3.12 with uv (only for running tests outside Docker).

```bash
cp backend/.env.example backend/.env          # then edit if needed
cp frontend/.env.example frontend/.env.local

docker compose up --build                     # db, redis, migrations, api, worker, beat
cd frontend && pnpm install && pnpm dev       # http://localhost:3000
```

API docs (development): http://localhost:8000/docs

## Checks

```bash
cd backend  && uv sync && uv run ruff check . && uv run ruff format --check . && uv run mypy app tests && uv run pytest
cd frontend && pnpm lint && pnpm typecheck && pnpm build
```
