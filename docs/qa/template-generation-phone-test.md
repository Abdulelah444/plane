# Template generation — click-by-click test script (phone)

A manual test you can run on a phone, with no terminal and no SQL. The app is
already running and you are signed in as a user who can create work items in a
project that has the "Module design document" template.

Everything below is taps and swipes on the phone. Each step says what you should
see. If a step does not match, stop and note the step number.

---

## Part 1 — Generate a document from a work item

1. Open the project, then tap **New work item**.
   - A create screen opens. The template is already set to **Module design
     document**, and the description shows the empty section skeleton.

2. Tap **Fill from document**.
   - A full-screen window opens: a header, a box to paste a source, and a
     **Generate** button.

3. Tap the source box and type (or paste) a short source, e.g.
   `The Metering module reads a nightly CSV export from the grid.`
   - The text appears in the box.

4. Tap **Generate**.
   - The window switches to a list of sections. The first shows **Writing** with
     a pulsing bar; the rest show **Queued**. The header shows `0 of 11 sections`
     and a progress bar.

5. Watch for about 20 seconds.
   - Sections turn **Done** one by one, top to bottom. The header count climbs.
     The window stays responsive: you can scroll the list while it works.

6. Tap the first **Done** section (e.g. **What it is**).
   - The phone switches to that section's view: its heading, the generated text,
     and buttons **Discard (Alt+D)**, **Keep mine**, **Regenerate (Alt+R)**.
   - Tap the back arrow (top-left) to return to the list.

7. Tap a section, then tap **Discard (Alt+D)**.
   - The section is greyed out in the list and shows **Discarded**.

8. Tap another section, then tap **Regenerate (Alt+R)**.
   - The section shows **Writing** again, then **Done** with new text.

9. Tap a section, then tap **Keep mine** (it toggles to **Replace my text**).
   - This marks that section to keep your own text instead of the generated one.

10. When the header shows `11 of 11 sections`, tap **Accept 10 sections (Alt+A)**
    (the count is the number not discarded).
    - The window closes. The description now shows the accepted sections, with
      the discarded one empty and the kept one holding your text.

11. Tap **Save** (or **Create**) to save the work item.
    - The work item is created with the generated document.

---

## Part 2 — Stop, leave, and come back

1. Start a new work item, tap **Fill from document**, paste a source, tap
   **Generate**.

2. While it is still writing, tap **Stop (Alt+S)** in the footer.
   - Within a few seconds the window settles: the in-flight section shows its
     real final state (Done / Stopped), never stuck on **Writing**.

3. Tap the **X** (close) in the header while it is still running.
   - The window closes. A small pill appears at the bottom-left:
     **Generating 3/11 · <section>**.

4. Tap the pill.
   - The window reopens on the same run, still counting.

5. Reload the page (pull to refresh or the browser's reload).
   - The pill comes back. Tap it: the window reopens on the same run.

6. Let it finish, then tap **Close without accepting**.
   - The window closes. The pill now reads **Ready to review**.

7. Tap the pill, then tap **Accept N sections (Alt+A)**.
   - The window closes and the document is written.

---

## Part 3 — Review a finished run on a saved work item

1. Open a work item that has a finished, unaccepted run (or create one and close
   without accepting).
   - A banner appears at the top: **A generated document is ready to review.**
     with **Review** and **Dismiss**.

2. Tap **Review**.
   - The generation window opens on that run.

3. Tap **Close without accepting**.
   - The banner is still there.

4. Tap **Dismiss**.
   - The banner disappears.

---

## Part 4 — Light and dark theme

1. Open the generation window (any of the steps above).
2. Switch the app theme (Settings → Appearance, or the theme toggle).
3. Confirm the window, the section list, the draft text and the footer are all
   readable in both light and dark.

---

## Part 5 — Keyboard-only (on a device with a keyboard)

1. Open the generation window and start a run.
2. Use **Tab** to move through the controls; **Arrow Up / Down** move between
   sections in the list; **Enter** opens the selected section.
3. **Alt+D** discards, **Alt+R** regenerates, **Alt+S** stops, **Alt+A** accepts.
4. **Esc** on a finished run asks **Close without accepting?** before closing.

---

## What to check at each step

- The window never freezes: the list scrolls and the count climbs while it works.
- Nothing is clipped: every section and the footer buttons are reachable.
- A discarded section stays as an empty section in the document (never removed).
- Text you typed by hand is never overwritten by Accept.
