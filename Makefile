SHELL := /bin/bash
.DEFAULT_GOAL := help
BACKEND := backend
FRONTEND := frontend
UV := uv --directory $(BACKEND)

.PHONY: help setup dev dev-backend dev-frontend worker fixtures test test-backend test-frontend test-e2e lint fmt openapi models ci migrate doctor

help: ## List targets
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[33m%-14s\033[0m %s\n", $$1, $$2}'

setup: ## Install backend (uv, Python 3.11) and frontend (npm) deps; create .env from the example
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example: fill in your keys")
	$(UV) sync
	cd $(FRONTEND) && npm install

dev: ## Run backend (:8090, reload), one pipeline worker and frontend (:5180); Ctrl-C stops all
	@trap 'kill 0' INT TERM EXIT; \
	  $(UV) run amm serve --reload & \
	  $(UV) run amm worker & \
	  (cd $(FRONTEND) && npm run dev) & \
	  wait

dev-backend: ## Backend only
	$(UV) run amm serve --reload

dev-frontend: ## Frontend only (VITE_API_MOCKS=on for the offline mock API)
	cd $(FRONTEND) && npm run dev

worker: ## A pipeline worker (run more for parallelism; Ctrl-C re-queues its job to resume)
	$(UV) run amm worker

fixtures: ## Generate synthetic test clips + fetch the CC-BY test clip (add ARGS=--full for the film)
	$(UV) run python tests/fixtures/make_clips.py
	scripts/fetch_test_media.sh $(ARGS)

test: test-backend test-frontend ## Run all tests

test-backend: ## Backend tests in parallel parts (one process: cd backend && uv run pytest)
	@scripts/test_backend.sh

test-frontend:
	cd $(FRONTEND) && npm test

test-e2e: ## Playwright in Chrome, on the mock API (PW_BUNDLED=1 for Playwright's own Chromium)
	cd $(FRONTEND) && npx playwright test smoke.spec.ts phone.spec.ts

ci: ## Everything that must pass before a merge: lint, types, unit, API contract, browser smoke
	@scripts/ci.sh

openapi: ## Export the API contract to docs/openapi.json
	$(UV) run amm openapi

models: ## Download the models of a profile now (ARGS="--profile deep")
	$(UV) run amm models download $(ARGS)

lint: ## ruff + mypy (strict) + eslint + tsc + prettier --check
	$(UV) run ruff check amm tests
	$(UV) run ruff format --check amm tests
	$(UV) run mypy amm tests
	cd $(FRONTEND) && npm run lint

fmt: ## Auto-format everything
	$(UV) run ruff format amm tests
	$(UV) run ruff check --fix amm tests
	cd $(FRONTEND) && npm run fmt

migrate: ## Apply DB migrations (schema movie_metrics in the shared aura DB)
	$(UV) run amm db upgrade

doctor: ## Check ffmpeg, DB, tokens, MPS, disk
	$(UV) run amm doctor
