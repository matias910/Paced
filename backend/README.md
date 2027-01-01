# Paced backend — Phase 06.2 (Accounts & Security)

Gates G1–G4 and the 19-table schema freeze are approved. The backend currently
implements the Phase 06.2 A01 account identity foundation (`users` and
`account_security` tables, `apps.accounts` initial migrations, and Argon2id
password hashing via `argon2-cffi`). Product endpoints, session issuance,
login/registration routes, and deployment settings remain staged for upcoming
Phase 06.2 assignments.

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
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

A request to the server root returns 404 by design while product routes remain
unwired. On Windows, use the equivalent virtual environment activation and
environment variable export syntax. Production settings refuse to start.

## Tests and verification

Use a separate disposable PostgreSQL test database. With the local Compose
service up, create `paced_test` from the repository root:

```sh
docker compose exec -T postgres createdb -U paced_local paced_test
```

Then from the activated backend environment:

```sh
export PACED_DB_NAME=paced_test
export DJANGO_SETTINGS_MODULE=config.settings.test
python -m pip check
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate
python -m ruff check .
python -m ruff format --check .
python -m pytest
```

The test suite runs production PostgreSQL integration tests (applying Django
migrations via `pytest-django`) alongside the Phase 06.1 verification suite
(which runs in isolated ephemeral `verify_<hex>` schemas without mutating the
`public` schema).

To return to local development, unset `DJANGO_SETTINGS_MODULE` and set
`PACED_DB_NAME=paced_dev`. To discard the entire local database container, run
`docker compose down` from the repository root (all its data is ephemeral).

CI runs the same checks, migration verification, and full test suite against an
independent disposable PostgreSQL 18.3 service. No external credentials, cloud
providers, or deployment steps are involved.

For React/Vite, Vitest/RTL, Playwright and the frontend CI lane, see
[frontend/README.md](../frontend/README.md).

## Production deployment & controlled migrations (Render + Neon)

Production configuration lives in `config/settings/production.py` and requires
all environment variables documented in [`.env.production.example`](./.env.production.example).

### Build phase (`backend/build.sh`)

`backend/build.sh` installs pinned runtime dependencies (`pip install -r requirements.txt`)
and intentionally **does not** execute database migrations. Running migrations
inside the build step can leave the live production schema mutated even if a
subsequent build/startup check fails or is rolled back.

### Controlled migration procedure

* **Render paid plans (Pre-Deploy Command):** Configure Render's **Pre-Deploy
  Command** to:
  ```sh
  python manage.py migrate --noinput
  ```
  Render executes the Pre-Deploy Command after the build succeeds and before
  routing traffic to the new release, aborting deployment if migrations fail.
* **Render Free plan (deliberate manual release procedure):** Because Render
  Free does not provide a Pre-Deploy Command or persistent SSH shell, run
  migrations deliberately from a trusted operator environment **before**
  deploying or promoting a release that includes schema changes:
  1. Create a Neon snapshot/branch backup if the release modifies existing tables.
  2. Export production environment variables, using Neon's **direct (non-pooler)**
     SSL connection string in `DATABASE_URL` so PostgreSQL DDL locks behave
     predictably.
  3. Inspect pending migrations before applying:
     ```sh
     DJANGO_SETTINGS_MODULE=config.settings.production python manage.py showmigrations
     DJANGO_SETTINGS_MODULE=config.settings.production python manage.py migrate --plan
     ```
  4. Apply migrations and verify a clean migration state:
     ```sh
     DJANGO_SETTINGS_MODULE=config.settings.production python manage.py migrate --noinput
     DJANGO_SETTINGS_MODULE=config.settings.production python manage.py migrate --check
     ```
  5. Deploy the new Render service revision (using Neon's pooled `DATABASE_URL`
     at runtime).
