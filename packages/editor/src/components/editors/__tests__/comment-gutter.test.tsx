/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
// local imports
import { CommentMark, CommentSpot } from "@/extensions/comment";
import { collectCommentGutterItems, placeGutterCards, sortGutterBubbles } from "@/helpers/comment-gutter";
import type { TCommentGutterBubble } from "@/helpers/comment-gutter";
import { CommentGutter } from "../comment-gutter";
import { CommentThreadClickHandler } from "../comment-thread-click-handler";
import { CommentThreadHoverPopover } from "../comment-thread-hover-popover";

let editor: Editor | undefined;
let container: HTMLDivElement | undefined;
let containerWidth = 1200;
let containerLeft = 0;
let viewportWidth = 1440;
let pmContentWidth = 720;

const CONTENT =
  '<p><mark data-comment-thread-id="range-1">first quoted range</mark> then ' +
  '<comment-spot data-comment-thread-id="spot-1"></comment-spot>a spot line, and ' +
  '<mark data-comment-thread-id="range-2">later</mark> <mark data-comment-thread-id="range-1">again</mark></p>';

const createEditor = (content = CONTENT) => {
  container = document.createElement("div");
  container.className = "editor-container";
  container.getBoundingClientRect = () => ({
    top: 0,
    left: containerLeft,
    width: containerWidth,
    height: 400,
    bottom: 400,
    right: containerLeft + containerWidth,
    x: containerLeft,
    y: 0,
    toJSON: () => ({}),
  });
  document.body.appendChild(container);
  editor = new Editor({
    element: container,
    content,
    extensions: [StarterKit, CommentMark, CommentSpot],
  });
  const dom = editor.view.dom;
  dom.style.setProperty("--editor-content-width", `${pmContentWidth}px`);
  dom.getBoundingClientRect = () => ({
    top: 10,
    left: containerLeft + 20,
    width: 900,
    height: 400,
    bottom: 410,
    right: containerLeft + 920,
    x: containerLeft + 20,
    y: 10,
    toJSON: () => ({}),
  });
  return editor;
};

const threadPositions = (instance: Editor): Record<string, number> => {
  const positions: Record<string, number> = {};
  instance.state.doc.descendants((node, pos) => {
    if (node.type.name === "commentSpot") {
      positions[node.attrs.threadId as string] = pos;
    } else if (node.isText) {
      for (const mark of node.marks) {
        if (mark.type.name === "comment" && !(mark.attrs.threadId in positions)) {
          positions[mark.attrs.threadId as string] = pos;
        }
      }
    }
    return undefined;
  });
  return positions;
};

/** Stub the view's line coordinates from a per-thread top map. */
const stubTops = (instance: Editor, tops: Record<string, number>) => {
  const positions = threadPositions(instance);
  const byPos = new Map<number, number>();
  for (const [threadId, top] of Object.entries(tops)) {
    if (positions[threadId] !== undefined) byPos.set(positions[threadId], top);
  }
  instance.view.coordsAtPos = ((pos: number) => {
    const top = byPos.get(pos) ?? 0;
    return { top, bottom: top + 20, left: 0, right: 0 };
  }) as typeof instance.view.coordsAtPos;
};

beforeEach(() => {
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
  containerWidth = 1024;
  containerLeft = 0;
  viewportWidth = 1440;
  pmContentWidth = 720;
  Object.defineProperty(document.documentElement, "clientWidth", { configurable: true, get: () => viewportWidth });
});

afterEach(() => {
  cleanup();
  editor?.destroy();
  editor = undefined;
  container?.remove();
  container = undefined;
});

