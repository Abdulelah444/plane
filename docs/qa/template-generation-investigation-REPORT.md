# Template generation experience — investigation report

**Scope:** everything visible from choosing a template and pressing Generate until the document is accepted.
**Build:** clean detached worktree of `origin/feat/ai-copilot` at `b26cc20db4`, API on :8008, web on :3013, the repo's own stub provider (`docs/qa/stub_provider.py`, 1.5 s per answer) serving valid typed-block answers for every section of the seeded "Module design document" template. Source: exactly 15,000 characters (the limit is 60,000, so no truncation banner appeared). Measurements by Playwright/Chromium at 1440×900 and 390×844 (plus 1920×1080 and 1024×600 where noted). No code was changed, nothing committed or pushed. 44 screenshots are in `/tmp/opencode/tplgen-qa/shots/` (named `<viewport>-<state>.png`), logs in `/tmp/opencode/tplgen-qa/`.

---

## Summary

Generation is a background job that works well underneath (sections are produced one by one, progress arrives steadily about once per section, a failed section never stops the run), but the window that shows it is not a window at all: it is a borderless block squeezed into the header of the "Create new work item" dialog, above the area that is allowed to scroll. The dialog header clips whatever does not fit instead of scrolling it. With this template (11 rows) the block needs about 1,000 px and is given 677 px at 1440×900, so the last rows, the Stop button and the Accept all button are cut off and cannot be reached with a mouse — at 1080p too, and on a phone only three rows are visible. Each section's draft opens inside a second, smaller box (256 px tall, with its own scrollbar) inside that already clipped block, so a draft can be entirely off-screen. Two behaviours around accepting are dangerous: accepting one section replaces the whole description with just that section (losing everything else, including text typed by hand), and pressing Stop freezes the panel on "Generating…" although the server finishes the section. Two of the four things you described are exactly reproducible; the "small window" is really "a block with no scroll inside a dialog header that clips", and the cramping comes from the dialog header also having to hold the title, template bar, description editor, suggestions and default properties.

---

## Part 1 — What exists

### 1.1 Where generation can start

| Where | Component · file | Same generation UI? |
|---|---|---|
| Create / edit work item **modal** (any "New work item" button, `C` shortcut, empty states, sub-issue / relation widgets) | `TemplateCreateToolbar` in `apps/web/components/issues/issue-modal/form.tsx` L395–406, rendered by `IssueFormRoot` inside `IssueModalBaseRoot` (`issue-modal/base.tsx` L413–420). The toolbar holds a template `<select>` and a **"Fill from document"** toggle (`template-create-toolbar.tsx` L92–116) which mounts `TemplateGenerationPanel` inline (L118–138). | Yes — the panel, **inline**, not in a dialog of its own. |
| Work item **detail page** | — | **No entry point at all.** `issue-detail/main-content.tsx` passes an AI handler with only inline-edit and selection handlers (L288); nothing opens generation. The in-document per-section "Regenerate" button exists but does nothing (see 1.4 / Part 4). |
| **Page** editor | `GenerateSectionsModal` in `apps/web/components/pages/editor/editor-body.tsx` L466–473 (`apps/web/components/copilot/generate-sections-modal.tsx`). A Propel dialog titled **"Sections"** with two choices: "Insert the section template" or "or generate from a document", the latter being the same `TemplateGenerationPanel` (L105–123). | Yes — the panel inside a `Dialog size="lg"`. **Only reachable** from the refresh icon on an `ai-section` block (`handleRefreshSection`, `editor-body.tsx` L212–216; button in `packages/editor/src/extensions/ai-section/block.tsx` L73–87). Nothing in the current UI inserts an `ai-section` block into a page; only the Copilot's "previous description" wrapper creates one (`apps/api/plane/utils/copilot_template.py` L1122). |
| **Module → Page tab** | `ModulePageTab` (`apps/web/components/modules/module-page-tab.tsx` L352) embeds `ProjectPageDetail`, i.e. the page editor above. | Same as Page. |
| **Copilot** tools `apply_template`, `fill_empty_sections`, `create_document_from_template` (and `regenerate_template_section`) | Tools in `apps/api/plane/utils/copilot/tools/templates.py` (L1221, 1279, 1509, 1576); implementation `copilot_template.py` → `create_document` (L2728) → `generate_document` (`apps/api/plane/utils/template_generation.py` L1012). | **Its own path.** No panel, no per-section progress: the whole document is generated synchronously inside the chat turn; the user sees one Copilot step line ("Creating a …", `copilot/activity_lines.py` L709–717) and an approval card, and the result is written into the document after approval. |
| Template picker (`/template` slash command on a page, `template-picker-dialog.tsx`) | Inserts the empty skeleton only; no generation. | — |

### 1.2 The generation "window"

It is **not a modal, popover or panel**. `TemplateGenerationPanel` is a plain `<div class="flex flex-col gap-2 rounded-md border border-subtle bg-layer-1/40 p-2">` (`template-generation-panel.tsx` L312). It has **no width or height of its own**; it is as wide and as tall as its content.

Where it lives decides its size:

