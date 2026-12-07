.PHONY: install migrate seed dev-api dev-web lint typecheck test build gate up

install:            ## API virtualenv (+ editable CLI) and web dependencies
	cd apps/api && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pip install -e .
	cd apps/web && npm install

migrate:            ## Apply database migrations
	cd apps/api && .venv/bin/alembic upgrade head

seed:               ## Demo data with real runs (skips if data exists; FORCE=1 to reseed)
	cd apps/api && .venv/bin/python -m promptsuite.api.seed $(if $(FORCE),--force,)

dev-api:            ## API on :4500 (embedded worker) with reload
	cd apps/api && .venv/bin/uvicorn promptsuite.api.main:app --reload --port 4500

dev-web:            ## Web on :3500
	cd apps/web && npm run dev

lint:
	cd apps/api && .venv/bin/ruff check . && .venv/bin/ruff format --check .
	cd apps/web && npm run lint

typecheck:
	cd apps/api && .venv/bin/mypy promptsuite tests
	cd apps/web && npm run typecheck

test:
	cd apps/api && .venv/bin/pytest -q
	cd apps/web && npm test

build:
	cd apps/web && npm run build

gate:               ## Run every example suite's gate locally against the committed baselines
	for s in ticket-triage order-extraction reply-quality; do \
	  apps/api/.venv/bin/promptsuite run --config examples/promptsuite.yaml --suite $$s --gate --baseline examples/baselines/$$s.json -q || exit 1; done

up:                 ## Whole stack in Docker
	docker compose up --build -d
