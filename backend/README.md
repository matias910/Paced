# Paced backend — Phase 06.0 foundation

This is **not** a functional API. It contains no product routes, user model,
domain tables, application migrations, authentication handlers or deployment
configuration. G1–G4 are open. Do not run `migrate` or `makemigrations`.

## Local setup

Use Python 3.13 and Docker Compose from the repository root. The PostgreSQL
container has only ephemeral storage and binds to loopback. It is intentionally
not a data-retention solution.

```sh
docker compose up -d --wait postgres
cd backend
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
# Replace PACED_SECRET_KEY in .env with a locally generated random value.
set -a
. ./.env
set +a
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

A request to the server root returns 404 by design; there are no routes. On
Windows, use the equivalent virtual environment activation and environment
variable export syntax. Production settings refuse to start.

## Tests

Use a separate, empty disposable database. With the local Compose service up,
run from the repository root:

```sh
docker compose exec -T postgres createdb -U paced_local paced_test
```

Then from the activated backend environment:

```sh
export PACED_DB_NAME=paced_test
export DJANGO_SETTINGS_MODULE=config.settings.test
python -m pip check
python -m ruff check .
python -m ruff format --check .
python manage.py check
python -m pytest
```

The database smoke test uses a direct connection and verifies there are no
tables in the public schema. No test performs migrations. To return to local
development, unset DJANGO_SETTINGS_MODULE and set PACED_DB_NAME=paced_dev.
To discard the entire local database container, run `docker compose down`
from the repository root (all its data is ephemeral).

CI runs the same checks against an independent disposable PostgreSQL service.
No external credentials, cloud providers, or deployment steps are involved.

This is the backend-only foundation PR. React/Vite, Vitest/RTL, Playwright and
the frontend CI lane follow in another bounded Phase 06.0 PR. This PR does not
close any existing feature issue or verification gate.