- **Create work item modal (the path you used):** the panel sits inside `TemplateCreateToolbar`, which sits inside Propel's `DialogMain` — the dialog's *header* region — between the title input and the scrolling `DialogBody` (the description editor). `DialogMain` is `flex min-h-0 flex-auto flex-col gap-4 overflow-clip p-4` (`@makeplane/propel` `dist/elements/dialog/variants.js`, `dialogMainVariants`): it is **allowed to shrink and it clips**; it never scrolls. Only `DialogBody` (`overflow-y-auto`) scrolls, and the panel is not inside it.
- The dialog itself: `DialogContent size="lg"` → popup `w-200` (**800 px**) with `max-h-[calc(100dvh-10rem)]` and `overflow-clip`, hung 80 px from the top (viewport `py-20`). So the popup is 800×740 at 1440×900, 800×920 at 1080p, 358×684 at 390×844 (capped by `max-w-[calc(100vw-2rem)]`).
- **Page "Sections" dialog:** same Propel dialog (`generate-sections-modal.tsx` L67), panel inside a `div.flex.flex-col.gap-3.px-4.pb-4` (L75) — again in `DialogMain`, with no `DialogBody` anywhere, so again nothing scrolls and the bottom is clipped.

What scrolls and what does not (create modal, measured):

| Element | CSS | Behaviour |
|---|---|---|
| Dialog popup | `overflow-clip`, `max-h-[calc(100dvh-10rem)]` | never scrolls; clips |
| `DialogMain` (header region) | `overflow-clip`, `min-h-0` | never scrolls; **clips the panel** |
| Toolbar + panel | `overflow: visible`, `min-height: auto` | grow with content, get clipped |
| `DialogBody` (description editor) | `overflow-y-auto`, `flex-1 min-h-0` | scrolls — but collapses to ~0 px while the panel is open |
| Section draft | `max-h-64 overflow-auto` (L35) | its own scrollbar above 256 px |

### 1.3 The section list

One `<li>` per template section in run order (generated sections first, then the two code-built "collected" ones). Each row shows, left to right (`template-generation-panel.tsx` L416–523):

- **Heading** (`text-body-sm-medium`), e.g. "What it is".
- A **status pill** (`rounded-full px-1.5 py-0.5 text-caption-sm-regular`): `Queued`, `Generating…`, `Done` (green text on `bg-layer-2`), `Partly filled` (amber), `Failed` (red), `Stopped`. Labels come from `STATUS_LABEL` (L44–50) and i18n for "Partly filled" (`packages/i18n/src/locales/en/copilot.json` L119–121). Text labels are present, so colour is not the only signal.
- **Elapsed time** when > 0 (`1.5s`), from `elapsed_ms`.
- On the right: **Accept** (primary) and **Discard** when the section has content and is not yet accepted/discarded; **Regenerate** when it has content or failed; the word **Accepted** (green) after Accept. Discard sets 50 % opacity on the row and removes Accept/Discard (L414–426, L449–481).
- While generating: a 4-line pulsing skeleton (`aria-hidden`, L484–492).
- Under the row: a `<details><summary>` toggle **"Show the draft" / "Hide the draft"** (L496–511), a red or amber error line when failed / partly filled (L513–522).

**Clicking a row does nothing.** Only the buttons, the summary and the inputs are interactive; the `<li>` has no role or handler. (Your description "clicking a section shows its content" is the summary line "Show the draft".)

Header line above the list: title "Generate from a document", `provider · done/total` ("Stub · 4 / 11"), amber/red counts for partly filled / failed, `· <section being written>`, an optional "live updates unavailable, checking…", and a small **Close** text button at the far right (L313–350). Below the list: the amber "may have left X out of date" box after a regenerate, "N open questions so far" while running, then **Stop** while running or **Accept all** when finished with anything to accept (L528–566).

### 1.4 The section preview ("the draft")

`SectionDraft` (L32–42) renders inside the row, under the summary: `<div class="preview mt-1 flex max-h-64 flex-col gap-2 overflow-auto rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular">`. The `preview` class has **no CSS rule anywhere** in the app (it is a dead class name).

- **Size:** 100 % of the row's inner width (716 px at 1440, 274 px at 390), **max 256 px tall**, `overflow: auto` → anything taller gets its own inner scrollbar. Measured: the "Requests" draft was 605 px of content in a 254 px box (scrollable), the prose draft 231 px (fits), a table draft 147 px (fits).
- **How content renders:** the server's HTML is injected raw with `dangerouslySetInnerHTML` (L39). Tables come out as bare `<table>` with **no class and `border: 0`** (measured `0px solid`), unlike tables in the document editor (`1px solid`). Cards render as an `<h3>` plus a `<table>`; prose as `<p>`; checklists as the editor's task-list markup (`<ul data-type="taskList">`) but unstyled. So data blocks look **different from the final document**: no borders, no editor typography, narrower.
- **Visual blocks** (Mermaid, chart, HTML document) are pulled out by `visualBlocksIn` (`section-visuals.ts` L104–125) and drawn by `VisualBlockPreview` (sandboxed frame, `visual-block-preview.ts` L62–65) — the only part that is rendered the same way as in the document.
- Not rendered at all: the "Checks" row has no draft toggle (its HTML is empty when there are no problems) yet shows **Done**.

