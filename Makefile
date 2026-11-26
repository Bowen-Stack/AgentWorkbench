ifeq ($(OS),Windows_NT)
PY := .venv/Scripts/python.exe
else
PY := .venv/bin/python
endif

.PHONY: install dev test lint format typecheck coverage e2e size build image eval probes

install:
	$(PY) -m pip install -e ".[dev]"
	cd frontend && npm ci

dev:
	$(PY) -m uvicorn --factory agent_workbench.api.main:create_app --reload &
	cd frontend && npm run dev

test:
	$(PY) -m pytest backend/tests -q
	cd frontend && npm test

lint:
	$(PY) -m ruff check src backend/tests
	$(PY) -m ruff format --check src backend/tests
	cd frontend && npm run lint && npm run format:check

format:
	$(PY) -m ruff format src backend/tests
	cd frontend && npm run format

typecheck:
	$(PY) -m mypy --strict src/agent_workbench/core src/agent_workbench/llm
	cd frontend && npm run typecheck

coverage:
	$(PY) -m pytest backend/tests -q --cov=agent_workbench --cov-report=json:coverage.json --cov-fail-under=85
	$(PY) ops/check_coverage.py coverage.json

e2e:
	cd frontend && npm run test:e2e

size:
	cd frontend && npm run size

build:
	cd frontend && npm run build

image:
	docker build -t agent-workbench .

eval:
	$(PY) -m agent_workbench.eval

probes:
	$(PY) docs/audit/probes.py