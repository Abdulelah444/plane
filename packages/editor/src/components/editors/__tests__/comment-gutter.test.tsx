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
import { collectCommentGutterItems, sortGutterBubbles } from "@/helpers/comment-gutter";
import type { TCommentGutterBubble } from "@/helpers/comment-gutter";
import { CommentGutter } from "../comment-gutter";
import { CommentThreadClickHandler } from "../comment-thread-click-handler";

let editor: Editor | undefined;
let container: HTMLDivElement | undefined;

const CONTENT =
  '<p><mark data-comment-thread-id="range-1">first quoted range</mark> then ' +
  '<comment-spot data-comment-thread-id="spot-1"></comment-spot>a spot line, and ' +
  '<mark data-comment-thread-id="range-2">later</mark> <mark data-comment-thread-id="range-1">again</mark></p>';

const createEditor = (content = CONTENT) => {
  container = document.createElement("div");
  container.className = "editor-container";
  container.getBoundingClientRect = () => ({
    top: 0,
    left: 0,
    width: 900,
    height: 400,
    bottom: 400,
    right: 900,
    x: 0,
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
  dom.getBoundingClientRect = () => ({
    top: 10,
    left: 20,
    width: 900,
    height: 400,
    bottom: 410,
    right: 920,
    x: 20,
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
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(
      <CommentGutter
        editor={instance}
        onCommentThreadClick={vi.fn()}
        label="Comment"
        getThreadLabel={(threadId) => (threadId === "range-1" ? "Comment by Ada" : undefined)}
      />
    );

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    expect(bubbles[0].getAttribute("aria-label")).toBe("Comment by Ada");
    expect(bubbles[1].getAttribute("aria-label")).toBe("Comment");
    expect(bubbles[0].tagName).toBe("BUTTON");
  });

  it("syncs hover between a bubble and its text range", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    const onHover = vi.fn();
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} onCommentThreadHover={onHover} />);

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    fireEvent.mouseEnter(bubbles[0]);
    const mark = instance.view.dom.querySelector('mark[data-comment-thread-id="range-1"]')!;
    expect(mark.classList.contains("comment-thread-active")).toBe(true);
    expect(bubbles[0].classList.contains("comment-thread-active")).toBe(true);
    expect(onHover).toHaveBeenCalledWith("range-1");

    fireEvent.mouseLeave(bubbles[0]);
    expect(mark.classList.contains("comment-thread-active")).toBe(false);
    expect(onHover).toHaveBeenCalledWith(null);

    // Hovering the text marks its bubble.
    fireEvent.mouseOver(mark);
    expect(bubbles[0].classList.contains("comment-thread-active")).toBe(true);
    expect(onHover).toHaveBeenCalledWith("range-1");
  });

  it("marks the thread open in the host pane as current", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    render(<CommentGutter editor={instance} onCommentThreadClick={vi.fn()} activeThreadId="spot-1" />);

    const bubbles = screen.getAllByTestId("comment-gutter-bubble");
    expect(bubbles[1].classList.contains("comment-thread-active")).toBe(true);
    expect(bubbles[1].getAttribute("aria-current")).toBe("true");
    expect(bubbles[0].getAttribute("aria-current")).toBeNull();
  });

  it("renders one clickable bubble per thread for marks and spots", () => {
    const instance = createEditor();
    stubTops(instance, { "range-1": 50, "spot-1": 90, "range-2": 130 });
    const onClick = vi.fn();

    render(<CommentGutter editor={instance} onCommentThreadClick={onClick} label="Comment" />);
    const bubbles = screen.getAllByTestId("comment-gutter-bubble");

    expect(bubbles.map((bubble) => bubble.getAttribute("data-thread-id"))).toEqual(["range-1", "spot-1", "range-2"]);
    expect(screen.getByTestId("comment-gutter")).toBeTruthy();
    // Bubbles are aligned to their first line.
    expect(bubbles.map((bubble) => (bubble as HTMLElement).style.top)).toEqual(["50px", "90px", "130px"]);

    fireEvent.click(bubbles[1]);
    expect(onClick).toHaveBeenCalledWith("spot-1");
  });

  it("dims a bubble for a resolved thread", async () => {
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
    expect(bubbles[0].classList.contains("comment-thread-resolved")).toBe(true);
    expect(bubbles[1].classList.contains("comment-thread-resolved")).toBe(false);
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
