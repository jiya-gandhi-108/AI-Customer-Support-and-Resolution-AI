.PHONY: up down logs migrate revision test lint web-dev api-dev seed eval eval-scenarios review prod-up prod-logs backup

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
	cd backend && ruff check app tests alembic ../eval

seed:          ## Create (or recreate) the demo workspace
	cd backend && python -m app.seed

eval:          ## Understanding evaluation (209 labelled messages) -> eval/reports/
	cd backend && python ../eval/run_understanding.py --provider $${PROVIDER:-heuristic}

eval-scenarios: ## End-to-end scenarios (31) against the TEST database -> eval/reports/
	cd backend && EVAL_REPORT=1 pytest -q tests/test_eval_scenarios.py

review:        ## Human review of evaluation labels: make review who="Your Name"
	python eval/review.py --reviewer "$(who)"

prod-up:       ## Production stack (needs .env.production): TLS proxy, api, worker, beat, web
	docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build

prod-logs:
	docker compose -f docker-compose.prod.yml --env-file .env.production logs -f api worker

backup:        ## Dump the production database to ./backups
	./deploy/backup.sh
