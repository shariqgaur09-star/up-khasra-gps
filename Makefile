# Convenience targets. ENV_FILE defaults to .env (copy from .env.example first).
ENV_FILE ?= ./.env
COMPOSE  := docker compose --env-file $(ENV_FILE)
NETWORK  := up-khasra-gps_default

.PHONY: up down logs ps migrate seed demo demo-remove e2e backup backup-verify backend-dev-image test-backend lint-backend test-frontend lint-frontend build-frontend check

up:              ## Build and start the full stack (db, redis, minio, migrate, api, web)
	$(COMPOSE) up -d --build --wait

down:            ## Stop the stack (keeps data volumes)
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

ps:
	$(COMPOSE) ps -a

migrate:         ## Apply Alembic migrations
	$(COMPOSE) run --rm migrate alembic upgrade head

seed:            ## Idempotently import roles and village metadata
	$(COMPOSE) run --rm migrate python -m app.cli seed

backup:          ## Database dump + object storage mirror into backups/<timestamp>/
	ENV_FILE=$(ENV_FILE) scripts/backup.sh

backup-verify:   ## Restore the latest backup into a scratch database and compare counts
	ENV_FILE=$(ENV_FILE) scripts/restore.sh "$$(ls -d backups/20*Z | tail -1)" --verify

demo:            ## Publish the SYNTHETIC demo village (refused in production)
	$(COMPOSE) run --rm migrate python -m app.cli seed-synthetic-demo

demo-remove:     ## Delete the SYNTHETIC demo village
	$(COMPOSE) run --rm migrate python -m app.cli remove-synthetic-demo

PLAYWRIGHT_IMAGE := mcr.microsoft.com/playwright:v1.65.1-noble

# Shares the web container's network namespace so the app is http://localhost:8080,
# a secure context in which browsers allow geolocation.
# A throw-away administrator is created for the run and deleted afterwards.
e2e: demo        ## Browser end-to-end tests against the running stack (synthetic data)
	@set -e; pw=$$(openssl rand -hex 16); email="e2e-admin-$$(date +%s)@example.test"; \
	echo "$$pw" | $(COMPOSE) run --rm -T migrate python -m app.cli create-user \
	  --email "$$email" --name "E2E test admin" --role admin --password-stdin >/dev/null; \
	status=0; docker run --rm --network container:$$($(COMPOSE) ps -q web) -v "$(CURDIR)/frontend:/work" \
	  -w /work -e BASE_URL=http://localhost:8080 -e CI=1 -e E2E_ADMIN_EMAIL="$$email" \
	  -e E2E_ADMIN_PASSWORD="$$pw" $(PLAYWRIGHT_IMAGE) npx playwright test || status=$$?; \
	set -a; . $(ENV_FILE); set +a; \
	$(COMPOSE) exec -T db psql -q -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" \
	  -c "DELETE FROM users WHERE email = '$$email'"; \
	exit $$status

backend-dev-image:
	docker build -q --target dev -t up-khasra-gps/api:dev backend >/dev/null

# Backend tests run in the dev image against the compose PostGIS/Redis.
# They create and drop their own scratch databases.
test-backend: backend-dev-image
	@set -a; . $(ENV_FILE); set +a; \
	docker run --rm --network $(NETWORK) -v "$(CURDIR)/backend:/app" -u root \
	  -e TEST_DATABASE_URL="postgresql+psycopg://$${POSTGRES_USER}:$${POSTGRES_PASSWORD}@db:5432/$${POSTGRES_DB}" \
	  -e TEST_REDIS_URL=redis://redis:6379/15 \
	  -e TEST_S3_ENDPOINT=http://minio:9000 -e TEST_S3_BUCKET="$${MINIO_BUCKET:-khasra-maps}" \
	  -e TEST_S3_ACCESS_KEY="$${MINIO_ROOT_USER}" -e TEST_S3_SECRET_KEY="$${MINIO_ROOT_PASSWORD}" \
	  up-khasra-gps/api:dev pytest -p no:cacheprovider --cov=app -rs

lint-backend: backend-dev-image
	docker run --rm -v "$(CURDIR)/backend:/app" -u root up-khasra-gps/api:dev \
	  sh -c "ruff check . && ruff format --check . && mypy app tests"

test-frontend:
	cd frontend && npm test

lint-frontend:
	cd frontend && npm run lint && npm run typecheck

build-frontend:
	cd frontend && npm run build

check: lint-backend test-backend lint-frontend test-frontend build-frontend
