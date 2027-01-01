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

## Comment threads (select → comment → highlight)

`comment-thread-harness.html` mounts the comment-thread UI states (floating bar,
quote chip, posted highlight, thread panel) and is driven by `comment-thread.spec.ts`.
The full Plane stack does boot here: Postgres, Redis, MinIO and RabbitMQ are
local services, so a real app can run from a worktree (API on uvicorn/runserver,
web on a Vite port, the live server, and a Celery worker on the `copilot` queue)
with a stub provider on another port; see `n1-send-while-switching` and the
`page-open-lock`/`copilot-one-answer` specs. The harness is a quick static
stand-in for the comment-thread UI states, not a replacement for the live app.

Screenshots (captured with the CLI above):

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/comment-thread-harness.html?panel=side" docs/qa/comment-thread-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/comment-thread-harness.html?sheet=1" docs/qa/comment-thread-390.png
```

The interaction flow (select → comment, jump quote → highlight, tap highlight →
thread panel, copy link) is covered by `comment-thread.spec.ts`. Where
`@playwright/test` is installed, run:

```bash
npx playwright test docs/qa/comment-thread.spec.ts
```

On this box the package is not in the workspace, so the runnable proof used a
throwaway copy in `/tmp` (see DECISIONS.md); the spec itself is portable.

## Comment thread management (reply / resolve / reopen / orphan)

`comment-thread-manage.spec.ts` adds the Task 4 interactions to the same harness:
the thread composer (root + replies), resolve drops the highlight and surfaces
reopen, reopen restores it, the Resolved filter keeps resolved threads while All
shows everything, and deleting the quoted text orphans the thread without losing
it (it stays greyed with "the text this referred to was changed"). Run both specs
together:

```bash
npx playwright test docs/qa/comment-thread.spec.ts docs/qa/comment-thread-manage.spec.ts
```

## Page anchors and comments on comments

`comment-thread-page-and-comment.spec.ts` covers the two surfaces added after
the work item flow:

- section 10 of the harness — a page keeps **both** anchors while the body is
  edited (the marks are Yjs changes, so an edit merges instead of dropping
  them), and
- section 11 — a comment's own text carries a mark that opens its thread. The
  390 case enables touch, since a phone has no hover,
- sections 13–14 — the Word-style margin gutter (real bubble buttons and a caret
  spot glyph with accessible names, hover/focus sync in both directions) and the
  docked `role="complementary"` comment pane, which opens from a bubble or spot,
  marks the active thread, and closes on Escape without losing selection.

**Comments are one concept.** A page comment is always one anchored comment
model: a quoted range, a zero-width spot at the caret, or a legacy general
thread read through the same single thread stream and composer. There is no
separate Discussion section; `list_threads` and the docked pane expose all three
with the same resolve/reopen/reply path, and open-thread counts include spot
threads while excluding resolved ones. Each comment can be edited inline by its
author (the anchor stays; `edited_at` marks it), and the docked pane carries
`data-variant="docked"` to match the harness.

```bash
npx playwright test docs/qa/comment-thread-page-and-comment.spec.ts
```

Screenshots (captured after pressing "Simulate a concurrent edit", so they show
the merged state; the gutter and docked-pane surfaces are in sections 13–14 of
the same harness):

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/comment-thread-harness.html" docs/qa/comment-page-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/comment-thread-harness.html" docs/qa/comment-page-390.png
```

## Word-style comment cards in the margin

`comment-cards.spec.ts` drives the real app (a signed-in session + a page with
open threads) at 1440 and 390:

- 1440 — every open thread is a card in the right margin level with its first
  line; two threads on adjacent lines stack without overlapping; opening the
  docked comment pane keeps the cards; clicking a card activates it (accent
  shared with its anchor) and expands the whole thread; the one switch hides
  the whole gutter while the highlights stay.
- 390 — no room for cards: a small marker with a count sits beside the line and
  a tap opens the thread in the sheet.

