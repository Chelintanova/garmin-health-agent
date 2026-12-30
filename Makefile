.DEFAULT_GOAL := help
.PHONY: help setup test lint format format-check demo check collect stage-worker
help:
	@echo "make setup | test | lint | format | format-check | demo | check | collect"
setup:
	uv sync --frozen
test:
	uv run --frozen python -m unittest discover -s tests -v
	node --test tests/test_gateway.mjs tests/test_report_binding.mjs
lint:
	uv run --frozen ruff check .
format:
	uv run --frozen ruff format .
format-check:
	uv run --frozen ruff format --check .
demo:
	uv run --frozen python mcp_server.py --mode demo
check:
	uv run --frozen python agent.py --check
collect:
	uv run --frozen python agent.py

stage-worker:
	uv run --frozen python deploy/cloudflare/stage_private.py
