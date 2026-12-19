# Running the API Test Suite

This guide covers running the Django/pytest suite for `apps/api` inside Docker via `docker-compose-test.yml` at the repo root. The compose file boots an isolated stack — Postgres, Valkey (Redis), RabbitMQ, MinIO — with tmpfs-backed data dirs, so every run begins from a clean slate and a single teardown command removes everything.

For background on the test layout, markers, and fixtures, see [`TESTING_GUIDE.md`](../plane/tests/TESTING_GUIDE.md) and [`README.md`](../plane/tests/README.md).

## Prerequisites

- Docker and Docker Compose v2 (`docker compose ...`)
- Env files generated via the setup script:

  ```bash
  ./setup.sh
  ```

  This copies `apps/api/.env.example` → `apps/api/.env` (along with the other app env files). The compose file reads `apps/api/.env`, so this step must run **before** the first `docker compose` invocation.

## Running the suite

All commands are run from the repo root.

### Full suite

```bash
docker compose -f docker-compose-test.yml up \
  --build \
  --abort-on-container-exit \
  --exit-code-from api-tests
```

- `--build` rebuilds the `api-tests` image when `Dockerfile.dev`, `pyproject.toml` or `uv.lock` change. Dependency changes also work without a rebuild: the entrypoint runs `uv sync --locked --inexact` against the mounted `uv.lock` before every run.
- `--abort-on-container-exit` stops the dependency services as soon as `api-tests` exits.
- `--exit-code-from api-tests` propagates pytest's exit code so this works in CI.

### Filtered runs

Use `docker compose run` to override the default `pytest` command. Anything you pass after the service name replaces that command, so start it with `pytest`.

```bash
# Only unit tests (marker defined in pytest.ini)
docker compose -f docker-compose-test.yml run --rm --build api-tests pytest -m unit

# A single directory, filtered by name
docker compose -f docker-compose-test.yml run --rm --build api-tests \
  pytest plane/tests/unit -k "test_workspace"

# Single file with verbose output
docker compose -f docker-compose-test.yml run --rm --build api-tests \
  pytest plane/tests/unit/models/test_workspace_model.py -vv
```

The available markers (`unit`, `contract`, `smoke`, `slow`) are declared in `apps/api/pytest.ini`.

### Teardown

```bash
docker compose -f docker-compose-test.yml down -v
```

`down` removes the containers and the `test_env` network; `-v` also removes the anonymous volumes the service images create. Because the data directories are tmpfs, no host state survives a teardown — every run starts clean. Run this between unrelated test sessions to free Docker resources.

## How it works

| Service      | Image                                               | Purpose                                 |
| ------------ | --------------------------------------------------- | --------------------------------------- |
| `test-db`    | `postgres:15.7-alpine`                              | Application database                    |
| `test-redis` | `valkey/valkey:7.2.11-alpine`                       | Cache / Celery broker                   |
| `test-mq`    | `rabbitmq:3.13.6-management-alpine`                 | Task queue                              |
| `test-minio` | `docker.io/pgsty/silo:RELEASE.2026-09-16T00-00-00Z` | S3-compatible object storage            |
| `api-tests`  | built from `apps/api/Dockerfile.dev`                | `uv sync`s the locked deps, runs pytest |

All four dependencies expose health checks; `api-tests` waits for `service_healthy` on each via `depends_on`, so pytest only starts once the stack is ready.

Test-time env overrides live in the compose file itself (`DJANGO_SETTINGS_MODULE=plane.settings.test`, `POSTGRES_HOST=test-db`, `DATABASE_URL` pointing at `test-db`, `REDIS_HOST=test-redis`, `REDIS_URL=redis://test-redis:6379/`, `RABBITMQ_HOST=test-mq`, `AWS_S3_ENDPOINT_URL=http://test-minio:9000`, and a placeholder `EMAIL_HOST=test-smtp.invalid` for the magic-link tests). Everything else is inherited from `apps/api/.env`.

## Troubleshooting

- **`./apps/api/.env: no such file or directory`** — run `./setup.sh` from the repo root.
- **Port already in use** — none of the test services publish host ports; if you see this it's coming from a different compose stack. Stop the local stack (`docker compose -f docker-compose-local.yml down`).
- **Stale image after `Dockerfile.dev` changes`** — rebuild explicitly: `docker compose -f docker-compose-test.yml build --no-cache api-tests`.
- **MinIO bucket missing** — the `test-minio` entrypoint creates the bucket named by `AWS_S3_BUCKET_NAME` (default `uploads`). Change the value in `apps/api/.env` and re-run.
- **Database state leaking between runs** — confirm you ran `down -v` (not just `down`). The tmpfs mounts are torn down with the container; `-v` also clears the anonymous volumes the images create.

## Running without Docker (local uv environment)

When Docker is not available, the suite can run directly against a local stack
(Postgres, Redis, RabbitMQ, MinIO) with the `uv` environment in `apps/api`:

```bash
cd apps/api
uv sync
uv run pytest
```

The test settings (`plane.settings.test`) are self-contained: they default
`APP_BASE_URL`/`WEB_URL` to `http://localhost:3000` and object storage to the
local MinIO (`access-key`/`secret-key` on `127.0.0.1:9000`), so no real AWS
credentials or a live frontend are required. Override any of these through the
environment when your stack differs.

**The test database must be UTF-8.** A Postgres cluster initialised with
`SQL_ASCII` cannot store the emoji and other Unicode that some contract tests
write, and those tests fail with `UntranslatableCharacter`. The Docker stack
uses `postgres:15.7-alpine` (UTF-8 by default), so this only bites a hand-rolled
local Postgres. If your local cluster is `SQL_ASCII`, recreate the test database
as UTF-8 once:

```bash
psql -U postgres -h 127.0.0.1 -p 5432 -c "DROP DATABASE IF EXISTS test_plane"
psql -U postgres -h 127.0.0.1 -p 5432 -c "CREATE DATABASE test_plane ENCODING 'UTF8' TEMPLATE template0"
```

(`test_plane` is the database pytest-django creates from `DATABASE_URL`; with
`--reuse-db` in `pytest.ini` it is kept between runs.)