```bash
PLAPP_SESSION_COOKIE=<session-id> \
PLAPP_PAGE_URL=/qa-workspace/projects/<pid>/pages/<pageId> \
npx playwright test docs/qa/comment-cards.spec.ts
```

Proof screenshots (`docs/qa/comment-cards-1440.png`, `comment-cards-pane-1440.png`):
three open threads, two on adjacent lines, at 1440 with the pane closed and
again with the comment pane docked open.

The live server's own path (a mark written into the shared Yjs document, and two
clients' marks merging across concurrent edits) is unit tested where it lives:

```bash
cd apps/live && pnpm exec vitest run tests/lib/comment-marks-in-document.test.ts
```

## Work item description comments (C5)

The same comment system on work item descriptions (detail page + peek), and one
feed entry per description thread in the work item activity.

Checked in the real app on the QA workspace (`QA-2` with one range thread):

- detail 1440 — margin card in the gutter, highlight on the quote, and one
  `description-thread-activity` entry in the feed with the quote chip and the
  root comment (replies not repeated);
- detail 390 — gutter falls back to the marker beside the line; tapping it
  opens the thread in the bottom sheet (`data-variant="sheet"`);
- peek (list → click `QA-2`) at 1440 and 390 — marker-only gutter and the sheet
  on tap; ordinary work item comments keep their old cards.

Unit coverage: `apps/api/plane/tests/contract/app/test_issue_description_comments_app.py`,
`apps/web/components/pages/editor/comment-threads/__tests__/provider-issue-kind.test.tsx`,
`apps/web/components/issues/issue-detail/issue-activity/__tests__/description-thread-entry.test.tsx`,
and the `markerOnly` / narrow-column cases in
`packages/editor/src/components/editors/__tests__/comment-gutter.test.tsx`.

## Data-block anchors (cards / rows / fields) and regenerate survival

`comment-thread-data-block.spec.ts` covers the three things only a rendered
surface can prove — anchored to a stable id (R3, T2, "R3 · Refused when"), the
per-section and per-block open-thread count badge, and the regenerate rule:

- **ids kept → anchors kept** — a regeneration that keeps the card id re-applies
  the highlight at that id; and
- **ids gone → orphaned** — a regeneration that drops the id removes the
  highlight and greys the thread with the note.

```bash
npx playwright test docs/qa/comment-thread-data-block.spec.ts
```

Screenshots (section 12 of the harness):

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/comment-thread-harness.html" docs/qa/comment-data-block-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/comment-thread-harness.html" docs/qa/comment-data-block-390.png
```

The id-based placement logic (client and server) and the regenerate-survival
helper are unit tested where they live:

```bash
cd apps/api && uv run pytest -m unit plane/tests/unit/utils/test_comment_mark_placement.py
cd apps/web && pnpm exec vitest run components/issues/issue-detail/comment-threads/wrap-quote.test.ts
```

## Copilot approve → resume flow

When the Copilot proposes a change, the card is the confirmation. Approving it
executes the actions, feeds their results back to the model, and continues the
same turn: the model streams a short final message with links to every item
created or changed. Rejecting tells the model so — with the note if one was
written — and it adjusts or stops once, never retrying the same action. Cards
stay in the thread with their state (Waiting, Approved, Rejected, Failed,
Expired), collapsed once resolved and expandable to see exactly what ran.

`copilot-approval-harness.html` mounts the panel states (approve → final
message with links, reject with a note → one reply, a partial failure named,
and a card left Waiting), driven by `copilot-approval.spec.ts`:

```bash
npx playwright test docs/qa/copilot-approval.spec.ts
```

Screenshots (the harness mirrors the real 420px panel):

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/copilot-approval-harness.html" docs/qa/copilot-approval-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/copilot-approval-harness.html" docs/qa/copilot-approval-390.png
```

The resume logic itself (reconstructing the tool-call history, attaching the
executed result, the rejection note, and not duplicating the continued assistant
message) is unit tested where it lives, and the card persistence has contract
tests:

```bash
cd apps/api && uv run pytest -m unit plane/tests/unit/utils/test_ai_copilot_stream.py
cd apps/api && uv run pytest -m contract plane/tests/contract/app/test_copilot_session_app.py
```

`stub_provider.py` streams SSE chunks (`stream: true`), so the resume endpoint
can be driven end to end against a real stack; a scripted entry may carry
`tool_calls` alongside `content`.

## Copilot screen context (what is on screen)

The Copilot now knows what is on screen, not just which project. Screens
register what they are showing through `useCopilotContext`, layered and most
specific first (text selection > selected rows > work item > page > module >
view > list > vault file/folder > templates > stickies > notifications >
project). The panel shows each live layer as a removable chip above the input,
a pin keeps one attached across navigation, and the exact payload is listed in
an admin-only "Debug: what the copilot sees" view. Navigating between messages
shows a "Now on: OWNIT-12" divider so the history stays readable.

`copilot-context-harness.html` mounts the panel states (the work-item screen, a
peek over a module, three selected rows, a selected paragraph, and navigation to
another item) and is driven by `copilot-context.spec.ts`:

```bash
npx playwright test docs/qa/copilot-context.spec.ts
```

Screenshots:

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/copilot-context-harness.html?screen=item&prefill=1" docs/qa/copilot-context-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/copilot-context-harness.html?screen=item" docs/qa/copilot-context-390.png
```

The registry, ordering, budget (least specific dropped first), pin/remove and
snapshot logic are unit tested where they live, and the server-side rendering of
the screen list into the system prompt (with the pronoun-resolution hint) too:

```bash
cd apps/web && pnpm exec vitest run store/copilot-context.store.test.ts components/copilot/__tests__/copilot-suggestions.test.ts
cd apps/api && uv run pytest -m unit plane/tests/unit/utils/test_ai_copilot_screen_context.py
```

## Copilot list screen context (collections + module progress)

Every screen that shows a collection now registers a `list` layer: how it is
laid out / grouped / ordered, the active filters in the form the `list` tool
accepts, the per-group counts, and the first rows in screen order. A board's
"how many are in backlog?" answers from context, and "list all of them" re-runs
the same query with one tool call. Modules also register their progress (done %,
items per state group); pages, views and the project carry richer summaries.

`copilot-context-harness.html` adds the board and module scenarios, driven by
`copilot-list-context.spec.ts`:

```bash
npx playwright test docs/qa/copilot-list-context.spec.ts
```

Screenshots:

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/copilot-context-harness.html?screen=board&prefill=1" docs/qa/copilot-list-context-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/copilot-context-harness.html?screen=board&prefill=1" docs/qa/copilot-list-context-390.png
```

The list-summary builders (filter flattening, per-group counts, screen order)
are unit tested where they live:

```bash
cd apps/web && pnpm exec vitest run store/copilot-list-summary.test.ts store/copilot-selection.store.test.ts
```

## Copilot window mode (floating window / docked panel)

The Copilot no longer blocks the page. It opens as a draggable, resizable
floating window or a docked side panel that pushes the page content aside, each
chosen per user with a "Window mode" setting (also in the panel header, synced
both ways). A draggable launcher (with an activity dot and a finish/approval
badge) opens it; minimising keeps the conversation. Position, size and the
launcher anchor are device-local; the mode and dock side live on the server so
they follow the user between devices. Under 820px it opens full screen.

`copilot-window-harness.html` mounts a faithful miniature of the window chrome
and is driven by `copilot-window.spec.ts`:

```bash
npx playwright test docs/qa/copilot-window.spec.ts
```

Screenshots (floating open, docked open, phone full screen):

```bash
# captured via the throwaway /tmp harness (see the spec), committed as:
#   copilot-window-1440.png, copilot-window-docked-1440.png, copilot-window-390.png
```

The per-user preference endpoint is contract-tested where it lives:

```bash
cd apps/api && uv run pytest -m contract plane/tests/contract/app/test_ai_providers_app.py -k copilot_settings
```

## Copilot step lines (what the panel says while it works)