### 1.5 The states, as text renderings (1440×900, create modal)

Before choosing a template (new item; the default template is applied automatically, so the editor already shows the skeleton):

```
┌ Create new work item ─────────────────────────────────── [QA Project ▾] ┐
│ [Title input                                                      ]       │
│ Template  [Module design document ▾]  [Fill from document]                  │
│ ┌ description editor (363 px tall, scrolls) ───────────────────────────┐ │
│ │ ▸ Checks  Empty     ▸ What it is  Empty     ▸ What it does not do …  │ │
│ │ (11 thin-ruled empty sections; hover shows "Regenerate / Clear / ×") │ │
│ └──────────────────────────────────────────────────────────────────────┘ │
│ [Suggest labels, assignee, priority and module]                              │
│ [State ▾] [Priority ▾] [Assignees] [Labels] [Start date] [Target date] …   │
└──────────────────────────────────────── Create more ○  [Discard] [Save] ─┘
```

Source attached, before Generate (panel is 748×208, everything visible):

```
│ Template  [Module design document ▾]  [Close]                                │
│ ┌ Generate from a document ─────────────────────────────────── [Close] ┐ │
│ │ [Choose file]  md, txt, html, pdf, docx, csv, json · up to 10 MB       │ │
│ │ ┌ textarea 730×96 ─────────────────────────────────────────────────┐ │ │
│ │ │ 1. The Metering module reads a nightly CSV export from the grid… │ │ │
│ │ └──────────────────────────────────────────────────────────────────┘ │ │
│ │ [Generate]                                                           │ │
│ └──────────────────────────────────────────────────────────────────────┘ │
│ ┌ description editor ────────────────────────────────────────────────────┐ │
```

Running, first section (list 730×487; **DialogMain now needs 876 px and has 677**: the description editor has shrunk to nothing; rows below y=758 are clipped):

```
│ Generate from a document   Stub · 0 / 11  · What it is          [Close]  │
│ ┌ What it is   [Generating…]                                              ┐ │
│ │ ▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬  (4-line pulsing skeleton)                   │ │
│ └──────────────────────────────────────────────────────────────────────┘ │
│ ┌ What it does not do   [Queued]                                     ┐      │
│ ┌ Needs and gives      [Queued] ┐  ┌ Requests [Queued] ┐  ┌ Records …  │
│ ┌ Services [Queued] ┐ ┌ Tests [Queued] ┐ ┌ Tasks [Queued] ┐ ┌ Done means │
│ ┌ Checks [Queued] ┐  ← bottom edge cut here (y=758)                       │
│   Open questions [Queued]      ← hidden                                │
│   [Stop]                       ← hidden (y=813)                        │
└───────────────────────────────────────────────────────────────────────────┘
│ [Suggest labels…] [State ▾] …           Create more ○ [Discard] [Save]   │
```

Running, middle (4 of 11 done; done rows are 55 px tall with the draft toggle):

```
│ Generate from a document   Stub · 4 / 11  · Records            [Close]  │
│ ┌ What it is   [Done]  1.6s              [Accept] [Discard] [Regenerate]┐│
│ │ ▸ Show the draft                                                       ││
│ ┌ What it does not do   [Done]  1.5s     [Accept] [Discard] [Regenerate] ┐│
│ │ ▸ Show the draft                                                       ││
│ ┌ Needs and gives  [Done]  1.5s …        ┌ Requests [Done] 1.5s …       ││
│ ┌ Records   [Generating…]  ▬▬▬▬▬▬▬▬  (skeleton)                           ││
│ ┌ Services [Queued] ┐ ┌ Tests [Queued] ┐ ┌ Tasks [Queued] ┐  ← cut/hidden│
│   … [Stop]  ← hidden                                                      │
```

Draft opened (row "What it is", 1440×900): the draft is 716×233 at (362,370) and is visible, but everything below it moves down by 251 px, so 602 px of the block is now clipped and "Accept all" would land at y=1216.

```
│ ┌ What it is   [Done]  1.6s              [Accept] [Discard] [Regenerate]┐│
│ │ ▾ Hide the draft                                                      ││
│ │ ┌ draft 716×233, bg-layer-2 ────────────────────────────────────────┐ ││
│ │ │ The module reads meter readings from a nightly export, checks them… │ ││
│ │ │ The source document describes three moving parts…                   │ ││
│ │ │ Everything the module needs arrives from the Billing tariff table…  │ ││
│ │ └──────────────────────────────────────────────────────────────────┘ ││
│ ┌ What it does not do … ─┐                                                 │
```

A section failed (stub refused "Services" three times, 4.5 s):

