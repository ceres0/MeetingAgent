.PHONY: install test lint demo eval serve offline browser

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
	uv run --frozen meeting-agent studio

offline:
	uv run --frozen meeting-agent studio --offline

browser:
	npm run lint
	npm run format:check
	npm test