Every tool call shows one line in the panel, and every write shows a card whose
line comes from the tool's `describe()`. A reviewer checks the narration on a
real turn: the lines must name a human object, fit one line, and carry no UUID,
no underscored tool name and no secret. The rule for authoring them, and the
contract each line holds to, is `apps/api/docs/copilot-tools.md`.

Ask the copilot three things and read the `step` events (the panel, or
`GET /api/workspaces/<slug>/ai/copilot/turns/<id>/events/`):

1. a document/OKR summarisation ("summarise the 2027 objectives"),
2. a cross-object question ("how do Key Results relate to OKRs?"),
3. a work-item lookup by identifier ("what is OWNIT-1 about?").

The registry gate that stops the regression is the enforcement, not a checklist:

```bash
cd apps/api && uv run pytest plane/tests/unit/utils/test_ai_copilot.py -k EveryToolHasAnActivityLine
```

## Vault housekeeping (move / reorder / rename / delete / trash)

Move, reorder, rename and delete for the vault, plus a 30-day trash. The
full-stack contract (batch move, "My order" persistence, name-clash resolution,
trash restore, id-based links, permission refusals) is backend-tested where it
lives:

```bash
cd apps/api && uv run pytest -m contract plane/tests/contract/app/test_project_vault_housekeeping_app.py
```

`vault-housekeeping-harness.html` mounts the interaction states (selection bar,
sort menu, drag-to-move drop targets, trash, inline rename) and is driven by
`vault-housekeeping.spec.ts`:

```bash
npx playwright test docs/qa/vault-housekeeping.spec.ts
```

Screenshots (captured with the CLI, committed):

```bash
npx --yes playwright@1.49.1 screenshot --viewport-size=1440,900 \
  "file://$PWD/docs/qa/vault-housekeeping-harness.html" docs/qa/vault-housekeeping-1440.png
npx --yes playwright@1.49.1 screenshot --viewport-size=390,844 \
  "file://$PWD/docs/qa/vault-housekeeping-harness.html" docs/qa/vault-housekeeping-390.png
```

## Vault layout, selection mode, reorder and the false-"moved" fix

The three-pane layout (tree / list / preview) no longer overlaps: each pane has
its own header row and a minimum width, the list drops the date then the size
column before the name, the tree folds into a rail below the minimums, and the
preview takes the full area on a phone. Selection is opt-in (no checkboxes by
default; enter via Select / right-click / ctrl+shift-click / long-press), "My
order" reorders with a drop line, and a file is never a move target (dropping a
file on a file is a no-op — no false "Moved" toast).

`vault-housekeeping-harness.html` mounts these states and `vault-housekeeping.spec.ts`
drives them, including an automated overlap check (the toolbar, preview header
and launcher bounding boxes must not intersect):

```bash
npx playwright test docs/qa/vault-housekeeping.spec.ts
```

Screenshots at every width (1900, 1440, 1280, 1024, 390):

```bash
for w in 1900 1440 1280 1024 390; do
  h=900; [ "$w" = "390" ] && h=844
  npx --yes playwright@1.49.1 screenshot --viewport-size=${w},${h} \
    "file://$PWD/docs/qa/vault-housekeeping-harness.html?preview=html" docs/qa/vault-housekeeping-${w}.png
done
```

## Vault: HTML preview links (the blob-URL bug) and the shared preview component

**What was actually broken (found in the real app, not a harness).** The preview
loaded the file from a `blob:` URL. Chromium will not navigate the fragment of a
`blob:` document, so clicking an in-document `#tab` link produced

```
Not allowed to load local resource: blob:http://localhost:3001/<uuid>#m-settings
```

the document's `hashchange` never fired, nothing switched, and the URL bar kept
the page's own `...&file=<id>`. A sandboxed frame also _throws_ on
`localStorage`/`sessionStorage`/`document.cookie`, so a single-file app that reads
storage on start died before binding a single handler.

**The fix**

- One shared component, `apps/web/components/vault/html-preview.tsx`, used by the
  side panel and by full screen (the only `<iframe>` in the app).
