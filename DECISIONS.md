# Decisions (feat/ai-copilot, templates + copilot brief)

Every choice made without the owner is recorded here, newest first.

## The selection surfaces live on one layer, portalled out of the document

The selection bar and the AI dropdown were children of the editor's container, so a table
cell, a card or the editor's scroll box clipped them and drew them under the text. They now
render into `document.body` (`floating-surface.tsx`: `FloatingSurface`, `FloatingSheet`,
`useFloatingSurface`) at one named scale — `editorFloat` 55, `editorPopover` 56, `modal` 60,
`toast` 70 — above tables, sticky headers, side menus and the docked Copilot, below modals
and toasts. No surface uses a bare z-index.

- **Anchored to the selection, not to the editor.** The reference is the selection's own
  rectangle read fresh on every compute, so the bar follows the text through scroll and
  resize, flips when the room runs out, and shifts (cross-axis included) to stay 8 px inside
  the window. Text a screenful away drops the bar; text just past an edge keeps it.
- **The button and the dropdown are separate surfaces.** The bar holds the button
  (`SelectionAIMenu`); the dropdown (`SelectionAIPopover`) is its own portal, mounted
  _beside_ the bar rather than inside it, because the bar is `null` while no selection is
  near the window and on a phone it never draws. A phone reaches the same menu from a fixed
  entry (`SelectionAIFloatingEntry`), above the bottom edge; a desktop has no such entry —
  the bar is always there. On a phone the dropdown is a bottom sheet on the modal layer.
- **The bar is declared once per change.** `addActiveDropbarExtension` /
  `removeActiveDropbarExtension` dispatch a transaction. Declaring on every editor `update`
  re-entered the suggestion plugins' `apply` on each transaction without end — "Maximum call
  stack size exceeded" in `findSuggestionMatch`, which broke documents with a paragraph.
  `declareBar` now tracks the last answer itself.
- **The `@` and `/` menus, Base UI menus, the comment popover and the template dialog were
  already portalled and layered** (`fixed z-[100]` appended to the body, `z-50`); only the
  bar, its dropdown and the AI entry moved. The template picker is a Propel dialog below
  `LAYER.modal` only while it is a bare popover — as a modal it must sit above the bar, and
  does.

## AI actions on a selection — one button, suggestions inferred from the document

Selecting text showed eight identical sparkle buttons doing a fixed list (shorten,
translate, …), the same everywhere and rarely what anyone wanted. It is now one
**AI** button that opens a dropdown: a text box, three to five actions written for
_this_ selection, and a collapsed "More" with the old fixed actions.

- **One entry point, two gestures.** The selection bar's single AI button and the
  right-click menu's single "AI" row open the same dropdown. The row cannot anchor a
  menu to the selection it was opened on, so it raises a counter
  (`selectionActions.aiSelectRequests`) that the editor watches; the editor opens its
  own dropdown on the live selection. A host that has one therefore has the other.
- **The dropdown is the editor's, the facts are the app's.** The editor owns the
  trigger, the timing, the cache and the rendering; the app supplies what it alone
  knows through `aiHandler.selectionAI` (`useSelectionAI`): the document's type,
  title and state, the endpoint, and what each kind does.
  - `edit` streams through the app's review dialog (before/after, Accept, Discard,
    Try again), never applied by itself.
  - `answer` and `check` open the Copilot with the selection as its text context and
    the question already written; the check prompt asks for a comparison and says
    "Do not change anything".
  - `do` asks the Copilot to propose the action on an approval card. On a work item
    and a page the prompt asks for the comment's text, because those surfaces already
    turn a comment into an anchored one.
- **What the model is told is read from the rendered document**
  (`packages/editor/src/helpers/selection-context.ts`): the text's kind (prose, code,
  list, table cell, test name, task row), the paragraph or the table row and its
  column header, the templated section's heading and key, the data block's kind, the
  card and field, the document's outline, open markers and flags in the block, open
  comment threads on the selection, and a one-line description of the selection's
  shape. It is sent as fenced `<context>` data, so text that reads like an
  instruction is never treated as one.