describe("collectCommentGutterItems", () => {
  it("lists one bubble per thread for both marks and spots, in document order", () => {
    const instance = createEditor();
    const items = collectCommentGutterItems(instance.state.doc);

    // range-1 appears twice but gets one bubble, at its first range.
    expect(items.map((item) => `${item.threadId}:${item.kind}`)).toEqual([
      "range-1:range",
      "spot-1:spot",
      "range-2:range",
    ]);
    const positions = threadPositions(instance);
    expect(items.map((item) => item.pos)).toEqual([positions["range-1"], positions["spot-1"], positions["range-2"]]);
  });

  it("marks resolved threads in the list", () => {
    const instance = createEditor();
    const items = collectCommentGutterItems(instance.state.doc, { resolvedThreadIds: ["spot-1"] });

    expect(items.find((item) => item.threadId === "spot-1")?.resolved).toBe(true);
    expect(items.find((item) => item.threadId === "range-1")?.resolved).toBe(false);
  });

  it("sorts bubbles by line, keeping document order within a line", () => {
    const bubbles: TCommentGutterBubble[] = [
      { threadId: "b", pos: 5, kind: "range", resolved: false, top: 100 },
      { threadId: "a", pos: 2, kind: "range", resolved: false, top: 40 },
      { threadId: "c", pos: 9, kind: "spot", resolved: false, top: 40 },
    ];

    expect(sortGutterBubbles(bubbles).map((bubble) => bubble.threadId)).toEqual(["a", "c", "b"]);
  });
});