- The document loads from **its own served URL**,
  `…/vault/files/<id>/document/` on the API's origin — a real URL navigates its own
  fragment normally. Sandbox stays `allow-scripts allow-forms allow-popups
allow-popups-to-escape-sandbox`; never `allow-same-origin`, never
  `allow-top-navigation`; no `<base>` is injected.
- The endpoint (`ProjectVaultHtmlDocumentEndpoint`) serves the file as `text/html`
  with a strict CSP (`default-src 'none'`, `frame-ancestors` limited to the web
  app's origin) and prepends an **in-memory `localStorage`/`sessionStorage`
  stand-in** ahead of the document's own scripts, so documents that persist state
  keep working in a sandboxed frame.

**Tests (real app only — no stand-in harness)**

`docs/qa/vault-preview-real.spec.ts` signs in as the seeded QA user, uploads
`docs/qa/fixtures/ops-console.html` through the vault's own endpoints, then opens
it in the Vault's side panel and in full screen. It clicks a `#` tab link, a
script button and a form, and asserts the document changes each time and the
parent URL never moves.

```bash
# API on :8000, web on :3001, then:
PLAPP_PASSWORD=… npx playwright test docs/qa/vault-preview-real.spec.ts
```

Before/after of a tab switch inside the real preview (Notifications → Settings,
parent URL unchanged, `localStorage: visits = 1` from the shim):

- `docs/qa/vault-html-preview-before-<commit>.png`
- `docs/qa/vault-html-preview-after-<commit>.png`
- `docs/qa/vault-html-preview-tab-switch-<commit>.webm`

The server side (real `text/html`, the stand-in before the first script, no
`<base>`, the CSP and the permission gates) is contract-tested where it lives:

```bash
cd apps/api && uv run pytest -m contract plane/tests/contract/app/test_project_vault_document_app.py
```

## Which build is live

The commit is frozen into the web bundle at build time (`build-info-plugin.ts`
injects `__BUILD_COMMIT__`; `APP_COMMIT_SHA`/`GIT_COMMIT` override git). It is
shown in **Settings > About** (`/settings/about`) and in the help-menu version
footer, so "is the fix live?" is answered by the running app.

## Template generation (fill a document from a source)

Generation is a background job shown in a dedicated two-pane window, not a block
squeezed into the create dialog. The section list is on the left (top on a
phone), the selected section's draft on the right at document width, with a
pinned header (template · source · model · progress) and a pinned footer
(Stop / Accept). Starting returns at once and progress streams in over SSE, so a
slow model never holds a request open. Accept is one action for the whole run:
it merges the accepted sections into the document in a single write, never
replacing free text or a section the user typed in.

Entry points:

- **Create / edit work item** — the template toolbar's **Fill from document**.
- **Work item detail page** and **Page** — the **Fill from document** button.
- **Page editor** — the `ai-section` refresh icon → **Sections** → "or generate
  from a document".
- **Copilot** — the `create_document_from_template` / `fill_empty_sections` /
  `regenerate_template_section` tools start the same run and show an
  **Open review** link.

A run survives closing, minimising, reloading and navigation: the floating
indicator (bottom-left) keeps counting, and a tap reopens the same run. A
finished, unaccepted run shows **Ready to review** on the indicator and a
**Review / Dismiss** banner on the work item or Page.

The six Playwright specs that must keep passing (18 tests):

```bash
PLAPP_WEB_URL=http://localhost:3021 PLAPP_PROJECT_ID=<id> PLAPP_PAGE_ID=<id> \
PLAPP_API_PORT=8014 npx playwright test \
  docs/qa/page-open-lock.spec.ts \
  docs/qa/template-generation-accept.spec.ts \
  docs/qa/template-generation-window.spec.ts \
  docs/qa/template-generation-leave-return.spec.ts \
  docs/qa/template-generation-regenerate.spec.ts \
  docs/qa/template-generation-copilot-review.spec.ts
```

The manual, click-by-click test script for a phone (no terminal, no SQL) is
`docs/qa/template-generation-phone-test.md`. The original investigation report
(which ranked 17 problems) is `docs/qa/template-generation-investigation-REPORT.md`.

## AI actions on selected text (suggestions from the selection and its document)

Selecting text in a work item description, a page or a comment now offers one **AI**
button (and one "AI" row in the right-click menu) that opens a dropdown: an ask box,
3–5 actions written for this selection, and a collapsed "More" with the old fixed
actions. The two instant rows come from rules; the inferred ones stream in 400 ms
after the selection is still. See DECISIONS.md for the design.

Setup, once (the stack this README describes):

```bash
# the stub model, scripted for this spec (table cells, code, an open marker, a page sentence)
python3 docs/qa/stub_provider.py --port 9099 --script docs/qa/selection-suggestions-script.json
# the QA seed, then the documents/pages/work item the spec selects in
cd apps/api && uv run python manage.py seed_vault_local && uv run python manage.py seed_selection_qa
```

The QA user's provider must point at the stub (`base_url` `http://127.0.0.1:9099/v1`,
model `stub-model`, task `suggestions`). `seed_selection_qa` is idempotent and resets
the two documents and the work item's description to the fixtures, so a run after an
Edit or Check test starts from the same text (the live server keeps a page's
collaborative binary: restart it before re-running, or the row reset wins only on a
fresh load).