```
│ ┌ Services   [Failed]  4.5s                                   [Regenerate]┐│
│ │ Expected a JSON object, got NoneType                                      ││
```
(The row keeps its red left/right border, the red pill, and the parser's own message; no Accept/Discard because there is no content.)

Stopped by me (Stop pressed after 2.5 s; 6 s later the panel still shows):

```
│ Generate from a document   Stub · 1 / 11                               [Close] │
│ ┌ What it is   [Done]  1.5s             [Accept] [Discard] [Regenerate] ┐│
│ ┌ What it does not do   [Generating…]  ▬▬▬▬▬▬▬▬▬▬  ← frozen; server says done│
│ ┌ Needs and gives [Stopped] ┐ ┌ Requests [Stopped] ┐ ┌ Records [Stopped] …│
│ … [Accept all]  (for the one done section)                                  │
```

Finished (no drafts open; list 730×630; **342 px clipped**):

```
│ Generate from a document   Stub · 11 / 11                            [Close] │
│ ┌ What it is   [Done]  1.6s   [Accept] [Discard] [Regenerate]  ▸ Show the draft│
│ ┌ What it does not do [Done] 1.5s … ▸ Show the draft                      │
│ ┌ Needs and gives [Done] … ▸ Show the draft   ┌ Requests [Done] … ▸ Show …│
│ ┌ Records [Done] … ▸ Show the draft            ┌ Services [Done] … ▸ Show …│
│ ┌ Tests [Done] … ▸ Show the draft   (last fully visible row)                │
│ ┌ Tasks [Done] …            ← cut at y=758                                │
│   Done means [Done] …        ← hidden                                     │
│   Checks [Done] (no draft)   ← hidden                                     │
│   Open questions [Done] …   ← hidden                                     │
│   [Accept all]               ← hidden (y=956, beyond the 900 px screen)   │
```

After Accept all (pressed via keyboard): the panel closes and the toolbar returns to `[Module design document ▾] [Fill from document]`. The editor shows the accepted sections as thin-ruled blocks with a status dot; hovering one shows `Regenerate  Clear  ×`; "Checks" shows the grey word "Empty" although the run said Done.

After Discard on one row (before Accept all):

```
│ ┌ Requests   [Done]  1.5s                          [Regenerate]   (50 % grey)│
```
After Accept all that section is **gone from the document** (the document has 10 sections, not an empty "Requests").

### 1.6 What happens to the window when you…

Measured in the create modal while a run is in progress:

| Action | Result |
|---|---|
| **Close** (the panel's small "Close") | The panel unmounts; the toolbar button returns to "Fill from document". The run **continues** on the server and the floating **"Generating 5/11 · Services"** pill appears bottom-left (`GenerationIndicator`, `fixed bottom-4 left-4 z-[60]`, 206×28 at (16,856)). Reopening the panel shows a **fresh, empty panel**: the pasted 15,000-character source is gone and the running run is not shown; pressing Generate would start a second run. |
| **Click outside** | Nothing: the modal has `disablePointerDismissal` (`base.tsx` L413). Run and panel untouched. |
| **Esc** | **Closes the whole create-work-item modal immediately** (Propel's dialog handles Esc; `onOpenChange={() => {}}` does not prevent it). The generation UI goes with it; the run continues and only the floating pill remains. (When the form has unsaved typed input, a discard confirmation appears instead — seen once, not re-measured.) |
| **Navigate away inside the app** (sidebar link) | Modal unmounts; the pill stays and keeps counting ("Generating 6/11 · Tests" at 9 s) because the tracker is a window-global store. **Clicking the pill does nothing**: `GenerationIndicator` is mounted without `onOpen` (`apps/web/app/(all)/[workspaceSlug]/layout.tsx` L33; the handler at `generation-indicator.tsx` L42 is optional and never passed). |
| **Reload** (F5) | Everything in memory is gone; the pill does not come back; opening the modal → "Fill from document" shows an empty panel. The server finishes the run and keeps its results in the database, but **no screen lists past runs**, so those results can never be accepted. |
| **Shrink the browser** to 1024×600 while running | Dialog becomes 800×440; 519 px clipped; Stop at y=833 (invisible). Growing back restores 740 px but still 238 px clipped. |
| **Close the browser tab / API restart mid-run** | Server marks a run untouched for 10 minutes as failed (`_reap_if_stale`, `template_generation.py` L50–64); the client stops following after 3 minutes without change (`generation-tracker.store.ts` L34) and shows "That generation stopped responding and is no longer being followed." once (not exercised). |

### 1.7 The same at 390 px wide (390×844)

Dialog 358×684 at (16,80); the visible part of `DialogMain` ends at y=702. The toolbar wraps to two lines ("Template [select]" then "[Fill from document]", 306×68). Each list row wraps to **85 px** (heading + pill + time on one line, buttons on the next). Running: 348 px clipped, Stop at y=874. Finished: 816 px clipped — **only "What it is", "What it does not do" and "Needs and gives" are fully visible**; "Requests" is cut; seven rows, Stop/Accept all (y=1342) are unreachable. The "Choose file" hint wraps to two lines. An opened draft is 274×256 at y=727 — **entirely below the visible area** — and holds 605 px of content behind its own scrollbar. Otherwise the same states and behaviours as above (Close → empty pill at (16,800); Esc closes the modal).

---

## Part 2 — Measurements and reproduction

### 2.1 Sizes (create work item modal, 11-row template, 15,000-character source)

| | 1440×900 | 390×844 | 1920×1080 |
|---|---|---|---|
| Dialog popup | 800×740 at (320,80) | 358×684 at (16,80) | 800×920 at (560,80) |
| Visible height of the header region (`DialogMain`) that holds the panel | 677 px (y 81–758) | 621 px (y 81–702) | 857 px (y 81–938) |
| Panel width × height, source attached | 748×208 | 306×~330 | 748×208 |
| Panel width × height, running (first section) | 748×567 | 306×592 | 748×567 |
| Section list, running | 730×487 | 288×487 | 730×487 |
| Panel height, finished | 709 | 1,060 | 709 |
| Section list, finished | 730×630 | 288×955 | 730×630 |
| Clipped by the header region: running / finished / with one draft open | 199 / 342 / 602 px | 348 / 816 / 1,076 px | 19 / 162 / n.a. |
| Row height (done / queued / generating) | 55 / 36 / 92 px | 85 / ~45 / ~130 px | 55 / 36 / 92 px |
| Draft preview | 716 wide, max 256 tall | 274 wide, max 256 tall | 716 wide, max 256 tall |
| Stop button | y=813 (hidden) | y=874 (hidden) | y=813 (**visible**) |
| Accept all button | y=956 (hidden, below the 900 px screen) | y=1342 (hidden) | y=956 (**covered by the modal footer**: the hit test lands on "Create more / Discard / Save") |
| Description editor while the panel is open | collapsed to ~0 px | collapsed to ~0 px | collapsed to ~0 px |

### 2.2 Your four points

**1. "The window is small. That is fine, but I cannot scroll inside it." — Yes.**
Steps: any project → "New work item" → (template is pre-selected) → "Fill from document" → paste → Generate → try to scroll the list with the wheel or drag the scrollbar. Nothing scrolls; the page behind the fixed dialog does not move either.
Cause: the panel is rendered in Propel's `DialogMain`, whose rule is `overflow-clip` (`@makeplane/propel/dist/elements/dialog/variants.js`, `dialogMainVariants = "flex min-h-0 min-w-0 flex-auto flex-col gap-4 overflow-clip"`), and the panel is placed there by `apps/web/components/issues/issue-modal/form.tsx` L395–406, *before* the only scrollable slot, `DialogBody` at L408. The panel's own root has no overflow rule (`template-generation-panel.tsx` L312). The dialog popup is `overflow-clip` as well (`dialogPopupVariants`).

**2. "It lists every section as it is being built." — Yes (and this is by design).**
Steps: as above; the full list of 11 rows appears 110–130 ms after Generate, all "Queued" except the first, which shows "Generating…" with a skeleton.
Cause: the server creates one row per template section before starting (`template_generation_job.py` L90–107 `prepare_sections`) and the panel renders every row (`template-generation-panel.tsx` L410–526). Each finished row grows from 36 px to 55 px because it gains the "Show the draft" line, so the block gets ~210 px taller as the run proceeds.

**3. "Clicking a section shows its content in a small, compressed area with its own scroll." — Yes (via "Show the draft").**
Steps: after a row shows Done, click "Show the draft". At 1440×900 the draft of the first section is 716×233 (fits); the draft of "Requests" (cards) is 716×256 showing 275 px of content (21 px behind an inner scrollbar); at 390 the "Requests" draft is 274×256 with 605 px of content behind an inner scrollbar and sits below the visible area.
Cause: `SectionDraft` in `template-generation-panel.tsx` L32–42: `max-h-64 overflow-auto` (L35). Content is injected raw (L39), so tables have no borders (measured `border: 0px solid` on `td` versus `1px solid` in the editor) and nothing matches the document's typography; there is no `.preview` stylesheet. The surrounding clipping (point 1) is what pushes the draft off-screen.

**4. "Overall it feels cramped and hard to follow." — Yes.**
Causes: (a) the block shares the 740 px dialog with the title, template bar, description editor, "Suggest labels…" button and the default-properties row, and the description editor collapses to zero while the panel is open, so you cannot see the document being built; (b) each row carries up to four controls plus a toggle, at `text-caption-sm` / `text-body-sm` sizes; (c) drafts open inside the list, pushing everything below them out of the clipped area; (d) the progress line (count and current section) is a 13 px caption on the same line as the title and the Close button.

### 2.3 Clipped, overlapped, or reachable only through an inner scrollbar

Nested scroll areas, outermost to innermost (1440×900, create modal):
1. The **page** behind the dialog does not scroll (dialog is fixed and modal).
2. **Dialog popup** — `overflow-clip`, never scrolls.
3. **`DialogMain`** — `overflow-clip`, never scrolls; **this is where content is lost** (199–602 px depending on state).
4. **Section draft** — `overflow-auto`, its own scrollbar (second scrollbar inside the clipped block).

Clipped or unreachable with a mouse (1440×900): the Stop button at all times; after finishing, the rows "Tasks" (cut), "Done means", "Checks", "Open questions", and "Accept all"; after opening any draft, the five rows below it and "Accept all". At 1920×1080: "Accept all" and "Open questions". At 390×844: everything below "Needs and gives", Stop and Accept all. At 1024×600: 519 px, Stop.
Overlaps: none found (elements are cut, not drawn over each other); at 1080p "Accept all" is hidden *under* the footer bar rather than overlapping it. The floating "Generating" pill (z-60) sits over the page bottom-left and is visible together with the modal; at 390 it is 206 px wide at (16,800), clear of the modal's footer.

### 2.4 Keyboard and screen-reader users

- Every control is a real `<button>`, `<summary>` or input: 35 buttons and 10 summaries when finished. **Tab reaches every row's Accept / Discard / Regenerate / "Show the draft" in list order** (measured by tabbing 70 times), and **Enter on the off-screen "Accept all" works** (the panel closed and the sections were written). So a keyboard user *can* finish the flow, but for every stop below y=758 the focused control is invisible: Chromium cannot scroll an `overflow: clip` ancestor, so focus disappears with no visible indicator.
- The progress line ("Stub · 4 / 11 · Records") has **no `aria-live`** (`aria-live` is only on the floating pill, `generation-indicator.tsx` L48), so a screen-reader user is not told when a section finishes.
- The list is `<ol class="list-none">` with no `role="list"`; rows are plain `<li>` with no role or accessible name beyond their text. Status pills have text labels (good: not colour-only). The skeleton is `aria-hidden` (good). "Close" is a text button with no accessible distinction from the dialog's own close.
- The floating "Generating" pill is a `<button>` with `aria-live="polite"` and a `title`, but it has no action (no `onOpen` passed), so activating it does nothing.

### 2.5 Console output during a full run (verbatim)

During the flow itself (from opening the panel to Accept all), the only messages:
```
[error ×11] flushSync was called from inside a lifecycle method. React cannot flush when React is already rendering. Consider moving this call to a scheduler task or micro task.
[error ×1] Failed to load resource: the server responded with a status of 404 (Not Found)
```
(the 404 is `GET /api/workspaces/qa-workspace/projects/<id>/intake-state/`, a background request unrelated to generation; the eleven `flushSync` errors appear at Accept all, one per accepted section written into the editor).

Page-load noise present in the same session, not caused by the generation flow:
```
[pageerror ×1] Error: Hydration failed because the server rendered HTML didn't match the client. As a result this tree will be regenerated on the client. … https://react.dev/link/hydration-mismatch
[warning ×3] [MobX] Since strict-mode is enabled, changing (observed) observable values without using an action is not allowed. Tried to modify: IssueRootStore@32.workspaceSlug
[warning ×4] Auto scrolling has been attached to an element that appears not to be scrollable {element: div, overflowX: visible, overflowY: visible}
[error ×1] Cannot update a component (`%s`) while rendering a different component (`%s`). To locate the bad setState() call inside `%s`, follow the stack trace as described in https://react.dev/link/setstate-in-render WorkItemFiltersToggle WorkItemFilterRoot WorkItemFilterRoot
[pageerror ×1] undefined
[warning ×1] Canvas2D: Multiple readback operations using getImageData are faster with the willReadFrequently attribute set to true. …
```
No warning or error names the generation panel, the stream or the service.

### 2.6 Timing

- **First thing on screen:** the full section list appears **108–130 ms** after pressing Generate (the POST returns in ~100 ms with all rows queued).
- **Progress cadence:** steady, not bursty. Server-sent events arrive when the run changes (the server compares the run every 0.6 s, `template_generation.py` L304–323); with a 1.5 s model the gaps alternated **1.2 s / 1.8 s** (one event per section start and one per section finish). Measured 10 `progress` events plus one `end` over 14.0 s. A 1.2 s client poll (`template-generation-panel.tsx` L130–136) and a 1.5 s tracker poll run in parallel as fallbacks, so the list can also update without the stream.
- A failed section takes three attempts (4.5 s here). A stopped run's in-flight section finishes ~1.5 s after Stop on the server, but the panel never shows it (Part 4, item 3).

---

## Part 3 — How it works underneath

**3.1 Start, track, finish.** Pressing Generate calls `TemplateGenerationService.start` (`packages/services/src/template/template-generation.service.ts` L52–76), a multipart POST to `/api/workspaces/<ws>/projects/<pid>/templates/<tid>/generations/` (`apps/api/plane/app/views/template_generation.py` L165–245). The server stores the source in a `TemplateGeneration` row, creates one `TemplateGenerationSection` row per template section (queued), and starts `_run` in a **daemon thread inside the API process** (`template_generation_job.py` L72–81, L110–315) — no Celery worker is involved. The thread generates sections in order, writing status, data, HTML, attempts and elapsed time to each row, then sets the run to `done` with the open questions and rule flags. The browser follows the run through an `EventSource` on `…/generations/<id>/stream/` (`template-generation-panel.tsx` L145–177; the server loop at `template_generation.py` L304–323 re-reads the row every 0.6 s and sends the whole run whenever it changed, then `end`), with a 1.2 s poll as fallback (L117–136). A second, window-global MobX store, `generationTracker` (`apps/web/store/generation-tracker.store.ts`), also polls every 1.5 s to drive the floating pill. The panel's own state (`run`, accepted, discarded, revealed drafts) is plain React `useState` inside the panel component.

**3.2 Does a run survive closing the window or reloading?** The **run** survives both: it is a server thread plus database rows, and it finishes regardless. What does not survive is the **link to it**: the panel knows only the run it started (local state), the tracker lives in memory (a full reload empties it; in-app navigation keeps it), and there is no screen or endpoint the UI uses to list a project's past runs. After Close or reload the generated document exists in the database but cannot be accepted. The server also reaps a run untouched for 10 minutes (`_reap_if_stale`), and the client drops a run that has not changed for 3 minutes.

**3.3 How results reach the document; what Accept and Discard change.** Nothing is written while generating. On Accept the panel hands the accepted sections (`key`, `heading`, `html`) to its host's `onAccept`:
- Create/edit modal (`template-create-toolbar.tsx` L124–136): each section becomes `<section data-template-section="true" data-template-id data-section-id data-status="filled"><h2>heading</h2>html</section>`, the sections are joined and passed to `onApply(html)`, and the form (`issue-modal/form.tsx` L401–405) calls `editorRef.current.setEditorValue(html)` — **replacing the whole description**.
- Page dialog (`generate-sections-modal.tsx` L111–122): the same HTML is **inserted at the cursor** with `insertContent`.

"Accept all" (`template-generation-panel.tsx` L288–297) accepts every section with content that was not discarded, calls `onAccept`, then closes the panel. Per-section **Accept** (L299–302) calls the same `onAccept` with that one section and marks the row "Accepted". **Discard** is purely local state (L464): it hides the row's Accept/Discard and makes "Accept all" skip that section; nothing is sent to the server and the generated content stays in the run. The run row itself is never modified by Accept or Discard.

**3.4 A failed section and retry.** A section fails when the model's answer cannot be parsed or validated after three attempts, when the template offers nothing to fill, or when the provider raises (`template_generation_job.py` L238–264). The row shows the red "Failed" pill, the elapsed time, a **Regenerate** button and the reason in red. The reason is the validator's own text — e.g. `Expected a JSON object, got NoneType` — not a sentence written for people. **Regenerate** (L231–259) POSTs to `…/generations/<id>/sections/<key>/regenerate/` (`template_generation.py` L491–513), which re-runs that one section synchronously from the stored source with the other sections as context, then the panel re-fetches the run. If sections depend on the regenerated one, an amber box offers "Regenerate N dependants" or "Keep as they are" (L528–551; cascade endpoint L516–565). A section with some usable data is "Partly filled" and keeps its content.

**3.5 Where Regenerate reuses this UI and where it does not.**
- Reuses it: the per-section Regenerate inside the panel (above) and its dependants cascade — same panel, same rows.
- Does not: (a) the **Copilot tool** `regenerate_template_section` (chat card); (b) the editor's `ai-section` block refresh icon → `onRegenerateSection` → `aiService.regenerateSection` → the **old** `/ai/sections/regenerate/` endpoint (`apps/web/components/pages/editor/editor-body.tsx` L237–257, `issue-modal/components/description-editor.tsx` L158–170, `apps/web/services/ai.service.ts` L17–22) — a request that polishes a heading/prompt/body and returns HTML, with no run, no progress and a toast on failure; (c) the editor's template-section block "Regenerate" button (`packages/editor/src/extensions/template-section/block.tsx` L101–109), which is rendered on every accepted section but whose handler `templateSectionHandlers.onRegenerateSection` is **never provided by the web app** (`apps/web/components/editor/rich-text/description-input/root.tsx` L185 passes only `getThreadCount` and `onOpenThreads`): measured, clicking it produces no request, no toast and no panel.

**3.6 Older paths still present.**
- `/ai/sections/generate/` (`apps/api/plane/app/urls/ai.py` L129, `ProjectSectionGenerateEndpoint`) — the service method `generateSections` exists (`packages/services/src/ai/copilot.service.ts` L494–499) but **no component calls it**.
- `/ai/sections/regenerate/` (`urls/ai.py` L135) — **still live** for the editor's `ai-section` refresh (3.5 b).
- `/templates/<id>/generate/` (`apps/api/plane/app/urls/template.py` L32–34, `ProjectTemplateGenerateEndpoint`, synchronous) — `TemplateService.generate` (`packages/services/src/template/template.service.ts` L71) has **no UI caller**.
- `data-hint`: the `SectionParagraph`/`SectionRegenerate` extensions are still registered (`packages/editor/src/extensions/extensions.ts` L145, `core-without-props.ts` L44) and react to heading + `data-hint` paragraphs, but nothing in the template flow writes `data-hint` any more; the template-section node view has replaced it.
- Copilot tools (`copilot_template.py`) still create `<ai-section data-section-key="previous-description" …>` wrappers (L1122) and run the synchronous `generate_document` rather than the background job.

---

## Part 4 — Other problems found (ranked)

**Blocks the task**
1. **"Accept all" cannot be pressed with a mouse** at 1440×900, 1920×1080 or 390×844 (Part 2.1). Only a keyboard Enter on the invisible, focused button completes the flow.
2. **Accepting one section replaces the whole description with that one section.** Measured: after Accept on "Services" the document went from 11 sections to 1; closing the panel leaves the work item with only that section. Everything else — including the other generated sections and text typed by hand — is lost (`acceptOne` → `onAccept([one])` → `setEditorValue`, Part 3.3). By code reading (not run): in the Page dialog the opposite happens — Accept inserts at the cursor, and "Accept all" does not exclude sections already accepted one by one (`template-generation-panel.tsx` L288–297 filters only by content and Discard), so Accept one followed by Accept all would insert that section twice.
3. **Stop freezes the panel.** `stop()` closes the stream and the poll *before* the worker finishes the section it is on (`template-generation-panel.tsx` L216–229); the server shows the section `done` and the run `stopped`, the panel keeps "Generating… 1 / 11" indefinitely.
4. **Anything typed in the description before generating is deleted by Accept** (measured with a paragraph typed after the sections: gone). The panel's own comment promises "Typed text in a section is never overwritten", but the host replaces the entire description.
5. **No way back to a run** after Close, Esc or reload (Part 3.2); the floating pill that says "Generating" cannot be clicked to return; reopening the panel offers a blank form and would start a second run.

**Makes it hard**
6. The description editor collapses to zero height while the panel is open, so the document being built is never visible during generation.
7. A discarded section disappears from the document on Accept all instead of staying as an empty section to fill by hand.
8. Draft previews are unstyled (tables without borders, no editor typography) and capped at 256 px with an inner scrollbar; on a phone the draft is off-screen.
9. "Checks" shows Done but has no content and no draft toggle; in the document it reads "Empty".
10. Failed-section messages are parser jargon (`Expected a JSON object, got NoneType`).
11. The in-document "Regenerate" button on every accepted section does nothing (3.5 c).
12. The panel has no `aria-live` progress announcement; focus can land on invisible controls (2.4).
13. Esc closes the entire create modal without warning while a run is in progress.

**Cosmetic**
14. Two "Close" controls side by side (the toolbar toggle and the panel's own Close) with the same label.
15. The `preview` class has no styles; the dead `modalContainerRef` ResizeObserver in `form.tsx` L337–352 never runs (the ref is never attached).
16. Eleven `flushSync` console errors on Accept all.
17. The list is `list-style: none` without `role="list"`.

---

## Part 5 — Options (not decisions)

**A. Keep the block, make the dialog scroll.** Put the toolbar/panel inside the dialog's scrollable `DialogBody` (or give `DialogMain` a scrollable wrapper for this modal), pin only the Stop / Accept all row to the bottom, and let a draft expand in place. What you would see: the same modal and the same rows, but the list scrolls as a whole and the action row is always visible. Changes: `issue-modal/form.tsx` layout (move `TemplateCreateToolbar` below `DialogBody` or wrap it), a sticky footer in `template-generation-panel.tsx`, a draft style sheet, and fixing per-section Accept to insert rather than replace. Work: **small** (a day or two). Risks: the description editor and the panel compete for the same height; the panel could still be long on a phone; the existing modal tests and the Replace/Append dialog behaviour must be re-checked.

**B. A dedicated generation dialog (full-height, two panes).** Open generation in its own Propel dialog (`size="xl"` or `full"`, `height="fixed"`): the section list on the left (or top on a phone), the selected section's draft on the right at document width, a pinned header with count/current section and a pinned footer with Stop / Accept all; per-section Accept marks the row and Accept all writes once. What you would see: a clear, spacious progress screen; the document itself when you close it. Changes: a new dialog host around `TemplateGenerationPanel` (or a refactored panel with list/detail split), a draft renderer that reuses the editor's read-only renderer for consistent tables/cards, and the same Accept fixes as A. Work: **medium** (3–5 days including phone layout and tests). Risks: a second modal layer over the create modal; keyboard focus order; the "replace vs append" decision for the description must be designed; more surface to keep in sync with the Copilot path.

**C. Generate straight into the document with live sections.** Start the run from the toolbar and show progress *in the document*: each template-section node view gets a generating/done/failed state with a skeleton and its content streamed in as it lands; a slim toolbar (count, current section, Stop, Undo/accept) floats above the editor; Discard restores the empty section in place. What you would see: the final document building itself at full width, no separate window at all. Changes: the editor's template-section node view must accept live status/content from the run (new handlers and a store bridge in `packages/editor`), the web host must route stream events into the editor, Accept/Discard become per-section in place, and the run must be re-attachable after reload (a run list or a run id stored on the issue). Work: **large** (1–2 weeks). Risks: collaborative editing (Yjs) and comment anchors while content is written in; the Copilot path already writes sections in place and the two paths could diverge; the mobile editor has little room for per-section controls; undo/redo semantics.

---

## Questions I could not answer, and what I would need

1. **The Page / module Page-tab dialog in the running app.** I could not open it: nothing in the current UI inserts an `ai-section` block into a page, and the page editor loads its body from a collaborative live server that my stack does not own (a page I created via the API with an `<ai-section>` rendered empty). I described it from code. To measure it I need either a live server for the stack or a page that already contains an `ai-section` block (e.g. produced by the Copilot's convert-to-template flow).
2. **Real-model timing.** All timings are with the stub (1.5 s per answer). To calibrate "steadily or in bursts" and the first-content delay with a real model I need a provider key for the local stack.
3. **Stop with the confirmation dialog.** When the create form has unsaved typed input, Esc appeared to open a discard confirmation instead of closing; I did not re-measure that case.
4. **Partial ("Partly filled") and dependants-cascade states at both viewports.** Covered by unit tests (`template-generation-panel.test.tsx`) and code reading; my stub produced no partial sections.
5. **Accessibility with a real screen reader.** I checked roles, labels and focus geometry, not VoiceOver/NVDA behaviour.
