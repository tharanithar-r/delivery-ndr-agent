.PHONY: install requirements lint fmt test web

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

# Rebuild the React console into app/static/app, which FastAPI serves.
web:
	cd frontend && npm install && npm run build