describe("CommentGutter", () => {
  it("labels bubbles with the per-thread accessible name when given one", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 300, "range-2": 130 });
    render(
      <CommentGutter
        editor={instance}
        onCommentThreadClick={vi.fn()}
        label="Comment"
        getThreadLabel={(threadId) => (threadId === "range-1" ? "Comment by Ada" : undefined)}
      />
    );

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    const cardButton = (threadId: string) =>
      bubbles.find((bubble) => bubble.getAttribute("data-thread-id") === threadId)!.querySelector("button")!;
    expect(cardButton("range-1").getAttribute("aria-label")).toBe("Comment by Ada");
    expect(cardButton("spot-1").getAttribute("aria-label")).toBe("Comment");
    expect(cardButton("range-1").tagName).toBe("BUTTON");
  });

  it("syncs hover between a bubble and its text range", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    const onHover = vi.fn();
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} onCommentThreadHover={onHover} />);

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    fireEvent.mouseEnter(bubbles.find((bubble) => bubble.getAttribute("data-thread-id") === "range-1")!);
    const mark = instance.view.dom.querySelector('mark[data-comment-thread-id="range-1"]')!;
    expect(mark.classList.contains("comment-thread-active")).toBe(true);
    expect(
      bubbles
        .find((bubble) => bubble.getAttribute("data-thread-id") === "range-1")!
        .classList.contains("comment-thread-active")
    ).toBe(true);
    expect(onHover).toHaveBeenCalledWith("range-1");

    fireEvent.mouseLeave(bubbles.find((bubble) => bubble.getAttribute("data-thread-id") === "range-1")!);
    expect(mark.classList.contains("comment-thread-active")).toBe(false);
    expect(onHover).toHaveBeenCalledWith(null);

    // Hovering the text marks its bubble.
    fireEvent.mouseOver(mark);
    expect(
      bubbles
        .find((bubble) => bubble.getAttribute("data-thread-id") === "range-1")!
        .classList.contains("comment-thread-active")
    ).toBe(true);
    expect(onHover).toHaveBeenCalledWith("range-1");
  });

  it("marks the thread open in the host pane as current", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 300, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} activeThreadId="spot-1" />);

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    const spot = bubbles.find((bubble) => bubble.getAttribute("data-thread-id") === "spot-1")!;
    expect(spot.classList.contains("comment-thread-active")).toBe(true);
    expect(spot.querySelector("button")!.getAttribute("aria-current")).toBe("true");
    expect(bubbles[0].querySelector("button")!.getAttribute("aria-current")).toBeNull();
  });

  it("renders one clickable bubble per thread for marks and spots", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 300, "range-2": 130 });
    const onClick = vi.fn();

    render(<CommentGutter editor={instance} onCommentThreadClick={onClick} label="Comment" />);
    const bubbles = screen.getAllByTestId("comment-gutter-bubble");

    expect(bubbles.map((bubble) => bubble.getAttribute("data-thread-id"))).toEqual(["range-1", "range-2", "spot-1"]);
    expect(screen.getByTestId("comment-gutter")).toBeTruthy();
    // Bubbles are aligned to their first line.
    expect(bubbles.map((bubble) => (bubble as HTMLElement).style.top)).toEqual(["50px", "130px", "300px"]);

    fireEvent.click(bubbles[2].querySelector("button")!);
    expect(onClick).toHaveBeenCalledWith("spot-1");
  });

  it("drops a resolved thread from the margin (its highlight stays)", async () => {
    const instance = createEditor(
      '<p><mark data-comment-thread-id="t-1">a</mark> <comment-spot data-comment-thread-id="t-2"></comment-spot>b</p>'
    );
    stubTops(instance, { "t-1": 20, "t-2": 60 });

    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);
    await act(async () => {
      // Resolve through the same DOM class the helper sets.
      instance.view.dom.querySelectorAll<HTMLElement>("[data-comment-thread-id]").forEach((anchor) => {
        if (anchor.getAttribute("data-comment-thread-id") === "t-1") {
          anchor.classList.add("comment-thread-resolved");
        }
      });
      // A transaction makes the gutter re-measure.
      instance.view.dispatch(instance.state.tr);
      await new Promise((resolve) => setTimeout(resolve, 20));
    });

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    expect(bubbles.map((bubble) => bubble.getAttribute("data-thread-id"))).toEqual(["t-2"]);
  });

  it("re-sorts the bubbles when the lines move (scroll or selection)", async () => {
    const instance = createEditor();
    // Initially t-2's line is above t-1's.
    stubTops(instance, { "range-1": 130, "spot-1": 90, "range-2": 50 });
    const onClick = vi.fn();
    render(<CommentGutter editor={instance} onCommentThreadClick={onClick} label="Comment" />);

    const ids = () =>
      screen.getAllByTestId("comment-gutter-bubble").map((bubble) => bubble.getAttribute("data-thread-id"));
    expect(ids()).toEqual(["range-2", "spot-1", "range-1"]);

    // Lines change (as they do when the page scrolls) and a scroll event arrives.
    stubTops(instance, { "range-1": 40, "spot-1": 90, "range-2": 130 });
    await act(async () => {
      window.dispatchEvent(new Event("scroll"));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(ids()).toEqual(["range-1", "spot-1", "range-2"]);

    // A selection change re-measures too: swap the lines again and move the caret.
    stubTops(instance, { "range-1": 130, "spot-1": 90, "range-2": 50 });
    await act(async () => {
      instance.commands.setTextSelection(3);
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(ids()).toEqual(["range-2", "spot-1", "range-1"]);
  });

  it("opens threads as cards in the right margin with the collapsed card body", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(
      <CommentGutter
        editor={instance}
        onCommentThreadClick={vi.fn()}
        renderCard={(threadId) => <span data-testid={`card-body-${threadId}`}>{threadId}</span>}
      />
    );

    const cards = screen.getAllByTestId("comment-gutter-bubble");
    expect(cards.map((card) => card.getAttribute("data-layout"))).toEqual(["card", "card", "card"]);
    expect(cards[0].style.left).toBe("756px"); // 20px pm offset + 720px content width + 16px gap
    expect(screen.getByTestId("card-body-range-1")).toBeTruthy();
    expect(screen.getByTestId("comment-gutter").getAttribute("data-layout")).toBe("card");
  });

  it("stacks cards so they never overlap, and the active card holds its exact line", () => {
    const instance = createEditor(
      '<p><mark data-comment-thread-id="t-1">one</mark> <mark data-comment-thread-id="t-2">two</mark> <mark data-comment-thread-id="t-3">three</mark></p>'
    );
    // Three adjacent lines, 24px apart; cards are ~72px tall in this environment.
    stubTops(instance, { "t-1": 40, "t-2": 64, "t-3": 88 });
    const { rerender } = render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);

    const topOf = (threadId: string) =>
      parseFloat(
        screen.getAllByTestId("comment-gutter-bubble").find((card) => card.getAttribute("data-thread-id") === threadId)!
          .style.top
      );
    // Close threads stack downward in document order: none overlap.
    const t1 = topOf("t-1");
    const t2 = topOf("t-2");
    const t3 = topOf("t-3");
    expect(t1).toBe(40);
    expect(t2).toBeGreaterThanOrEqual(t1 + 72);
    expect(t3).toBeGreaterThanOrEqual(t2 + 72);

    // Activating the last thread moves it to its exact line; the others flow around it.
    rerender(
      <CommentGutter editor={instance} onCommentThreadClick={vi.fn()} activeThreadId="t-2" expandedThreadId="t-2" />
    );
    // The active one holds its exact line, and none overlap: the others
    // stack downward in document order from there.
    expect(topOf("t-2")).toBe(64);
    expect(topOf("t-1")).toBeGreaterThanOrEqual(64 + 72);
    expect(topOf("t-3")).toBeGreaterThanOrEqual(topOf("t-1") + 72);
  });

  it("falls back to a small marker with a count when there is no room for cards", () => {
    containerWidth = 400;
    viewportWidth = 420;
    const instance = createEditor();
    // Two threads on the same line: one marker with a count of 2.
    stubTops(instance, { "range-1": 50, "spot-1": 52, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);

    const markers = screen.getAllByTestId("comment-gutter-bubble");
    expect(markers.every((marker) => marker.getAttribute("data-layout") === "marker")).toBe(true);
    expect(markers).toHaveLength(2);
    expect(screen.getByTestId("comment-gutter-marker-count").textContent).toBe("2");
    expect(screen.getByTestId("comment-gutter").getAttribute("data-layout")).toBe("marker");
  });

  it("keeps the narrow-window marker in the right margin, never on the left", () => {
    containerWidth = 400;
    viewportWidth = 420;
    const instance = createEditor('<p><mark data-comment-thread-id="t-1">quoted</mark></p>');
    stubTops(instance, { "t-1": 50 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);

    const marker = screen.getByTestId("comment-gutter-bubble");
    const left = parseFloat((marker as HTMLElement).style.left);
    // The marker clamps to the right edge of the text column, never the left margin.
    expect(left).toBeGreaterThan(containerWidth / 2);
    expect(left).toBeLessThanOrEqual(containerWidth - 22);
  });

  it("always uses markers in marker-only mode, even with a wide viewport", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} markerOnly />);

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    expect(bubbles.every((bubble) => bubble.getAttribute("data-layout") === "marker")).toBe(true);
    expect(screen.getByTestId("comment-gutter").getAttribute("data-layout")).toBe("marker");
  });

  it("measures room in viewport coordinates when the editor sits inside a narrow column", () => {
    // A work item description occupies a column in the middle of a wide window:
    // the container is narrow, and the window's right edge is what the card
    // would have to overflow into. Here the card still fits.
    containerLeft = 200;
    containerWidth = 800;
    viewportWidth = 1440;
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);
    expect(screen.getAllByTestId("comment-gutter-bubble").every((b) => b.getAttribute("data-layout") === "card")).toBe(
      true
    );

    // Shrink the window so the content's right edge leaves no room: markers.
    cleanup();
    viewportWidth = 900;
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);
    expect(screen.getByTestId("comment-gutter").getAttribute("data-layout")).toBe("marker");
  });

  it("ignores a full-width block (a table) when measuring room for cards", () => {
    const instance = createEditor();
    const dom = instance.view.dom;
    // Every block sits in the 720px text column except a full-width table that
    // spans the whole editor, out to the window edge.
    for (const child of Array.from(dom.children) as HTMLElement[]) {
      child.getBoundingClientRect = () =>
        ({
          top: 0,
          left: 485,
          width: 720,
          height: 20,
          bottom: 20,
          right: 1205,
          x: 485,
          y: 0,
          toJSON: () => ({}),
        }) as DOMRect;
    }
    const table = document.createElement("div");
    table.className = "table-wrapper editor-full-width-block";
    table.getBoundingClientRect = () =>
      ({
        top: 0,
        left: 259,
        width: 1172,
        height: 20,
        bottom: 20,
        right: 1431,
        x: 259,
        y: 0,
        toJSON: () => ({}),
      }) as DOMRect;
    dom.appendChild(table);
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} />);

    expect(screen.getAllByTestId("comment-gutter-bubble").every((b) => b.getAttribute("data-layout") === "card")).toBe(
      true
    );
    expect(screen.getByTestId("comment-gutter").getAttribute("data-layout")).toBe("card");
  });

  it("renders a draft thread as a composer card without the clickable button shell", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    const onClick = vi.fn();
    render(
      <CommentGutter
        editor={instance}
        onCommentThreadClick={onClick}
        renderCard={(threadId) => <span data-testid={`card-body-${threadId}`}>{threadId}</span>}
        isDraftThread={(threadId) => threadId === "spot-1"}
        expandedThreadId="spot-1"
      />
    );

    const cards = screen.getAllByTestId("comment-gutter-bubble");
    const draft = cards.find((card) => card.getAttribute("data-thread-id") === "spot-1")!;
    expect(draft.getAttribute("data-draft")).toBe("true");
    expect(draft.querySelector("button")).toBeNull();
    expect(screen.getByTestId("comment-gutter-draft-card")).toBeTruthy();
    expect(screen.getByTestId("card-body-spot-1")).toBeTruthy();
    // A posted thread's card keeps its button.
    const posted = cards.find((card) => card.getAttribute("data-thread-id") === "range-1")!;
    expect(posted.querySelector("button")).toBeTruthy();
  });

  it("ignores a space typed in the card's composer (the browser's button click)", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    const onClick = vi.fn();
    render(
      <CommentGutter
        editor={instance}
        onCommentThreadClick={onClick}
        expandedThreadId="range-1"
        renderCard={(threadId) => (
          <div data-testid={`composer-${threadId}`} contentEditable tabIndex={0} suppressContentEditableWarning />
        )}
      />
    );

    const card = screen
      .getAllByTestId("comment-gutter-bubble")
      .find((candidate) => candidate.getAttribute("data-thread-id") === "range-1")!;
    const button = card.querySelector("button")!;
    const composer = screen.getByTestId("composer-range-1");

    // A real click on the bubble opens the thread.
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledWith("range-1");
    onClick.mockClear();

    // The space the user typed in the composer activates the button in a
    // browser; while the composer holds focus that is not a card click.
    composer.focus();
    expect(document.activeElement).toBe(composer);
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("hides the whole gutter when the host switch is off, leaving highlights", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} hidden />);

    expect(screen.queryByTestId("comment-gutter")).toBeNull();
    // The document's rendered anchors are untouched.
    expect(instance.view.dom.querySelectorAll("mark[data-comment-thread-id]").length).toBe(3);
    expect(instance.view.dom.querySelectorAll("comment-spot").length).toBe(1);
  });
});

