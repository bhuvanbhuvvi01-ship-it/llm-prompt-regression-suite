# PromptSuite — LLM prompt regression & evaluation suite

[![CI](https://github.com/bhuvanbhuvvi01-ship-it/llm-prompt-regression-suite/actions/workflows/ci.yml/badge.svg)](https://github.com/bhuvanbhuvvi01-ship-it/llm-prompt-regression-suite/actions/workflows/ci.yml)
[![Prompt gate](https://github.com/bhuvanbhuvvi01-ship-it/llm-prompt-regression-suite/actions/workflows/prompt-gate.yml/badge.svg)](https://github.com/bhuvanbhuvvi01-ship-it/llm-prompt-regression-suite/actions/workflows/prompt-gate.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-strict-3178C6?logo=typescript&logoColor=white)
![mypy](https://img.shields.io/badge/mypy-strict-2A6DB2)
![License](https://img.shields.io/badge/license-MIT-green)

**Unit tests for prompts.** Version your prompt templates, describe what good output looks like as
deterministic assertions, run every case against several models at once, and block a pull request
when a prompt edit or a "model upgrade" makes things worse: newly failing cases, lower scores, or
higher latency and cost than the pinned baseline.

It works with **no API keys and no internet**: built-in deterministic local models (a template echo
model, a keyword classifier, a JSON extractor and an LLM-as-judge stand-in) genuinely compute their
outputs, sleep their latency, hit simulated rate limits and report token usage. The seeded demo
contains real regressions between "model versions" and prompt versions. Point the same suites at
OpenAI, Ollama, vLLM, LM Studio or Anthropic by setting environment variables.

![Run with a regression against the baseline](docs/screenshots/run-regression-dark.png)

## Why

Prompt changes are code changes, but they rarely get tests. A wording tweak that drops one label from
a list, or a cheaper model that wraps JSON in markdown fences, ships silently and breaks production.
PromptSuite makes those failures visible and enforceable in CI:

```text
$ promptsuite run --suite ticket-triage --model local/classifier-v2 --gate
| Model                 | Pass rate               | Avg score       | p95 latency       | Cost                | Newly failing |
| local/classifier-v2   | 10/13 (76.9%) (-15.4 pp)| 0.954 (-0.031)  | 353 ms (+124.7%)  | /bin/bash.002411 (+121.2%) | 2             |
✖ gate failed: 4 check(s) failed          # exit code 1
```

## Features

| Area | What you get |
|---|---|
| **Versioned prompts** | System + user templates with `{{ variables }}` (strict rendering: a missing variable is an error), immutable version history with commit messages, line + word-level diff between any two versions, temperature/max-token params per version. |
| **Test suites** | Cases with variables and assertions, suite-wide default assertions, pinned or "latest" prompt version, default models, concurrency/timeout/retry policy, gate thresholds. |
| **Assertions** | `exact`, `contains`, `not_contains`, `regex` (optionally on a JSON path like `label` or `items.0.sku`), `json_valid`, `json_schema` (Draft 2020-12), `latency_ms`, `token_count` (total/prompt/completion), `cost_usd` (per-model pricing table), `length` (chars/words/tokens), `semantic_similarity` (offline lexical, or embeddings), `llm_judge` (any model target as judge). Weighted scores per case. |
| **Multi-model runs** | Every case × every selected model, executed by a worker with a concurrency limit, per-call timeouts and retries (exponential backoff with jitter, honours `Retry-After`). Runs freeze their plan, resume after a crash, and can be cancelled. |
| **Diffs** | Side-by-side word-level diff between models in a run, or between a candidate and the baseline output for the same case. |
| **Regression detection** | Against a pinned baseline run: newly failing / fixed / still failing cases, score deltas, p50/p95 latency and cost deltas per model (a new model is compared against the baseline's model). |
| **CI gates** | `promptsuite run --suite X --gate` exits 1 when a gate fails; writes JUnit XML and a Markdown summary (also appended to `$GITHUB_STEP_SUMMARY`). Local mode needs no server; remote mode runs on your PromptSuite server. A composite GitHub Action is included. |
| **Dashboard** | Overview with pass-rate trend, p95 latency and cost per model, suites with per-model trend charts, run detail with gate checks, regression table, results matrix and diff drawer. Light/dark/system theme, skeletons, empty states, toasts, responsive. |
| **Security** | JWT in an httpOnly SameSite cookie behind a same-origin proxy, hashed API tokens (`pst_…`) for CLI/CI, RBAC (first user is ADMIN; ADMIN ⊇ EDITOR ⊇ VIEWER), rate limits per route group with `Retry-After`, strict Pydantic validation, structured JSON errors, provider keys only via env (`api_key_env` stores the env var *name*). |

## Screenshots

| | |
|---|---|
| ![Overview](docs/screenshots/overview-dark.png) | ![Overview light](docs/screenshots/overview-light.png) |
| **Overview** — pass-rate trend (ringed points failed their gate), latency and cost by model | Light theme |
| ![Case diff](docs/screenshots/case-diff-dark.png) | ![Prompt diff](docs/screenshots/prompt-diff-light.png) |
| **Side-by-side output diff** — classifier-v1 vs v2 on the same case | **Prompt version diff** — v3 silently drops the `shipping` label |
| ![Regression light](docs/screenshots/run-regression-light.png) | ![Suite](docs/screenshots/suite-dark.png) |
| **Regression vs baseline** — gate checks and per-model deltas | **Suite** — config, gate, per-model trends, cases, runs |
| ![Models](docs/screenshots/models-dark.png) | ![Mobile](docs/screenshots/mobile-overview.png) |
| **Models** — providers, pricing, availability | Mobile |

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        B[Browser dashboard]
        CLI["promptsuite CLI<br/>(local or remote mode)"]
        GHA[GitHub Action / CI]
    end
    subgraph Web["web · Next.js 16"]
        UI[React pages<br/>SVG charts, diffs]
        PX["/api/* same-origin proxy<br/>httpOnly session cookie"]
    end
    subgraph API["api · FastAPI"]
        R[REST routers<br/>RBAC · rate limits · JSON errors]
        S[Run service<br/>freezes plan]
        W[Embedded worker thread<br/>SKIP LOCKED queue]
        E[Engine<br/>templating · assertions · regression · gates · reports]
    end
    subgraph Providers
        L[Built-in local models<br/>echo · classifier · extractor · judge]
        O[OpenAI-compatible<br/>OpenAI · Ollama · vLLM · LM Studio]
        A[Anthropic Messages]
    end
    PG[(PostgreSQL)]
    B --> UI --> PX --> R
    CLI -- Bearer pst_ token --> R
    GHA --> CLI
    CLI -. local mode .-> E
    R --> S --> PG
    W -- claim / persist / heartbeat --> PG
    W --> E
    E --> L
    E --> O
    E --> A
```

- **apps/api** — Python 3.12 package `promptsuite`:
  - `promptsuite.engine` — pure evaluation core (templating, tokens, pricing, providers, assertions, executor, diffing, regression, gates, reports). No database or web imports; the CLI uses only this.
  - `promptsuite.api` — FastAPI app, SQLAlchemy 2 models, Alembic migrations, RBAC, rate limiting, run service, background worker, seed.
  - `promptsuite.cli` — the `promptsuite` command.
- **apps/web** — Next.js 16 (React 19, Tailwind 4). All API traffic goes through a same-origin `/api/*` route handler, so the session cookie is never exposed to JavaScript and no CORS is needed.
- **PostgreSQL 16** — the only stateful service. The run queue uses `SELECT … FOR UPDATE SKIP LOCKED`; no Redis.

### Run lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant C as CLI / dashboard
    participant API as FastAPI
    participant DB as PostgreSQL
    participant W as Worker
    participant M as Model provider
    C->>API: POST /api/suites/{slug}/runs
    API->>DB: insert run (status=queued, frozen plan)
    API-->>C: 202 Accepted {run}
    loop every poll interval
        W->>DB: SELECT ... FOR UPDATE SKIP LOCKED
    end
    W->>DB: status=running, heartbeat
    par up to `concurrency` cases x models
        W->>M: completion (timeout per call)
        alt 429 / 5xx / timeout
            M-->>W: retryable error
            W->>W: backoff (Retry-After or exp. jitter)
            W->>M: retry (max_retries)
        end
        M-->>W: output + usage tokens
        W->>W: assertions, cost = tokens x pricing
        W->>DB: insert result, completed_jobs++
    end
    W->>DB: compare vs pinned baseline, evaluate gate, status=completed
    C->>API: GET /api/runs/{id} (poll) then /snapshot
    C->>C: regression + gate, JUnit XML, Markdown
    C-->>C: exit 0 (pass) or 1 (gate failed)
```

## Quickstart

### Docker Compose (one command)

```bash
cp .env.example .env          # set POSTGRES_PASSWORD, JWT_SECRET (openssl rand -hex 32), SEED_PASSWORD
docker compose up --build -d  # postgres, migrate (one-shot), api (+ embedded worker), web
docker compose --profile seed run --rm seed   # demo data with real runs (idempotent)
```

Open http://localhost:3500 and sign in as `admin@promptsuite.dev` with your `SEED_PASSWORD`
(also `editor@…` and `viewer@…`). API docs: http://localhost:4500/api/docs.

### Local development

Requirements: Python 3.12+, Node 22, PostgreSQL 16.

```bash
make install                  # API venv + editable CLI, web node_modules
cp .env.example .env          # DATABASE_URL, JWT_SECRET, SEED_PASSWORD
make migrate && make seed     # FORCE=1 make seed to wipe and reseed
make dev-api                  # http://localhost:4500 (worker runs in-process)
make dev-web                  # http://localhost:3500
make lint typecheck test      # ruff + mypy --strict + pytest, eslint + tsc + vitest
make gate                     # run every example suite's gate locally
```

### CLI

```bash
pip install ./apps/api        # or: pip install "promptsuite @ git+https://github.com/bhuvanbhuvvi01-ship-it/llm-prompt-regression-suite#subdirectory=apps/api"

# Local mode: everything from a project file, baselines as committed JSON snapshots
promptsuite validate --config examples/promptsuite.yaml
promptsuite run --config examples/promptsuite.yaml --suite ticket-triage \
  --gate --baseline examples/baselines/ticket-triage.json --junit junit.xml --markdown summary.md
promptsuite run ... --model local/classifier-v2          # try a candidate model (exit 1: regression)
promptsuite run ... --prompt-version 3                    # try a prompt version (exit 1: regression)
promptsuite run ... --update-baseline                     # accept the current behaviour as the new baseline

# Remote mode: run on the server, compare against the suite's pinned baseline
export PROMPTSUITE_API_URL=https://promptsuite.example.com PROMPTSUITE_TOKEN=pst_...
promptsuite run --suite ticket-triage --gate --junit junit.xml
```

`PROMPTSUITE_API_URL` selects remote mode only when no `--config` is given, so a job can export it and still run local-mode checks.
Exit codes: `0` passed (or no `--gate`), `1` gate failed, `2` usage/configuration error, `3` the run could not execute.
In CI, `--gate` also records the commit (`GITHUB_SHA`/ref) on the run and appends the Markdown summary to the job summary.

### GitHub Action

[`.github/workflows/prompt-gate.yml`](.github/workflows/prompt-gate.yml) is a ready-to-use workflow that gates every PR on the three example suites, using the composite action in [`action.yml`](action.yml):

```yaml
- uses: actions/checkout@v4
- uses: bhuvanbhuvvi01-ship-it/llm-prompt-regression-suite@main
  with:
    suite: ticket-triage
    config: promptsuite.yaml                       # local mode
    baseline: baselines/ticket-triage.json
    # remote mode instead:
    # api-url: ${{ vars.PROMPTSUITE_API_URL }}
    # token: ${{ secrets.PROMPTSUITE_TOKEN }}
```

The main CI workflow also **dogfoods** the gate: it migrates and seeds a fresh database, starts the API,
and asserts that `promptsuite run --gate` exits 0 for the production model and 1 for the regressed
candidate model and prompt version.

## The demo (offline models with real regressions)

`examples/promptsuite.yaml` defines three suites, seeded with 12 runs over a week:

| Suite | Baseline | Regressions you can inspect |
|---|---|---|
| **ticket-triage** (13 cases) | `classifier-v1` + prompt v2: 92.3% (one known-hard case) | `classifier-v2` loses billing keywords → 2 newly failing, p95 latency +120%, cost +120%; prompt v3 drops `shipping` from the label list → both shipping cases fail |
| **order-extraction** (8 cases) | `extractor-v1`: 100% | `extractor-v2` returns amounts as strings (JSON Schema fails) and wraps ~35% of outputs in code fences (`json_valid` fails) |
| **reply-quality** (4 cases) | `echo-v1`: 100% | `echo-terse` truncates replies to 12 words → misses ticket references; similarity and the LLM judge drop |

Built-in local model behaviours (`provider: local`, `config.behaviour`):

| Behaviour | What it does | Config |
|---|---|---|
| `echo` | Renders the user message (template echo) | `prefix`, `suffix`, `max_words`, `transform` |
| `keyword-classifier` | Scores labels by keyword hits inside `<input>…</input>`; honours a `Labels:` line in the prompt; JSON when the prompt asks for JSON | `labels`, `default_label`, `output`, `include_rationale` |
| `json-extractor` | Extracts order id, email, amount, currency, phone, date, name; honours a `Fields:` line | `default_fields`, `amount_as_string`, `code_fence_rate`, `indent` |
| `rubric-judge` | Scores `<output>` against `<rubric>` criteria (quoted terms must appear) and returns `{"score", "reasoning"}` | `term_threshold` |

All behaviours share `latency_ms`, `latency_jitter_ms`, `error_rate`, `error_kind` (`rate_limit`/`server_error`) and `seed`.
Latency is actually slept (so timeouts are real); errors are deterministic per input *and attempt*, so retries can recover; token usage uses an approximate tokenizer.

## Provider setup

| Provider | Target `provider` | Environment | Target `config` |
|---|---|---|---|
| OpenAI | `openai` | `OPENAI_API_KEY` | `stream`, `extra_body` |
| Ollama / vLLM / LM Studio | `openai` | `OPENAI_BASE_URL=http://localhost:11434/v1` (key optional) | `base_url`, `api_key_env` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY`, optional `ANTHROPIC_BASE_URL` | `stream`, `default_max_tokens` |

Create targets in the API (`POST /api/models`, admin) or a project file:

```yaml
models:
  - name: ollama/llama3.1
    provider: openai
    provider_model: llama3.1:8b
    config: { base_url: http://localhost:11434/v1, stream: true }
    pricing: { input_per_mtok: 0, output_per_mtok: 0 }
  - name: anthropic/haiku
    provider: anthropic
    provider_model: claude-3-5-haiku-latest
    config: { api_key_env: ANTHROPIC_API_KEY }
```

Both adapters parse non-streaming and server-sent-event streaming responses, read usage tokens
(OpenAI `stream_options.include_usage`, Anthropic `message_start`/`message_delta`), map 408/409/429/5xx/529 and
network errors to retryable failures with `Retry-After`, and fall back to estimated usage when a server reports none.
They are tested against real fake HTTP servers implementing both API shapes. Default prices in
`promptsuite/engine/pricing.py` are a starting point; set your provider's current prices per target.

## API

Interactive OpenAPI docs at `/api/docs`. Resource fields are camelCase; configuration documents (assertions,
gate thresholds, local-model config) keep the snake_case keys used in `promptsuite.yaml`.
Errors are always `{"error": {"code", "message", "details?"}}`.

| Method & path | Role | Description |
|---|---|---|
| `POST /api/auth/register` · `/login` · `/logout`, `GET /api/auth/me` | public / any | Session cookie auth; first user becomes ADMIN |
| `GET/POST /api/tokens`, `DELETE /api/tokens/{id}` | any | API tokens for CLI/CI (secret shown once, stored hashed) |
| `GET /api/users`, `PATCH /api/users/{id}/role` | admin | Team management (last admin protected) |
| `GET /api/providers`, `GET /api/models` | viewer | Provider status (no secrets) and model targets |
| `POST /api/models`, `PATCH/DELETE /api/models/{id}` | admin | Manage targets and per-model pricing |
| `POST /api/playground` | editor | Render a prompt version and call models once |
| `GET/POST /api/prompts`, `GET/PATCH/DELETE /api/prompts/{slug}` | viewer / editor / admin | Prompts |
| `POST /api/prompts/{slug}/versions`, `GET …/versions/{n}` | editor / viewer | Immutable versions |
| `GET /api/prompts/{slug}/diff?from=1&to=2`, `POST …/render` | viewer | Line + word diff, render preview |
| `GET/POST /api/suites`, `GET/PATCH/DELETE /api/suites/{slug}` | viewer / editor / admin | Suites incl. gate config |
| `POST/PATCH/DELETE /api/suites/{slug}/cases[/{id}]` | editor | Test cases |
| `PUT /api/suites/{slug}/baseline` | editor | Pin (or clear) the baseline run |
| `GET /api/suites/{slug}/trend` | viewer | Per-run, per-model pass rate, latency, cost |
| `POST /api/suites/{slug}/runs` | editor | Queue a run (202) — models, prompt version, label, git metadata |
| `GET /api/runs` (filters, pagination), `GET /api/runs/{id}`, `POST …/cancel` | viewer / editor | Runs and progress |
| `GET /api/runs/{id}/results` · `/evaluation` · `/cases/{key}` | viewer | Results, regression + gate, case outputs with word diffs |
| `GET /api/runs/{id}/snapshot` · `/report.md` · `/report.xml` | viewer | Portable snapshot, Markdown summary, JUnit XML |
| `GET /api/stats/overview` | viewer | Dashboard aggregates |
| `GET /health` | public | DB check + worker mode |

Rate limits (per client per minute, `429` + `Retry-After`): whole API `RATE_LIMIT_PER_MINUTE`, credential
endpoints `AUTH_RATE_LIMIT_PER_MINUTE`, run creation/playground `RUN_RATE_LIMIT_PER_MINUTE`. Token-authenticated
clients are limited per token. Counters are in-process (the API is a single service).

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | — (required) | PostgreSQL URL (`postgresql://` or `postgres://` accepted) |
| `JWT_SECRET` | — (required, ≥ 32 chars) | Signs session tokens |
| `ENVIRONMENT` | `development` | `production` enables secure cookies |
| `COOKIE_SECURE` | auto | Override secure-cookie detection (e.g. `false` for plain-HTTP compose) |
| `PORT` | `4500` (api), `3500` (web) | Listen port (Railway injects it) |
| `CORS_ORIGINS` | `http://localhost:3500` | Comma-separated origins allowed to call the API directly |
| `SESSION_TTL_HOURS` | `12` | Session lifetime |
| `RATE_LIMIT_PER_MINUTE` / `AUTH_…` / `RUN_…` | `240` / `10` / `30` | Rate limits |
| `EMBEDDED_WORKER` | `true` | Execute runs inside the API process |
| `WORKER_MAX_CONCURRENT_RUNS` | `2` | Runs executed in parallel per worker |
| `WORKER_POLL_INTERVAL_S` / `WORKER_STALE_AFTER_S` | `1.0` / `120` | Queue polling; requeue runs whose heartbeat stopped |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` | OpenAI / — | OpenAI-compatible provider |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL` / `ANTHROPIC_VERSION` | — / api.anthropic.com / `2023-06-01` | Anthropic provider |
| `EMBEDDINGS_MODEL` | — | Enables `semantic_similarity` with `method: embedding` |
| `PROVIDER_HTTP_TIMEOUT_S` | `120` | HTTP client timeout (per-call timeouts come from the suite) |
| `SEED_PASSWORD` | — (seed only) | Password for the demo users |
| `SEED_API_TOKEN` | — | Seed also creates an admin API token with this value (`pst_…`) |
| `SEED_CONFIG` | `examples/promptsuite.yaml` | Project file the seed imports |
| `PROMPTSUITE_API_URL` / `PROMPTSUITE_TOKEN` | — | CLI remote mode |
| `API_INTERNAL_URL` | `http://localhost:4500` | Web → API proxy target (read per request) |

## Deployment (Railway or any container host)

Three services: **postgres**, **api** (`apps/api/Dockerfile`), **web** (`apps/web/Dockerfile`). Both images build from the repository root, bind `0.0.0.0`, listen on `$PORT` and expose `GET /health`.

- **api** — variables: `DATABASE_URL` (reference the Postgres service), `JWT_SECRET`, `ENVIRONMENT=production`, optional provider keys. Pre-deploy command: `alembic upgrade head`. Seed once (idempotent, skips when data exists): `python -m promptsuite.api.seed` with `SEED_PASSWORD` (`--force` to wipe and reseed). The run worker runs in-process (`EMBEDDED_WORKER=true`); for heavier loads set it to `false` and add a service running `python -m promptsuite.api.worker`.
- **web** — variables: `API_INTERNAL_URL` pointing at the API's private URL (e.g. `http://api.railway.internal:${PORT}`). Expose the web service publicly; the API can stay private.

## Testing

- **API (pytest, 128 tests)** — every assertion type incl. JSON Schema, templating, token/cost math, similarity, word/line diffing, regression detection, gates, JUnit XML validity (parsed and counts cross-checked), Markdown, executor concurrency limits/retries/backoff/timeouts/cancellation/resume, local models, OpenAI + Anthropic adapters against fake HTTP servers (non-streaming, SSE streaming, usage, 429 with `Retry-After`, 5xx/529, mid-stream errors, timeouts), CLI exit codes in local and remote mode (against a live uvicorn server and worker), auth/RBAC/validation/structured errors, a real `429` per route group, worker claiming (SKIP LOCKED), stale-run recovery and resume, seed idempotency.
- **Web (vitest)** — formatting/delta tone helpers, diff splitting, assertion labels, JSON editor validation, the API client (errors, 401 event, 204), and server-rendered components (side-by-side and line diffs, charts, badges).
- **Static checks** — ruff (lint + format), mypy `--strict`, ESLint, `tsc --noEmit`, `alembic check` (migrations match models).

## Project layout

```text
apps/api/promptsuite/engine/   pure evaluation engine (providers, assertions, executor, regression, gates, reports)
apps/api/promptsuite/api/      FastAPI server, models, routers, services, worker, seed
apps/api/promptsuite/cli/      promptsuite CLI
apps/api/alembic/              migrations
apps/api/tests/                pytest suite (+ fake OpenAI/Anthropic servers)
apps/web/                      Next.js dashboard
examples/                      promptsuite.yaml + committed baseline snapshots
action.yml                     composite GitHub Action
.github/workflows/             CI (lint, types, tests, build, dogfood gate, docker) + example prompt gate
docs/                          diagrams and screenshots
```

## License

MIT