```bash
PLAPP_PASSWORD=… npx playwright test docs/qa/selection-suggestions.spec.ts
```

What it proves, one test per requirement: a table cell's suggestions name its row and
column; code gets a code-specific action; a selection inside an open marker gets one
that answers it; an Edit shows a before/after with Accept and Discard, and Discard
leaves the text; a Check changes nothing; the dropdown opens in under 100 ms with the
two instant rows after 400 ms of stillness, and reopening the same selection sends no
new request; a phone gets the same button and a bottom sheet.

Screenshots: `selection-ai-table-cell-{1440,390}.png`, `selection-ai-code-1440.png`,
`selection-ai-open-marker-1440.png`, `selection-ai-edit-review-{1440,390}.png`,
`selection-ai-sheet-390.png`.

Unit and contract tests where the code lives:

```bash
cd apps/api && uv run pytest -m unit plane/tests/unit/utils/test_ai_selection_suggestions.py
cd apps/api && uv run pytest -m contract plane/tests/contract/app/test_copilot_selection_suggestions_app.py
cd packages/editor && npx vitest run src/helpers/__tests__ src/components/menus/__tests__
cd apps/web && npx vitest run components/copilot/__tests__
```

Two development-only notes, in `apps/web/vite.config.ts`: `.env.local` is read after
`.env`, and `/api` + `/auth` are proxied to the local API so the session cookie belongs
to the page's own origin (as it does behind the deployment's proxy) — a dev server
talking to `:8000` cross-origin could not hold a session for the streaming calls.

## The selection surfaces on top (bar, AI dropdown, and what they must not hide)

The selection bar and the AI dropdown used to be children of the editor's container, so a
table cell, a card or the editor's own scroll box clipped them: only a sliver showed under
the toolbar. They are now portalled to `document.body` at one named layer
(`packages/editor/src/components/menus/bubble-menu/floating-surface.tsx`, `LAYER`): above
the editor, tables, sticky headers, side menus and the docked Copilot, below modals and
toasts. Positioning is floating-ui against the selection itself (flip, shift with an 8 px
margin, re-run on scroll and resize), and a selection that scrolls a screenful away drops
its bar. The AI dropdown is its own portal, mounted beside the bar (so a phone, whose
editor draws no bar, can still open it); the phone reaches it from a fixed entry button
portalled on its own, and the phone's dropdown is a bottom sheet on the modal layer. A
desktop has no such floating button.

A toolbar button now declares the bar on and off **once per change** — not once per
transaction. `addActiveDropbarExtension` dispatches a transaction, and a selection bar that
re-declared itself on every editor update re-entered the suggestion plugins' `apply` without
end ("Maximum call stack size exceeded" in `findSuggestionMatch`), breaking any document
containing a paragraph.

