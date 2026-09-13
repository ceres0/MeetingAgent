.PHONY: install test lint demo eval serve

install:
	uv sync --frozen

test:
	uv run pytest -q

lint:
	uv run ruff check .

demo:
	uv run meeting-agent demo

eval:
	uv run meeting-agent eval

serve:
	uv run meeting-agent serve --fake
