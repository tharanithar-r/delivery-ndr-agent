.PHONY: install requirements lint fmt test

install:
	uv sync

requirements:
	uv export --no-dev --no-hashes --no-emit-project -o requirements.txt

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

test:
	uv run pytest
