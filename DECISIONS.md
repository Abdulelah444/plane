# Decisions (feat/ai-copilot, templates + copilot brief)

Every choice made without the owner is recorded here, newest first.

## Comment threads — select → floating bar → anchored comment (text-selection quotes)

Task 3 of the work-item anchoring cards. The text-selection → anchored-comment UX
builds on task 2's groundwork (the `IssueCommentAnchor` model, `comment-marks`
endpoint, and the `CommentMark` TipTap mark). New decisions made here:

- **Highlight mark is `<mark data-comment-thread-id="…">`**, applied to the
  description _after_ the comment posts. The client generates the thread id
  (`crypto.randomUUID`) so the comment anchor and the description mark share one id.
- **Quote is wrapped in the HTML by text**, not by editor selection positions: the
  selection is gone once the composer opens, so the submit path re-finds the quoted
  range in the current `description_html` (prefix/suffix disambiguate repeats) and
  wraps each overlapping text run in its own `<mark>`. This never changes document
  text, so the server-side `comment-marks` endpoint (which rejects content changes)
  accepts it. Pure helper in `apps/web/.../comment-threads/wrap-quote.ts`, unit-tested.
- **Comment composer shows the quote as a chip above the editor**; posting an anchored
  comment sends `anchor` (`thread_id, quoted_text, prefix, suffix`) with the comment.
- **Highlight click → thread side panel** on desktop, **bottom sheet** on `<768px`
  (reusing the existing `useSize` breakpoint). No new dependency.
- **Copy link** copies `…/browse/<id>#comment-thread-<threadId>`; opening it scrolls to
  and flashes the highlight.

### Playwright reality for this task (updated)

`npx --yes playwright@1.49.1` **does work** on this box (it downloads its own
Chromium headless shell): both screenshot and `playwright test` run. So the
"Playwright passes at 1440 and 390" requirement is met against a deterministic
harness (`docs/qa/comment-thread-harness.html` + `comment-thread.spec.ts`, 8 tests
green at 1440 and 390). The harness mounts the real component states because the
**full app still cannot boot here** (no Docker/Postgres/Redis, port 3000 taken — see
Phase 0 below). `@playwright/test` is not in the workspace's dependency tree, so the
runnable proof was executed from a throwaway copy in `/tmp`; the spec is portable and
`docs/qa/README.md` records both the CLI screenshot command and the `npx playwright
test` invocation for any box where the package is installed.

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

- **Format builder is "free text by default".** A section with no `blocks` is
  "Free text" and the server falls back to prose, so simple templates need no
  setup (brief 1.3 b). The builder is opt-in per section.
- **Section `key` is derived from the heading and then frozen.** Saving fills a
  missing key from the heading (slugified, `tasks` → `tasks-2` on collision) but
  never rewrites a key that already exists, so `ref`s cannot silently break when
  a heading is edited.
- **Import is all-or-nothing with line numbers.** Every problem is collected and
  reported (`Line 3: kind — …`) and nothing is created unless the whole file
  validates. Errors are located by scanning the raw text for the offending
  key/value, because `JSON.parse` reports only a character position.
- **Import never creates a default template.** An imported template is always
  `is_default: false`, so pasting a file cannot silently change what new work
  items start with. Duplicate headings/keys in a file are rejected (headings are
  the human identity inside a template).
- **Export shape == import shape**, so an export can be pasted straight back
  (round-trip is unit tested).
- **Prompts/rules/blocks live in the DB only.** The document carries `templateId` +
  `sectionId` + `status` + `collapsed`; **no `data-hint`, no prompt text, no rules text**
  in saved HTML (sanitizer allowlist for the new `<section data-template-*>` node; migration
  0135 strips legacy `data-hint` without rewriting the content).
- `collapsed` is per-user UI state, local only, never persisted into the document.
- Model never authors HTML/Markdown structure: it emits typed JSON matching `blocks`,
  our renderer turns it into editor nodes.
- `ref` resolution and id assignment (`R1`, `T1`, …) are done by our code, never the model.
- `source: collected` sections (e.g. `open_items`) run last, by code, not the model.
- Structured data contract (see `plane/utils/template_blocks.py`): section model output is
  keyed by block index (`{"0": {...}, ...}`); prose→paragraphs, list→items,
  checklist→items (fixed_items prepended by us), table→rows, cards→cards. Any leaf text may
  be `{"open": "question"}` → renders as an inline "OPEN" callout, never loose prose.
- `render_blocks` emits editor HTML directly (real `<table>`, `data-type="taskList"`,
  `data-open` spans); the model is never asked to produce these.
- Ref resolution is keyed on section `key` + field name, with a cards `id`/title/field
  heuristic (see `resolve_ref`). Natural-language `coverage` DSL is **not yet implemented**;
  deterministic `ref` + structural (min_rows/count) checks are. Decided here, not done:
  the free-text "each X appears in exactly one Y" rules are parsed as a small engine later.
- Generation size cap: source capped at 60 000 chars; a `source_truncated` flag is returned
  and shown to the user. Retry up to 2 times with the exact validation errors.

## Product decisions (Part 2, Copilot)

- (filled in as that part starts)

## Migration / rollback notes

- 0133 template_fields_extension + 0134 backfill section keys: additive; reversing 0133 drops
  the new columns (rules/description/blocks/key/placeholder/source) and the section-key
  constraint. 0134 (key backfill) is a no-op on reverse.
- 0135 strip_data_hint: reverse is a no-op (the prompt attribute must not come back).
