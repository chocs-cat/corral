# The checks CI runs, too: .github/workflows/ci.yml calls `lint` and `test`.
.PHONY: check lint test

# Everything to run before a push.
check: lint test

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run ty check

test:
	uv run pytest -q
