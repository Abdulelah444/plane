/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it, vi } from "vitest";
// local imports
import {
  PAGE_COMMENT_MARK_EVENT,
  PAGE_COMMENT_MARK_RESULT_EVENT,
  pageCommentMarkPayload,
  parsePageCommentMarkRequest,
  waitForPageCommentMark,
} from "../comment-mark-events";

describe("page comment mark messages", () => {
  it("round-trips a mark request through its payload", () => {
    const payload = pageCommentMarkPayload({ thread_id: "t", quoted_text: "Friday", prefix: "a ", suffix: " b" });

    expect(JSON.parse(payload).type).toBe(PAGE_COMMENT_MARK_EVENT);
    expect(parsePageCommentMarkRequest(payload)).toEqual({
      thread_id: "t",
      quoted_text: "Friday",
      prefix: "a ",
      suffix: " b",
    });
  });

  it("round-trips a spot request with no quote", () => {
    const payload = pageCommentMarkPayload({
      thread_id: "s",
      quoted_text: "",
      prefix: "a ",
      suffix: " b",
      kind: "spot",
    });

    expect(parsePageCommentMarkRequest(payload)).toEqual({
      thread_id: "s",
      quoted_text: "",
      prefix: "a ",
      suffix: " b",
      kind: "spot",
    });
  });

  it("refuses a spot request with no context", () => {
    expect(
      parsePageCommentMarkRequest(JSON.stringify({ type: PAGE_COMMENT_MARK_EVENT, thread_id: "s", kind: "spot" }))
    ).toBeNull();
  });

  it("defaults the context when the client omits it", () => {
    const parsed = parsePageCommentMarkRequest(
      JSON.stringify({ type: PAGE_COMMENT_MARK_EVENT, thread_id: "t", quoted_text: "Friday" })
    );

    expect(parsed).toEqual({ thread_id: "t", quoted_text: "Friday", prefix: "", suffix: "" });
  });

  it("ignores every other stateless message", () => {
    expect(parsePageCommentMarkRequest(JSON.stringify({ type: "lock" }))).toBeNull();
    expect(parsePageCommentMarkRequest(JSON.stringify({ type: "force_close" }))).toBeNull();
    expect(parsePageCommentMarkRequest(JSON.stringify({ type: PAGE_COMMENT_MARK_EVENT }))).toBeNull();
    expect(parsePageCommentMarkRequest("not json")).toBeNull();
  });

  it("names the result message the live server answers with", () => {
    expect(PAGE_COMMENT_MARK_RESULT_EVENT).toBe("page_comment_mark_result");
  });
});

describe("waiting for a mark to reach the document", () => {
  it("answers immediately when the mark is already there", async () => {
    await expect(waitForPageCommentMark(() => true)).resolves.toBe(true);
  });

  it("answers true as soon as the mark appears", async () => {
    let placed = false;
    setTimeout(() => {
      placed = true;
    }, 30);

    await expect(waitForPageCommentMark(() => placed, 2000, 10)).resolves.toBe(true);
  });

  it("answers false when it never appears", async () => {
    const isPlaced = vi.fn(() => false);

    await expect(waitForPageCommentMark(isPlaced, 50, 10)).resolves.toBe(false);
    expect(isPlaced).toHaveBeenCalled();
  });
});
