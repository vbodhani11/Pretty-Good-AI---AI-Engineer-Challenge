.PHONY: test lint run scenarios

test:
	pytest -q

lint:
	ruff check .

run:
	uvicorn app.main:app --host 0.0.0.0 --port 8000

scenarios:
	pgai scenarios