describe("placeGutterCards", () => {
  it("keeps non-overlapping lines at their line and stacks overlaps downward", () => {
    const placed = placeGutterCards(
      [
        { threadId: "a", pos: 1, kind: "range", resolved: false, top: 100 },
        { threadId: "b", pos: 2, kind: "range", resolved: false, top: 104 },
        { threadId: "c", pos: 3, kind: "range", resolved: false, top: 300 },
      ],
      { a: 80, b: 60, c: 60 }
    );
    const byId = Object.fromEntries(placed.map((card) => [card.threadId, card.placedTop]));
    expect(byId.a).toBe(100);
    expect(byId.b).toBe(188);
    expect(byId.c).toBe(300);
  });

  it("places the active card first so it holds its exact line", () => {
    const placed = placeGutterCards(
      [
        { threadId: "a", pos: 1, kind: "range", resolved: false, top: 100 },
        { threadId: "b", pos: 2, kind: "range", resolved: false, top: 110 },
      ],
      { a: 80, b: 80 },
      "b"
    );
    const byId = Object.fromEntries(placed.map((card) => [card.threadId, card.placedTop]));
    expect(byId.b).toBe(110);
    expect(byId.a).toBe(110 + 80 + 8);
  });
});

describe("CommentThreadClickHandler", () => {
  it("calls the host on a mark click and flashes the anchor without a dialog", () => {
    const instance = createEditor(
      '<p><mark data-comment-thread-id="t-1">quoted</mark> and <comment-spot data-comment-thread-id="t-2"></comment-spot>spot</p>'
    );
    const onClick = vi.fn();
    render(<CommentThreadClickHandler editor={instance} onCommentThreadClick={onClick} />);

    const mark = instance.view.dom.querySelector('mark[data-comment-thread-id="t-1"]')!;
    fireEvent.click(mark);
    expect(onClick).toHaveBeenCalledWith("t-1");
    expect(mark.classList.contains("comment-thread-flash")).toBe(true);
    expect(document.querySelector('[role="dialog"]')).toBeNull();

    const spot = instance.view.dom.querySelector('comment-spot[data-comment-thread-id="t-2"]')!;
    fireEvent.click(spot);
    expect(onClick).toHaveBeenCalledWith("t-2");
    expect(onClick).toHaveBeenCalledTimes(2);
  });
});

