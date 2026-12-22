/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { matchTrigger, mentionToken, replaceTrigger } from "../trigger";

describe("composer trigger detection", () => {
  it("detects a bare @ or / at the caret as an empty query", () => {
    expect(matchTrigger("@", 1)).toEqual({ sigil: "@", query: "", start: 0, end: 1 });
    expect(matchTrigger("/", 1)).toEqual({ sigil: "/", query: "", start: 0, end: 1 });
  });

  it("captures the word being typed after the sigil", () => {
    expect(matchTrigger("/summariz", 9)).toEqual({ sigil: "/", query: "summariz", start: 0, end: 9 });
    expect(matchTrigger("hello @lo", 9)).toEqual({ sigil: "@", query: "lo", start: 6, end: 9 });
  });

  it("only fires at a word boundary and at the caret", () => {
    // A @ or / earlier in a finished word is not a trigger.
    expect(matchTrigger("hi@there", 8)).toBeNull();
    expect(matchTrigger("note the @user", 7)).toBeNull();
    // A trigger followed by whitespace (already committed) is closed.
    expect(matchTrigger("@user ", 6)).toBeNull();
  });

  it("replaces only the trigger token, preserving the rest", () => {
    const trigger = matchTrigger("cc: /sum", 8)!;
    expect(replaceTrigger("cc: /sum", trigger, "Summarize.")).toBe("cc: Summarize.");
  });

  it("uses the short identifier as the mention token when present", () => {
    expect(mentionToken({ title: "Login", label: "OWNIT-12" })).toBe("OWNIT-12");
    expect(mentionToken({ title: "Home page" })).toBe("Home page");
  });
});
