/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import type { TPageComment } from "@plane/types";
import { countOpenPageThreads } from "../open-thread-count";

const anchored = (id: string, threadId: string, resolvedAt: string | null = null): TPageComment => ({
  id,
  page: "page-1",
  actor: "u1",
  comment_html: "<p>hi</p>",
  comment_stripped: "hi",
  anchors: [
    {
      thread_id: threadId,
      quoted_text: "quote",
      prefix: "",
      suffix: "",
      resolved_at: resolvedAt,
      resolved_by: null,
    },
  ],
  thread_id: threadId,
  resolved_at: null,
  resolved_by: null,
  created_at: "2026-12-29T00:00:00Z",
  updated_at: "2026-12-29T00:00:00Z",
});

const discussion = (id: string, threadId: string, resolvedAt: string | null = null): TPageComment => ({
  id,
  page: "page-1",
  actor: "u1",
  comment_html: "<p>hi</p>",
  comment_stripped: "hi",
  anchors: [],
  thread_id: threadId,
  resolved_at: resolvedAt,
  resolved_by: null,
  created_at: "2026-12-29T00:00:00Z",
  updated_at: "2026-12-29T00:00:00Z",
});

describe("countOpenPageThreads", () => {
  it("counts anchored and thread-id-only threads, open only", () => {
    const comments = [
      anchored("c1", "a1"),
      anchored("c2", "a2", "2026-12-29T01:00:00Z"),
      discussion("c3", "g1"),
      discussion("c4", "g2", "2026-12-29T01:00:00Z"),
    ];
    expect(countOpenPageThreads(comments)).toBe(2);
  });

  it("counts a spot-anchored thread as open and excludes it once resolved", () => {
    const spot = (id: string, threadId: string, resolvedAt: string | null = null): TPageComment => ({
      ...anchored(id, threadId, resolvedAt),
      anchors: [
        {
          thread_id: threadId,
          kind: "spot",
          quoted_text: "",
          prefix: "before",
          suffix: "after",
          resolved_at: resolvedAt,
          resolved_by: null,
        },
      ],
    });
    const comments = [spot("c1", "s1"), spot("c2", "s2", "2026-12-29T01:00:00Z"), anchored("c3", "r1")];
    expect(countOpenPageThreads(comments)).toBe(2);
  });

  it("groups replies under their thread", () => {
    const comments = [discussion("c1", "g1"), discussion("c2", "g1"), discussion("c3", "g1", "2026-12-29T01:00:00Z")];
    // A reply carries the resolved state too, so the thread stays resolved.
    expect(countOpenPageThreads(comments)).toBe(0);
  });
});