describe("CommentThreadHoverPopover", () => {
  it("reports the hovered thread with its rect after the delay, and null on leave", async () => {
    vi.useFakeTimers();
    try {
      const instance = createEditor(
        '<p><mark data-comment-thread-id="t-1">quoted</mark> and <comment-spot data-comment-thread-id="t-2"></comment-spot>spot</p>'
      );
      const onHoverDetail = vi.fn();
      render(<CommentThreadHoverPopover editor={instance} onCommentThreadHoverDetail={onHoverDetail} />);

      const mark = instance.view.dom.querySelector('mark[data-comment-thread-id="t-1"]')!;
      mark.getBoundingClientRect = () =>
        ({
          top: 100,
          left: 50,
          width: 80,
          height: 20,
          bottom: 120,
          right: 130,
          x: 50,
          y: 100,
          toJSON: () => ({}),
        }) as DOMRect;

      fireEvent.mouseOver(mark, { clientX: 60, clientY: 110 });
      // Nothing before the 300 ms delay.
      expect(onHoverDetail).not.toHaveBeenCalled();
      await act(async () => {
        vi.advanceTimersByTime(300);
      });
      expect(onHoverDetail).toHaveBeenCalledTimes(1);
      const detail = onHoverDetail.mock.calls[0][0];
      expect(detail.threadId).toBe("t-1");
      expect(detail.rect.top).toBe(100);
      expect(detail.threadIds).toContain("t-1");

      // Leaving reports null.
      fireEvent.mouseOut(mark);
      expect(onHoverDetail).toHaveBeenLastCalledWith(null);
    } finally {
      vi.useRealTimers();
    }
  });

  it("lists every thread whose highlight overlaps the pointer", async () => {
    vi.useFakeTimers();
    try {
      const instance = createEditor(
        '<p><mark data-comment-thread-id="t-1">one</mark> <mark data-comment-thread-id="t-2">two</mark></p>'
      );
      const onHoverDetail = vi.fn();
      render(<CommentThreadHoverPopover editor={instance} onCommentThreadHoverDetail={onHoverDetail} />);

      // Both marks overlap the same point.
      instance.view.dom.querySelectorAll<HTMLElement>("mark").forEach((mark) => {
        mark.getBoundingClientRect = () =>
          ({
            top: 100,
            left: 50,
            width: 80,
            height: 20,
            bottom: 120,
            right: 130,
            x: 50,
            y: 100,
            toJSON: () => ({}),
          }) as DOMRect;
      });

      const first = instance.view.dom.querySelector('mark[data-comment-thread-id="t-1"]')!;
      fireEvent.mouseOver(first, { clientX: 60, clientY: 110 });
      await act(async () => {
        vi.advanceTimersByTime(300);
      });
      const detail = onHoverDetail.mock.calls[0][0];
      expect(detail.threadIds).toEqual(["t-1", "t-2"]);
    } finally {
      vi.useRealTimers();
    }
  });
});
