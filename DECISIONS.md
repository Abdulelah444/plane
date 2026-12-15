# Decisions (feat/ai-copilot, templates + copilot brief)

Every choice made without the owner is recorded here, newest first.

## Infra reality — can a Playwright run happen on this box? (Phase 0)

The brief (ground rule 0.2) requires a local run drivable by Playwright, seeded, with
a stub AI provider, screenshots at 1440px and 390px.

What this box can and cannot do (verified at the start of Phase 1):

- `docker` is not installed; the API normally runs in Docker (`docker-compose-local.yml`).
- `redis-server`, `rabbitmq-server`, `minio` are **not installed**. The API parses
  `REDIS_URL`/RabbitMQ env (import needs the vars), but real queues/storage services
  are absent, so a full API + worker + MinIO stack cannot run.
- No `uvicorn`/`gunicorn`; the API would run `manage.py runserver` (single process).
- Port `3000` is occupied by an unrelated `next-server` (the `Fares_Agent` project on
  this box), so Plane's `pnpm dev` (which wants :3000) cannot bind.
- Playwright and its browsers are **not installed**; no system Chromium/Chrome.

**Decision (0.2):** Build the foundation that does not depend on the missing infra —
a deterministic stub AI provider, an idempotent seed command, and a pytest-level test
harness (the API tests we can run against a real Postgres). Do **not** claim Playwright
screenshots; record the exact missing pieces here. Playwright browser install will be
attempted once; if it fails, the blocker is recorded, not papered over.

- Stub provider is stdlib-only (`docs/qa/stub_provider.py`), OpenAI-compatible
  (`/v1/chat/completions`, `/v1/models`), deterministic and scripted by a JSON file so
  generation tests can assert exact outcomes.

## Product decisions (Part 1, Templates)

- Prompts/rules/blocks live in the DB only. The document carries `templateId` +
  `sectionId` + `status` + `collapsed`; **no `data-hint`, no prompt text, no rules text**
  in saved HTML.
- `collapsed` is per-user UI state, local only, never persisted into the document.
- Model never authors HTML/Markdown structure: it emits typed JSON matching `blocks`,
  our renderer turns it into editor nodes.
- `ref` resolution and id assignment (`R1`, `T1`, …) are done by our code, never the model.
- `source: collected` sections (e.g. `open_items`) run last, by code, not the model.

## Product decisions (Part 2, Copilot)

- (filled in as that part starts)

## Migration / rollback notes

- (filled in as migrations land)