- **Instant, then inferred.** Two rows are chosen by rule from the kind and the
  place the selection sits (a table cell's rows/columns by name, a code block's
  guards, a task row's blocker). When a selection has been _still for 400 ms_ — before
  anyone opens the dropdown — the request goes out and its rows stream in behind a
  skeleton. Opening renders the known rows in one paint; a reopen on the same
  selection takes the cache, and a selection that keeps moving is never sent.
- **The cache is by selection, not document version.** The prompt depends on the
  selection and the document's title, not on the rest of the document, so an edit
  elsewhere does not invalidate a list (the brief's "reopen is instant" needs that).
- **A fast task.** `suggestions` is a provider task key, so a small quick model can be
  pinned to it in Account settings → AI providers without touching the chat's model.
  A selection longer than 2,000 characters (a slip of the mouse over the document) is
  not inferred at all: the instant rows answer it.
- **Never empty, never an error.** A missing provider, a spent budget or a model
  failure leaves the instant rows and the text box. A transient failure falls back to
  the last list this device saw for the same selection.
- **Four quality rules live in the prompt**: only what can be done with what is on the
  page; at least one edit and one non-edit; no near-duplicates; use the document's
  structure (and resolve an open marker when the selection is inside one). The server
  enforces the shape it can (six-word labels, de-duplication) and merges the rule-built
  rows in as the safety net.
- **Light learning, no text.** A pick is recorded once, per person and workspace: the
  kind, the text kind and the template section's key — never the selection or the
  label. The device also remembers (per document title) which kind was picked for a
  selection, so the same selection offers it first next time.
- **Keyboard and phone.** Cmd/Ctrl+J opens the dropdown on the current selection;
  arrows move, Enter picks, Esc closes. Under 640px it is a bottom sheet.
- **A setting turns inference off** (`selection_suggestions_enabled`, per person,
  default on): the text box and "More" stay, and nothing is sent to a model.
- **Block targets.** A whole-cell or whole-card selection gives the bubble menu nothing to
  anchor a bar to, so the toolbar's AI button is not drawn for those. The dropdown is still
  reachable from the right-click menu's AI row and Cmd/Ctrl+J; text _inside_ a cell or card
  is a normal selection and keeps the bar.
- **A page body that is not a document is reported, not drawn.** During this work a
  broken page body (a serialized payload saved by mistake) reached the editor as a
  paragraph of source text, and an accepted edit saved it back. A body whose HTML is
  JSON that is not an editor document now replaces the editor with a message; the body
  is left exactly as it was.

Verification: `docs/qa/selection-suggestions.spec.ts` (real app, stub model) — table
cell, code, open marker, edit review, check, open <100 ms + 400 ms stillness + reopen
without a new ask, phone sheet — 7 passed, screenshots `docs/qa/selection-ai-*-{1440,390}.png`.
Unit/contract: `apps/api/plane/tests/unit/utils/test_ai_selection_suggestions.py`,
`apps/api/plane/tests/contract/app/test_copilot_selection_suggestions_app.py`,
`packages/editor/src/helpers/__tests__/selection-{suggestions,context}.test.ts`,
`packages/editor/src/components/menus/__tests__/selection-ai-dropdown.test.tsx`,
`apps/web/components/copilot/__tests__/selection-{ai,prompts}.test.*`.

## "Ask copilot" on every writing surface — one hook, two entry points

The editor's selection bubble menu draws Comment + Ask copilot only when the
host passes those hooks, so a surface that wired the right-click menu's copilot
row and not the bar's button looked correct in the menu and empty on selection.

- **`useWritingSelectionActions` now returns both.** The right-click row
  (`askCopilotMenuItem`, captured from the right-clicked text) and the bar's
  button (`onAskCopilot`, handed the selection by the editor) come from one hook
  and capture the selection into the copilot's context; a surface can no longer
  carry one without the other.
- **Surfaces with comment threads get the button separately.**
  `useAskCopilotSelectionAction` (`ask-copilot-selection.ts`) exposes just the
  bar's button, honouring the same `inlineEntries` switch. A work item's
  description, a page body and a comment card spread the thread's actions and
  then this one, instead of spreading the whole hook twice.
- **The gap was plumbing, not rendering.** Wired into the composers that
  previously omitted it: the work item activity composer, both thread-panel
  reply composers, the new-work-item modal's and the intake modal's description,
  and comment cards (bar and right-click) via `CommentCreate`'s new
  `selectionActions` prop.
- **`onCommentSelection` stays thread-only.** A surface without an anchor has
  nowhere to quote a selection, so only the document-backed composers spread the
  thread's Comment action in. Offering it in an intake form or a new-item draft
  would quote text into a comment that does not exist yet.

Verification: `apps/web/components/copilot/__tests__/ask-copilot-entry-points.test.tsx`
(`useAskCopilotSelectionAction`: opens on the handed selection, disappears when
inline entries are off); `tsc --noEmit` in `apps/web` and the copilot,
comments and issue-detail suites (236 tests) pass.

## Bulk assign/labels — the through-model, not `M2M.set` (Copilot, DocOps 8)

`update_work_items` (and the single `update_work_item`) assigned and labelled by
calling `issue.assignees.set(...)` / `issue.labels.set(...)`. Those M2Ms use the
`IssueAssignee` / `IssueLabel` through models, whose `project`/`workspace`
columns are NOT NULL — the `.set()` shortcut writes only `issue_id` and the FK
id, so the first bulk assign/label raised `IntegrityError: null value in column
"project_id"`. "Assign everything in module A to Bob" therefore did not work at
all, even though the scope itself resolved.

- **Create the rows explicitly**, matching `apps/api/plane/app/serializers/issue.py`:
  `_set_issue_assignees` / `_set_issue_labels` (`ai_copilot.py`) delete the
  existing rows and `bulk_create` new `IssueAssignee`/`IssueLabel` rows with
  `project_id`, `workspace_id`, `created_by_id` and `updated_by_id`, plus
  `ignore_conflicts=True` (a retry is a no-op). Both the single and bulk update
  paths route through them.
- The scope (card 6) already reached `update_work_items`, so this was the only
  thing standing between "scope alone drives the change" and a working card.

Verification: `test_copilot_work_item_actions_app.py` — `TestSingleEdit`
(assign one), and `TestBulkScope`'s assign-a-module and label+date tests.

## Mass-tool scope — "everything in module A / state X / saved view Y" (Copilot)

The bulk write tools (`update_work_items`, `add_work_items_to_module`,
`remove_work_items_from_module`) no longer force the model to hand-paginate a
`list` result to collect ids. Each takes an optional `scope` object alongside the
existing `identifiers` array; the scope is resolved server-side to a concrete id
list, and the approval card names the matches with a count.

- **The resolver reuses the existing filter engine.** `_resolve_scope`
  (`apps/api/plane/utils/ai_copilot.py`) builds an `Issue` queryset and feeds it
  through `apply_issue_filters` (`copilot_registry.py`) — the same flat filter
  form the list layer captures. A saved view by id/name is a shortcut for its
  stored `.filters` (legacy flat form). `_view_filter_payload` translates the
  semantic `*_ids` names (`module_ids`, `state_ids`, …) that `create_view`
  already accepts, so a scope can use either shape, plus a `query` free-text.
- **`apply_issue_filters`' module branch was wrong and is fixed.** It filtered
  `Issue.modules__overlap` (a column that does not exist on `Issue`). It now
  filters the `ModuleIssue` through-model (`issue_module__module_id__in` /
  `issue_module__module__name__in`, excluding soft-deleted rows), matching
  `IssueFilterSet.filter_module_id_in`, and accepts module UUIDs or names.
- **Scoped to the caller's project.** `_resolve_scope` resolves the project
  through `_resolve_project` first, so a scope can only ever name items the
  acting user could already see. Scope ids are prepended to explicit
  identifiers and de-duplicated by resolved id, so a merged target set updates
  each work item once.
- **The card shows count + names.** `describe_action` resolves the scope and
  formats `Update 12 work items (priority) (CAP-1, CAP-4, …)` — the first few
  identifiers, ellipsised past eight, mirroring `vault_delete`'s file preview.

Verification: `apps/api/plane/tests/contract/app/test_copilot_work_item_actions_app.py`
(`TestBulkScope`) and `test_copilot_entity_tools_app.py` cover module, state and
saved-view scopes, scope+identifier merging, an unresolvable scope, and the
count+names card.

## Multiple quotes into one comment — several highlights, one composer (Task 8)

The pending quote was a single object, so selecting a second passage replaced the
first. It is now a list: every selection becomes its own `<mark>` (its own
thread id) and its own chip in the composer, each chip closed on its own, and
posting writes **one comment carrying several anchors**.

- **One anchor table row per quote, many per comment.** `IssueCommentAnchor.comment`
  is now a `ForeignKey` (`related_name="anchors"`, migration `0149`) instead of a
  `OneToOneField`. A _thread_ stays "anchors that share a `thread_id`", so a
  multi-quote comment participates in several threads at once; each thread keeps
  its own quoted text, target and resolved state on its anchor row. Resolve/reopen
  is unchanged — it already updates every anchor of a single `thread_id`.
- **The write shape is `anchors` (a list), not `anchor`.** The comment-create view
  accepts an `anchors` list and still accepts the old single `anchor` for replies,
  which reuse one thread id. The read serializer returns `anchors` (many). The
  frontend `TIssueComment.anchors` / `TCreateCommentData.anchors` mirror it.
- **Selection is additive and cancellable per quote.** `startCommentOnQuote`
  appends with a fresh thread id and applies the mark immediately; `removePendingQuote`
  drops one quote and its not-yet-committed mark; `clearPendingQuotes` drops them
  all. The composer renders one `QuoteChip` per pending quote, each with its own
  close button.
- **Thread grouping reads across anchors.** `getThreads`/`getCommentsForThread`/
  resolution now scan `comment.anchors` for the anchor naming a thread, so a
  comment anchored in two places lists under both and each highlights separately.
- **Pages match, with extra anchors held as JSON.** A page comment's first anchor
  stays in the flat columns (single-anchor fast path and the existing resolve
  filter); any further anchors live in a new `PageComment.extra_anchors` JSON list
  (migration `0149`). The page serializer returns `anchors`; page resolve
  updates the matching anchor, flat or JSON.
- **The page composer opens on the quote.** A page has no always-on comment box
  (its comments live in the side panel), so `startCommentOnQuote` opens the panel
  and the panel shows the same chip-per-quote `CommentCreate` above the thread
  list when quotes are pending.

## Comment anchors on data blocks — by id, counted, and regenerate-stable (Task 7)

Anchors can now point at a templated data block by its **stable id** — a card
(`R3`), a table row (`T2`), or one field of a card (`R3 · Refused when`) — and
the quote chip shows the id next to the text.

- **Ids become attributes, not text.** The template renderer
  (`template_blocks.py`) and the editor fallback (`dataBlockToHtml`) emit
  `data-card-id` / `data-row-id` / `data-field-key` on the heading / row / field;
  the sanitizer allows the three and a round-trip test guards them. The live
  node views (`cards.tsx`, `data-table.tsx`) carry the same attributes so a
  selection can resolve to a target.
- **The anchor stores a `target`, not just a quote.** `IssueCommentAnchor.target`
  (JSONField, migration 0147) holds `{kind: card|row|field, id, fieldKey?}`. An
  id-anchored thread is placed by id — `comment_marks.py` (server) and
  `wrap-quote.ts` (client) share the rule "locate the element, wrap its text" —
  and a missing id leaves the target unplaced instead of guessing.
- **Regenerate survival is by id, not by text.** A regeneration replaces a
  section's body wholesale, dropping marks. `reapplyTargetMarks` walks the old
  body's marks, and for each one whose target id still exists in the new body it
  re-applies the mark at that id; an id the model dropped is left unmapped, and
  the thread's orphan check (`targetPresent`) reports it. So "ids kept → anchors
  kept, ids gone → orphaned" is a determinate outcome, not a text match.
- **Count badges read the rendered document.** `getCommentThreadLocations` walks
  `editor.view.dom` once and maps each thread to its enclosing
  `data-section-id` / `data-block-id`; the provider derives open counts per
  section and per block. The section header and the cards/table block header show
  a count chip; the thread panel opens from it.

Verification: `docs/qa/comment-thread-data-block.spec.ts` drives section 12 of
the harness at 1440 and 390 (id badge, count badges, and both regenerate
outcomes), with screenshots `comment-data-block-1440.png` / `-390.png`. Unit
tests cover server and client id placement and `reapplyTargetMarks`.

## Comment threads — pages, and comments on comments (Task 6)

The same anchoring flow, on the two surfaces that did not have it: a
collaborative Page, and the text of an existing comment.

- **A page's mark is written into the Yjs document, not the HTML mirror.** The
  page body belongs to the live server; `Page.description_html` is only a copy it
  rewrites on every save, so a `<mark>` inserted into that copy by the API is
  gone moments later. The client therefore sends a stateless message
  (`page_comment_mark`) over the collaboration socket it already has, the live
  server applies the range to the shared document, and Yjs converges it to every
  editor. That is also what makes two people anchoring at once safe: their marks
  are ordinary Yjs changes and merge, and an edit typed inside a quote does not
  drop it.
- **One placement rule, three runtimes.** `findQuotedRange`/`overlapsForTarget`
  live in `@plane/utils`; the API applies them to parsed HTML, the editor and
  the live server apply `applyCommentMarkTargets` to a ProseMirror document.
  Text already inside a mark is never wrapped again (so a retried request is
  harmless) and a range that is not there is reported, never guessed.
- **The server keeps a mark hook for bodies nobody is editing.** The page
  `comment-marks` endpoint (ranges only, never a whole document) still exists and
  is the fallback for a page whose collaboration socket is not open. It writes
  the HTML mirror only; the Yjs path is the real one.
- **The comment composer no longer needs work-item operations.** `CommentCreate`
  takes optional `activityOperations`: a page's composer is handed its own
  submit path, so asking it for work-item comment operations was a false
  dependency. Uploads stay unavailable where they were unavailable.
- **A comment's own text can be anchored.** The lite editor gained the same
  `selectionActions` bubble menu the rich and document editors have (rendered
  only when a caller supplies actions), and `CommentThreadClickHandler` is now
  shared. A selection inside a comment starts a new comment quoting that
  comment's text; the API already kept `mark` tags in comment bodies.
- **Page comments are their own store.** `PageCommentStore` (in
  `apps/web/store/page-comments`) holds one page's comments; the route mounts it
  next to `PageCommentThreadsProvider` so switching pages starts clean. Thread
  state (resolve/reopen) is thread-level, written to every comment sharing the
  thread id, matching work items.
- **Deleting a comment is allowed to its author, the page owner, or a project
  admin** (`DELETE …/pages/<id>/comments/<id>/`).

Verification: `docs/qa/comment-thread-page-and-comment.spec.ts` drives the two
new surfaces in the QA harness at 1440 and 390 (both anchors present while the
body is edited; a comment's mark opens its thread, including on touch), with
screenshots `docs/qa/comment-page-1440.png` and `comment-page-390.png`. The live
server's document path is unit tested in `apps/live/tests/lib/comment-marks-in-document.test.ts`,
including two clients' marks merging across concurrent edits.

## Comment threads — work item descriptions (C5)

The page comment system (anchored ranges and spots, replies, resolve/reopen,
margin cards / markers) now also covers work item descriptions, in the detail
page and in the peek overview.

- **One comment model, two targets.** `PageComment` keeps its name but gains a
  nullable `issue` FK and a nullable `page` FK with a check constraint: exactly
  one of the two is set. `PageCommentAnchor` is unchanged (keyed by comment),
  and the per-target `thread_id` uniqueness check becomes per page or per issue
  (`thread_id` still unique inside one target).
- **Same view code, target kind switch.** `PageCommentViewSet` is now a thin
  subclass of `_TargetCommentViewMixin`; `IssueDescriptionCommentViewSet`
  mounts the same actions under
  `/api/workspaces/<slug>/projects/<pid>/issues/<issue_id>/description-comments/`
  (plus `/<pk>/`, `.../threads/<thread_id>/`, `.../threads/<thread_id>/<action>/`).
  Access: `issue_in_project` plus `issue_hidden_from_guest` (guests get 404 on
  hidden or cross-project issues); `can_modify` is the actor or a project ADMIN
  (pages also allow the page owner). Notifications for the issue kind are a
  no-op here — C6 owns them.
- **Marks on the description reuse the existing issue description mark
  endpoint.** A work item description is not collaborative: after
  `createComment`, the provider calls `IssueCommentService.placeDescriptionCommentMarks`
  (`PATCH .../issues/<id>/comment-marks/` with the `marks` shape) instead of the
  page's Yjs `page_comment_mark` request; an unplaced thread id warns like a
  page orphan.
- **Frontend: the same provider with `kind` and `compact`.** `PageCommentStore(kind)`
  and `PageCommentThreadsProvider` take `kind: "page" | "issue"`; the issue
  detail wraps its layout in the provider (docked panel is a flex sibling of the
  content) and the peek wraps its content with `compact` — the peek always asks
  for markers (`markerOnlyGutter`) and a bottom sheet (`isSheet`). `CommentGutter`
  gained `markerOnly`; the gutter also measures "room for cards" in viewport
  coordinates now, because a description's `.editor-container` sits inside a
  narrower page column than the window (at 390 this previously picked cards and
  clipped them; it now falls back to the marker and opens the sheet).
- **One feed entry per description thread.** The work item activity feed merges
  `DescriptionThreadEntry` (one per thread, from the provider's `getThreads()`,
  sorted by the root comment's server `created_at`) with the ordinary activity:
  it shows the root comment, a clickable `QuoteChip` that calls `revealThread`
  (opens the thread and scrolls to the anchor), and a reply count; replies are
  not repeated as feed entries. Ordinary work item comments are untouched and
  the COMMENT filter includes these entries.

Verification: real app (`localhost:3001`, session on the QA workspace, issue
`QA-2` with one real range thread): detail 1440 shows the margin card, 390
shows the marker and the bottom sheet (`data-variant="sheet"`); the peek view
(list → click row) shows the marker at 1440 and 390 and the sheet on click;
the activity feed shows the thread once with its quote and root comment. Unit
tests: API `test_issue_description_comments_app.py`, web
`provider-issue-kind.test.tsx` + `description-thread-entry.test.tsx`, editor
gutter `markerOnly` and narrow-column cases.

## Comment threads — notifications and unread (C6)

The four comment triggers notify in-app only, and unread state is derived from
those notifications rather than a new per-thread table.

- **In-app only, no email.** Comment notifications (`page_comment`,
  `page_comment_mention`, `page_comment_resolved`) call `build_page_notifications`
  with `email_flag=None`, so no `EmailNotificationLog` row is ever written. Body
  mentions (`page_mention`) are unchanged and still email.
- **Four triggers.** A new thread notifies the page owner **and its followers**
  (`UserFavorite` with `entity_type="page"`); a reply notifies the other thread
  participants; a mention notifies the mentioned user; resolving a thread notifies
  its participants (not the resolver). The actor is never notified about their own
  comment. Each notification carries the thread's `quoted_text` as `snippet` and
  the `thread_id`, so the inbox links to the thread (`?thread=<id>`).
- **Resolve is its own task.** `page_comment_resolved_notifications` fires from
  `_thread_resolve` (resolve only, not reopen) with kind `page_comment_resolved`.
- **Unread is derived from notifications, not a new table.** A thread is unread
  when the current user has an unread `page` notification whose `data.thread_id`
  matches. `GET …/pages/<id>/comments/unread/` returns the unread thread ids and
  count; `POST` marks one thread (or the whole page) read. The provider seeds
  `unreadThreadIds` from it and clears a thread (marking it read) when it is
  opened or revealed.
- **Badge count.** The Comments button shows an unread badge (the unread thread
  count), and the pages list shows a per-page unread badge via
  `usePageUnreadCount` (SWR over the unread endpoint). The existing open-thread
  count is unchanged.
- **Issue descriptions stay out of scope.** The card's "document" is a page; the
  issue-description comment `notify()` remains a no-op (C5 deferred it, and the
  work item already has its own comment notification system).

Verification: `test_page_notifications.py` covers each trigger (mention, new
thread → owner + follower, reply → participants, resolve → participants, no
email, quote carried) and the unread endpoint (list, count, mark-read, receiver
scope). Web: `panel.test.tsx` covers the unread dot and the Comments-button
badge; `item.test.tsx` covers the resolved action line.

## Comment threads — replies, resolve/reopen, filters, orphans (Task 4)

Task 4 of the anchoring cards, on top of Task 3's text-selection → anchored-comment
flow. Decisions made here:

- **A thread is the set of comments whose anchors share a `thread_id`.** The first
  comment opens it; replies reuse the same id. `IssueCommentAnchor.thread_id` is
  therefore no longer `unique=True` — it is indexed instead, and the server-side
  `IntegrityError` for "thread id already in use" is gone (replies create one anchor
  each). Replies in the panel reuse the existing `CommentCreate` composer with the
  root's quote; the existing `parent` self-FK was left untouched because anchors
  already group a thread deterministically.
- **Resolve/reopen is thread-level and lives on the anchor**, not the comment or
  the description mark. New `resolved_at`/`resolved_by` fields are written to every
  anchor of a thread at once (migration `0145`), so any comment in the thread
  reports the same state with no root lookup. The description stays untouched on
  resolve — the client drops the highlight by adding a `comment-thread-resolved`
  class, which the editor styles with a transparent background. An explicit
  `POST …/comment-threads/<thread_id>/resolve|reopen/` endpoint applies it
  (`allow_permission` ADMIN/MEMBER/GUEST, same as commenting). A reply posted after
  resolve inherits the resolve state so a late reply never silently reopens.
- **Thread list lives in the same panel** (Task 3's side panel / bottom sheet). It
  shows only the thread list when no thread is active (`openThreads`), with tabs
  selected by the `all` / `open` / `mine` / `resolved` filters.
- **Notification carries the quote.** The comment activity's `issue_activity` data
  now includes `quoted_text` and `comment_thread` (from the anchor of the comment),
  so the existing notification system can render the quoted range the reply is about.
  No new notification type — it rides the existing comment-activity notification.
- **Orphans: try to re-find, then keep greyed with a note.** A thread whose mark was
  lost but whose `quoted_text` still matches the description is not orphaned (the
  quote can be re-found and re-highlighted). One whose text was changed/deleted is
  orphaned: it stays in the thread list, greyed, with the note "the text this
  referred to was changed" and the highlight unavailable. Detection uses a pure
  `quotedTextPresent` helper (visible-text match over the editor/`description_html`),
  unit-tested alongside `wrapQuotedRange`.
- All i18n `issue.comments.thread.*` additions are translated across all 21 locales
  via the `translate` skill; `sync:check` is green.

## Comment threads — select → floating bar → anchored comment (text-selection quotes)

Task 3 of the work-item anchoring cards. The text-selection → anchored-comment UX
builds on task 2's groundwork (the `IssueCommentAnchor` model, `comment-marks`
endpoint, and the `CommentMark` TipTap mark). New decisions made here:

- **Highlight mark is `<mark data-comment-thread-id="…">`**. The client generates the
  thread id (`crypto.randomUUID`) so the comment anchor and the description mark share
  one id. The range is highlighted immediately when Comment is clicked (the mark is
  applied to the live selection, tagged to skip the debounced body save), and the
  submit path then persists that mark through the `comment-marks` endpoint.
- **Quote is wrapped in the HTML by text**, not by editor selection positions: the
  immediate highlight is a live editor mark, but the submit path still re-finds the
  quoted range in the current `description_html` (prefix/suffix disambiguate repeats)
  when the mark was not applied up front (e.g. a structural data-block target, where
  the whole card/row/field is highlighted on submit) and wraps each overlapping text
  run in its own `<mark>`. This never changes document text, so the server-side
  `comment-marks` endpoint (which rejects content changes) accepts it. Pure helper in
  `apps/web/.../comment-threads/wrap-quote.ts`, unit-tested.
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

## Vault HTML preview: a `blob:` frame cannot navigate its own fragment

**Decision:** the preview loads the file from its own served URL
(`/vault/files/<id>/document/`, `text/html`, on the API origin), never `srcdoc`
and never a `blob:` URL. The server prepends an in-memory
`localStorage`/`sessionStorage` stand-in before the document's own scripts.

**Why (verified in the real app on this box, not a harness):**

- A `blob:` document cannot take a fragment navigation. Clicking an in-document
  `#tab` link logged `Not allowed to load local resource: blob:…#m-settings`; the
  URL did not change, `hashchange` never fired, nothing switched. The same
  document served over HTTP switched tabs normally. That was the live "buttons
  and links do nothing" bug.
- A sandboxed frame throws `SecurityError` on `localStorage`, `sessionStorage`,
  `document.cookie` and `caches`. A single-file app that reads storage on start
  died before binding handlers, so nothing worked even when the URL was fine.
- `X-Frame-Options: DENY` (the app-wide default) and `frame-ancestors 'self'`
  would both block the cross-origin frame, so the document endpoint sets
  `xframe_options_exempt` and a `frame-ancestors` list of the web app's origin.

**Consequence for tests:** stand-in harnesses prove nothing about this. The Vault
preview spec drives the real app (`docs/qa/vault-preview-real.spec.ts`), and the
harness it replaced was removed. The "full app cannot boot here" note above is
out of date: Postgres, Redis, RabbitMQ, SeaweedFS, the API (:8000) and the web dev
server (:3001) all run on this box.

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

- **A visual block is offered by one rule** (`template_blocks.visual_offer`), read by the
  schema, the example answer, `validate_blocks`, `render_blocks` and the "nothing to fill"
  check, so a block can never be hidden from the model and demanded of it at once. A
  `mermaid`/`chart` block is meant by its type; an `html` block is meant when it names its
  `kind`, says what it shows (its own `prompt`), is `enabled`, has a section `allow_html`,
  or — new — when its section has a `prompt` of its own, which then becomes the block's
  instruction ("Visual document"). `enabled: false` on a block with neither a `kind` nor a
  `prompt` turns it off outright, and a section with no instructions anywhere keeps a bare
  html block off. This replaced the older "a bare html block is always off" default (kept
  from `test_template_html_block.py`): that default made an author's own "Visual document"
  section fail every time with "Block 1 (html) is missing output", after three model calls
  that could never succeed (one suspected cause of the OWNIT-132 failure; the real reason
  was not kept, so it is not claimed). A block that is off is never sent, never required and
  never drawn; when it is a section's only block the section fails with "This visual block
  is turned off in the template" and no model call.
- **Large visual documents are stored by one shared step in every path**
  (`template_generation.store_large_documents`: the synchronous fill, the background job and
  a single-section regenerate). Above the 64 KB inline limit a document goes to the project
  Vault and the section keeps a reference; the file is stored as the acting user and the
  project, never a guessed user, so with neither nothing is stored and that section says why.
  A storage failure fails only that section (with the storage error) and the run continues.
  `render_blocks` never raises a `VisualError` out of the document: the reader gets the
  "a visual belongs here" text and the section is still marked failed. If a document was
  stored and a later step of that section failed, the shared step's file is removed through
  the Vault's own delete (`copilot_vault.vault_delete`).
- **Section settings reach every path through one helper** (`section_for_model`), so the
  background job's `allow_html` can no longer be the only path that has it.

- (filled in as that part starts)

## Comment threads — hard cases and the full run (C8)

- **Orphans: re-place from the quote/spot context, else pane-only.** Before a
  thread is shown as orphaned the page provider asks the live server to place
  its mark again from the stored anchor (range: `quoted_text` + prefix/suffix;
  spot: prefix/suffix). When that lands the thread is anchored again; when it
  cannot, the thread leaves the margin and stays in the pane only, greyed, with
  "The text this referred to was changed." (the existing `issue.comments.thread.panel.orphaned`
  string). Orphan state is read from the live document (`hasCommentThread`), and
  follows edits through the editor's state changes.
- **A spot never falls back to the end of the document.** `_apply_spot` (API),
  `applyCommentSpotTargets` (editor/live) and the live document now leave a
  spot unplaced when neither prefix nor suffix is still in the body, reporting
  `unplaced`/`not_found` instead of guessing at the end.
- **Who may comment but not edit.** `ProjectPageCommentPermission` lets a
  project GUEST (who can see the page) POST comments and thread actions and
  PATCH/DELETE only their own comment (`can_modify` still enforces ownership);
  the page body, lock, access, marks endpoint and deletion stay ADMIN/MEMBER.
  In the web app commenting is enabled for anyone who can access the page
  (`canCurrentUserAccessPage`, not `isContentEditable`), and the selection
  bubble shows its Comment action on a read-only editor (formatting hidden).
- **Stripped everywhere else.** Comment marks and `comment-spot` nodes are
  removed by `stripCommentMarks` (extended to spots) on PDF/HTML export, on the
  editor's copy paths (`MarkdownClipboardPlugin`, `copyMarkdownToClipboard`),
  and the Copilot's Markdown reads (`markdown_of_html`, `html_blanks_of`).
- **Keyboard and motion.** `Mod+Alt+M` comments on the selection or at the
  caret; `Alt+Down`/`Alt+Up` move to the next/previous anchored thread; `Escape`
  collapses an expanded margin card (and closes the pane). A
  `prefers-reduced-motion` block stops the jump flash and colour transitions.
  Cards and markers keep per-thread accessible names.

## Migration / rollback notes

- 0187 `copilot_selection_picks`, 0188 `selection_suggestions_enabled`: additive. Reversing
  0187 drops the learned-picks table (the ranking then starts from nothing — suggestions
  still work), and 0188 drops the setting, which then reads as its default (on).
- 0133 template_fields_extension + 0134 backfill section keys: additive; reversing 0133 drops
  the new columns (rules/description/blocks/key/placeholder/source) and the section-key
  constraint. 0134 (key backfill) is a no-op on reverse.
- 0135 strip_data_hint: reverse is a no-op (the prompt attribute must not come back).
