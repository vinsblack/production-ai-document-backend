.PHONY: install migrate run worker lint test check

install:
	python -m pip install -e ".[dev]"

migrate:
	alembic upgrade head

run:
	uvicorn app.main:app --reload

worker:
	python -m app.workers.document_worker

lint:
	ruff check .

test:
	pytest

check: lint test

