<p align="center">
  <img src="docs/assets/banner.svg" alt="AI Email Automation: replies that sound like you wrote them" width="100%">
</p>

<p align="center">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="Next.js 16" src="https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-1C3C3C?logo=langchain&logoColor=white">
  <img alt="PostgreSQL with pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white">
</p>

<p align="center">
  <a href="#how-it-learns-your-voice">How it learns</a> ·
  <a href="#features">Features</a> ·
  <a href="#how-an-email-is-handled">Pipeline</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#documentation">Docs</a>
</p>

AI Email Automation connects to your Gmail, reads the emails you've already sent, and learns how
you write: your tone, greetings, sign-offs, and how you talk to different people. When new mail
arrives, it drafts a reply in that style. You approve, edit or reject each draft, and it learns
from your edits.

> **Status:** v0, built for a single user running it locally. Automated tests use a fake Gmail;
> testing against a real mailbox is the next step.

<p align="center">
  <img src="docs/assets/approvals.png" alt="Approvals page with drafted replies waiting for review" width="49%">
  <img src="docs/assets/mailprint.png" alt="MailPrint page showing the learned greeting, sign-off and formality" width="49%">
</p>
<p align="center"><sub>The approvals queue and the learned writing profile, shown with sample data.</sub></p>

## How it learns your voice

The style-learning feature is called **MailPrint**. It is off until you switch it on, and it uses
prompting and retrieval, so no model is trained on your mail.

```mermaid
flowchart LR
    A[Your sent mail] --> B[Writing profile]
    A --> C[Past replies]
    D[New email] --> E[Draft in your voice]
    B --> E
    C --> E
    E --> F[You approve or edit]
    F -. learns from edits .-> B
```

1. **Reads your sent mail.** Up to 3,000 emails from the last 12 months, with quoted text and
   signatures stripped out.
2. **Builds a writing profile.** Tone, formality, greeting, sign-off, length, vocabulary and
   structure. You can view, edit and lock every field.
3. **Adapts to the reader.** Colleagues, clients, customers, vendors and friends can each get
   their own variation, as can each language you write in.
4. **Uses your own replies as examples.** For each new email, it finds how you answered similar
   ones before.
5. **Keeps improving.** When you make the same edit in at least three drafts, it updates the
   profile or suggests the change. You can roll any change back.

Little or no sent mail? A five-question quiz and pasted samples get it started.

## Features

| Feature | What it does |
|---|---|
| **Your writing style** | Drafts match how you write, and anything you set by hand always wins |
| **Knowledge base** | Upload PDF, DOCX, TXT or MD files so replies use your real information |
| **Plain-language setup** | Describe your business and rules in a sentence, then review the proposed changes |
| **Approvals** | Approve, edit, reject, or regenerate a draft with guidance |
| **Rules per category** | Ask first, save a Gmail draft, send automatically, or ignore |
| **Version history** | Compare and restore earlier AI settings and writing profiles |

## How an email is handled

```mermaid
flowchart LR
    A[New email] --> B[Filter and<br/>classify]
    B -- newsletters,<br/>no-reply --> X[Skip]
    B --> C[Write in<br/>your style]
    C --> D[Check]
    D --> E[Your approval]
    D --> F[Gmail draft]
    D -- if enabled --> G[Auto-send]
```

Every email is screened for prompt injection before it is classified. Replies draw on your writing
profile, past replies and knowledge base. Your rule for each category decides where the reply goes,
and an auto-send that fails any check goes to you for approval instead.

## Engineering highlights

- **The AI never decides to send.** A deterministic policy in plain code makes that call
  ([policy.py](backend/app/modules/automation/policy.py)), using the checks and your rules.
- **No automatic resends.** One worker claims each draft before sending, and a failed send is never
  retried automatically ([outbound.py](backend/app/modules/emails/outbound.py)).
- **Built to recover.** Each pipeline step saves its result and reuses it on retry, and a scheduled
  job picks up emails whose processing was lost.
- **Tested.** 179 backend tests run against real PostgreSQL and Redis with fake Gmail and AI
  providers, alongside strict type checking and a separate AI evaluation set.

## Safety and privacy

- **Nothing is sent automatically by default.** Auto-send is off until you enable it, and
  complaints, invoices and meeting requests are never auto-sent.
- **Auto-send has limits.** By default: 20 emails a day, one auto-reply per thread every
  24 hours, and a 5-minute window to cancel. You can pause everything at any time.
- **Data is encrypted at rest.** This covers email bodies and Gmail tokens. Inbox email bodies
  are deleted after 90 days by default.
- **Facts stay with the right person.** Names, amounts and dates are hidden in style examples
  taken from emails to other people.
- **External services:** email text is sent to Groq to write replies and to Jina for search
  embeddings.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4, TanStack Query |
| Backend | FastAPI, SQLAlchemy, Alembic, Celery |
| AI | LangGraph, Groq (`gpt-oss-120b`, `gpt-oss-20b`, Prompt Guard), Jina embeddings |
| Data | PostgreSQL with pgvector, Redis |
| Email | Gmail API with OAuth; optional Google Pub/Sub for push notifications |

## Quick start

You need Docker, Node 20+ with pnpm, and a free [Groq API key](https://console.groq.com/keys).
Python 3.12 with uv is only needed to run tests or evaluations outside Docker.

**1. Create the environment files**

```bash
git clone https://github.com/MYawar2712/ai-email-automation.git
cd ai-email-automation
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env.local
```

**2. Fill in `backend/.env`**

| Variable | Needed for |
|---|---|
| `JWT_SECRET_KEY` | Signing in (required) |
| `TOKEN_ENCRYPTION_KEY` | Encrypting Gmail tokens and email bodies |
| `GROQ_API_KEY` | Classifying mail and writing replies |
| `JINA_API_KEY` | Knowledge base and finding your similar past replies |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Connecting Gmail: see the [setup guide](docs/google-cloud-setup.md) |

The comments in `backend/.env.example` include the commands that generate the first two.

**3. Start the app**

```bash
docker compose up --build        # database, Redis, API and workers
```

In a second terminal:

```bash
cd frontend && pnpm install && pnpm dev
```

Open <http://localhost:3000>, create your account, connect Gmail under **Integrations**, then
switch on **MailPrint**. API docs are at <http://localhost:8000/docs>.

## AI quality evaluation

33 scenarios across 3 company profiles, run against the real model (needs `GROQ_API_KEY`):

```bash
cd backend && uv run python -m evals.run_evals         # local report
cd backend && uv run python -m evals.langsmith_eval    # same, recorded as a LangSmith experiment
```

The LangSmith run (needs `LANGSMITH_API_KEY`) syncs the scenarios into the dataset
`email-automation-scenarios`, traces every LLM call, and scores each run per check. Only the
synthetic scenarios are sent; live mail is never traced.

## Tests and checks

The backend tests need PostgreSQL and Redis (`docker compose up -d db redis`) and a filled-in
`backend/.env`.

```bash
cd backend  && uv sync && uv run ruff check . && uv run ruff format --check . && uv run mypy app tests && uv run pytest
cd frontend && pnpm install && pnpm build && pnpm typecheck && pnpm lint
```

## Documentation

- [Architecture](docs/architecture.md): system design, key decisions and security rules
- [Style learning](docs/style-learning-architecture.md): how MailPrint works in detail
- [Google Cloud setup](docs/google-cloud-setup.md): connecting Gmail step by step
- [Roadmap](docs/implementation-roadmap.md): what was built and what comes next