```bash
PLAPP_PASSWORD=… npx playwright test docs/qa/selection-ai-layers.spec.ts
```

It checks, at 1440 and 390, that `document.elementFromPoint` at the centre and four corners
of the dropdown (and of the bar) lands inside the surface: in the first, middle and last
column of the Requests table, in a paragraph and a code block, in the `/browse/QA-1` work
item, in a comment composer, in a Page body (also after scrolling it), in the create
modal's description editor, and with the Copilot docked. Screenshots:
`docs/qa/screenshots/selection-ai-layers/selection-ai-layers-{table,page,peek,comment,modal,copilot}-{1440,390}.png`
(the phone has no docked Copilot: it opens the panel full screen).

Already portalled and on a layer, left as they were: the `@` and `/` suggestion menus
(`fixed z-[100]`, appended to the body by `updateFloatingUIFloaterPosition`), Base UI's
menus and popovers opened from the bar (`z-50`), the comment-thread popover and panel
(`z-30/40/50`), and the template picker (a Propel dialog, `z-50`: above the bar at
`z-[55]` only while it is a bare popover; a modal's own layer is `LAYER.modal`).

The seed no longer builds the work item's description from headings: a heading the editor
parses starts the suggestion plugin's own recursion (same stack as above, but from the
initial document), unrelated to the selection menu. The QA description uses paragraphs and
tables instead.

## Copilot real streaming (token by token) and the live Thinking block

`copilot-streaming.spec.ts` proves both in the running app: the answer's text
grows across **at least five separate animation frames** while a turn streams,
and the thinking block appears while the turn works, collapses to
"Thought for Ns", reopens on click, and never leaks its tags into the answer.

Prereqs: the API (`:8000`) and web (`:3001`) are running, with a Copilot
provider that streams. `docs/qa/stub_provider.py` imitates a token-by-token
model when every chunk is spaced out:

```bash
STUB_CHUNK_DELAY=0.12 python3 docs/qa/stub_provider.py --port 9099 --script docs/qa/selection-suggestions-script.json
PLAPP_SESSION=<session-id> npx --yes playwright@1.49.1 test docs/qa/copilot-streaming.spec.ts
```

`recordings/copilot-live-thinking-streaming.webm` is one turn recorded from that
run: the thinking block streams in the model's own words, then the answer grows
token by token beneath it.

## Hard cases and the full comments run (C8)

`comment-threads-hard.spec.ts` drives the real app on a freshly created page
(three paragraphs, so no stale marks) at 1440 and 390:

- **full run** — a range thread and a spot thread are created, then replied to,
  edited, resolved, reopened, and jumped to from the docked pane; the window is
  resized narrower and back and the Copilot is opened and closed while every
  card stays inside the right margin (never over the text column) and no two
  cards overlap; a reload leaves every card at the same place;
- **orphan** — deleting the quoted text leaves the thread in the pane only,
  `data-orphaned="true"`, with "The text this referred to was changed.";
- **keyboard** — `Mod+Alt+M` comments on the selection (range) or caret (spot),
  `Alt+Down` / `Alt+Up` move to the next/previous thread, `Escape` collapses the
  expanded card and closes the pane;
- **390** — the anchor is a marker with an accessible name that opens the
  thread sheet, still clear of the body text.

```bash
PLAPP_WEB_URL=http://localhost:3001 npx playwright test docs/qa/comment-threads-hard.spec.ts
```

`docs/qa/comment-threads-proof.txt` is the text rendering of a Page with three
threads in the margin.

Unit coverage for the same rules: `provider-orphans.test.tsx` (re-place from the
quote / spot context, orphan otherwise), `test_comment_mark_placement.py` and
`test_page_comment_spots_app.py` (a spot with no matching context is unplaced,
never at the end), `test_page_comment_commenter_app.py` (a guest who may comment
can create, reply and resolve, and change nothing else), and the
`comment-mark-doc` / live `comment-marks-in-document` spot-fallback cases.
