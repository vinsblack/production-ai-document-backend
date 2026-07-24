.PHONY: install migrate run lint test check

install:
	python -m pip install -e ".[dev]"

migrate:
	alembic upgrade head

run:
	uvicorn app.main:app --reload

lint:
	ruff check .

test:
	pytest

check: lint test

