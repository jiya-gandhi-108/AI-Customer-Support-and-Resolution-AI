.PHONY: up down logs migrate revision test lint web-dev api-dev

up:            ## Start the full stack (db, redis, api, worker, beat, web)
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f api worker

migrate:       ## Apply database migrations
	cd backend && alembic upgrade head

revision:      ## Create a migration: make revision m="add something"
	cd backend && alembic revision --autogenerate -m "$(m)"

api-dev:       ## Run the API with reload (needs db + redis: docker compose up -d db redis)
	cd backend && uvicorn app.main:app --reload --port 8000

web-dev:
	cd frontend && npm run dev

test:
	cd backend && pytest -q
	cd frontend && npm run lint && npm run typecheck && npm test

lint:
	cd backend && ruff check app tests alembic
