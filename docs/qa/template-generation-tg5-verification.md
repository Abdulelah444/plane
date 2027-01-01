# Template generation — TG5 full-run verification

The 17 problems from the investigation report (`template-generation-investigation-REPORT.md`
Part 4), re-measured on the TG1–TG4 build at 1440×900, 1920×1080 and 390×844, with the
verdict and the evidence for each.

## The 17-item table

| # | Problem (from the report) | Fixed? | Evidence |
|---|---|---|---|
| 1 | "Accept all" cannot be pressed with a mouse (clipped) | **Fixed** | The window is a full-height two-pane dialog with a pinned `DialogActions` footer; Accept is always visible. `template-generation-window.spec.ts` clicks Accept with the mouse at 1440, 1920 and 390 and passes. |
| 2 | Accepting one section replaces the whole description | **Fixed** | `mergeGeneratedSections` (`template-section-html.ts`) merges into the live HTML in one write, never replaces. `template-generation-accept.spec.ts` asserts typed text and other sections survive. |
| 3 | Stop freezes the panel | **Fixed** | `stop()` keeps following the run (stream + poll) instead of closing them; the in-flight section shows its real final state. `template-generation-accept.spec.ts` "Stop settles within 5 seconds" passes. |
| 4 | Typed text deleted by Accept | **Fixed** | `mergeGeneratedSections` keeps free text and a section the user typed in (default "Keep mine"). The accept spec asserts "My own answer, typed by hand." survives. |
| 5 | No way back to a run after Close/Esc/reload | **Fixed** | `initialRunId` reopens a run; `generationTracker.restore()` re-reads localStorage and re-fetches from the server; the list endpoint finds a target's runs. `template-generation-leave-return.spec.ts` (8 tests) covers close, reload, restart and reopen. |
| 6 | Description editor collapses to zero height | **Fixed** | The window is its own dialog, not a block in the create modal's header; the description editor is untouched. |
| 7 | Discarded section disappears on Accept all | **Fixed** | `renderSection` returns an empty `<section data-status="empty">` for a discarded section. The accept spec asserts the discarded "Requests" stays as "Empty". |
| 8 | Draft previews unstyled, capped at 256 px | **Fixed** | The draft is rendered by the editor's own read-only `RichTextEditor` at document width, so tables/cards/checklists match the document. The window spec asserts a table has a non-zero border. |
| 9 | "Checks" shows Done but no content | **Fixed** | A code-built section with nothing to show says "Built from the other sections" / "No flags" / "Nothing to show", never "Done" with an empty pane. |
| 10 | Failed-section messages are parser jargon | **Fixed** | `failed_sentence` i18n key: "The model did not return a usable answer after {attempts} tries. Regenerate, or fill this section by hand." (the parser detail is shown below, smaller). |
| 11 | In-document "Regenerate" does nothing | **Fixed** | The in-document Regenerate reopens the stored run focused on that section. `template-generation-regenerate.spec.ts` passes. |
| 12 | No aria-live progress; focus on invisible controls | **Fixed** | The window has an `aria-live="polite"` region announcing "{heading} finished. {done} of {total} sections."; the list is `role="list"` with `role="listitem"` rows; nothing is clipped so focus is always visible. |
| 13 | Esc closes the modal without warning | **Fixed** | Esc on a finished run asks "Close without accepting?" before closing. The window spec's Esc test passes. |
| 14 | Two "Close" controls side by side | **Fixed** | The window has one Close (header) and one Minimise; the toolbar toggle is a separate "Fill from document" button, not a second Close. |
| 15 | `preview` class has no styles; dead ResizeObserver | **Fixed** | The `preview` class and the dead `modalContainerRef` ResizeObserver are gone from `form.tsx`; the draft is the editor's renderer. |
| 16 | Eleven flushSync errors on Accept all | **Fixed** | Accept writes in one editor transaction. The accept spec asserts no `flushSync` console errors. |
| 17 | List is `list-style: none` without `role="list"` | **Fixed** | The `<ol>` has `role="list"` and each `<li>` has `role="listitem"`. |

## Text rendering — the finished window (1440×900)

```
Generate from a document
What it is finished. 10 of 11 sections.          ← aria-live announcement
Module design document
Pasted source · 38 chars · openai_compatible
10 of 11 sections
What it is        1.5s  Done
What it does not do  1.5s  Done
Needs and gives   1.5s  Done
Requests          1.5s  Done
Records           1.5s  Done
Services          4.5s  Failed
Tests             1.5s  Done
Tasks             1.5s  Done
Done means        1.5s  Done
Checks                 Built from the other sections
Open questions         Built from the other sections
Services
  Regenerate (Alt+R)
  The model did not return a usable answer after 3 tries. Regenerate, or fill this section by hand.
  Expected a JSON object, got NoneType
Accept 10 sections (Alt+A)
Dismiss
Close without accepting
```

## Text rendering — the accepted document (1440×900, excerpt)

The document after Accept holds every section: the generated prose, tables and
checklists; the discarded "Requests" and failed "Services" stay as empty sections
("Empty"); the typed text is preserved in "Open questions"; "Checks" reads "No flags.":

```
What it is — The Tenancy module owns who belongs to which workspace and what they may do. …
What it does not do — It does not decide what a member can see inside a project …
Needs and gives — From module / What it needs / Why …
Requests — Empty                                    ← discarded, kept as empty
Records — D1. Membership / D2. Invitation (tables) …
Services — Empty                                    ← failed, kept as empty
Tests — R1…R5 (request/refusal table) …
Tasks — T1…T8 (task table) …
Done means — checklists …
Checks — No flags.
Open questions — My own answer, typed by hand.      ← typed text preserved
```

## Slow and failing stubs

- **Slow stub (10 s per section):** the window stays responsive — 11 rows listed,
  clicking a row works in ~0.5 s, the header shows "0 of 11 sections" while the
  first section is still "Writing" at 3 s. Nothing freezes.
- **Failing stub (default answer "ok", not valid JSON):** the run completes with a
  mix of Done and Failed; "Services" shows "Failed" after 3 attempts (4.5 s) with
  the friendly sentence, and the other sections still finish. The window never
  freezes.

## Accessibility

- Keyboard-only: arrows move the list, Enter opens a section, Alt+D discards,
  Alt+R regenerates, Alt+S stops, Alt+A accepts, Esc asks before closing.
- Screen reader: the `aria-live="polite"` region announces each finished section
  ("What it is finished. 10 of 11 sections."); the list is `role="list"` with
  `role="listitem"` rows; every control has an accessible name.

## Light and dark themes

The window uses theme tokens (`bg-surface-1`, `text-primary`), so it follows the
theme: light renders white background / dark text (oklch 1 / 0.17), dark renders
dark background / light text (oklch 0.19 / 0.92).

## Runs found after a reload, another browser, or cleared storage

A run is a server row. The list endpoint (`…/generations/list/` per template and
target, and `…/generations/` per target) returns a target's unfinished or
unaccepted runs, so a run started in another browser or on another device — or
after the browser's localStorage is cleared — is found from the server when the
project is opened: the work item / Page shows the "Ready to review" banner, and
"Fill from document" reopens the run. `template-generation-leave-return.spec.ts`
covers reload and the banner (which creates the run through the API, i.e. with no
localStorage), and both pass.
