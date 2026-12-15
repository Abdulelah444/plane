# QA harness

What is here and how to drive it.

## Stub AI provider

`python3 docs/qa/stub_provider.py [--port 9099] [--script script.json]`

An OpenAI-compatible server (`/v1/chat/completions`, `/v1/models`) with deterministic,
scripted responses. Point a provider's `base_url` at `http://127.0.0.1:9099/v1` (model
`stub-model`) and generation is reproducible. No API key needed. Response selection:
the last user message is matched against the script's keys (first match wins), with a
`default` fallback.

## Seed data

`uv run python manage.py seed_vault_local` (once the API DB is migrated) creates:

- user `qa@example.com`, workspace `qa-workspace`, project `QA` (`identifier=QA`)
- vault folders `Specs`, `Specs/Designs`
- vault file rows `README.md`, `index.html`, `data.csv`, `config.json`, `report.pdf`
- the default `Module design document` template (task, 10 sections).

Idempotent. Rows only — byte content lives in the object store (MinIO), not this command.

## Screenshots

Playwright CLI (Chromium headless shell installed):

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 <url> docs/qa/<name>-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 <url> docs/qa/<name>-390.png
```

`harness.html` is a static page used to prove the capture pipeline. App screenshots
(Vault, Templates, Copilot) require the full services stack (see DECISIONS.md).
