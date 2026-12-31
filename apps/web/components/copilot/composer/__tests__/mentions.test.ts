/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import type { TSearchResponse } from "@plane/types";
import {
  mentionKey,
  mentionsFromSearchResponse,
  mentionToContextItem,
  uniqueMentions,
  type TCopilotMention,
} from "../mentions";

describe("copilot mentions", () => {
  it("turns a mention into a screen-context input with its summary spread", () => {
    const context = mentionToContextItem({
      kind: "work_item",
      id: "wi-1",
      title: "Login",
      label: "OWNIT-12",
      summary: { identifier: "OWNIT-12", project_id: "p-1" },
    });
    expect(context).toEqual({
      type: "work_item",
      id: "wi-1",
      title: "Login",
      identifier: "OWNIT-12",
      project_id: "p-1",
    });
  });

  it("maps an entity-search response into ordered mentions", () => {
    const response: TSearchResponse = {
      issue: [
        {
          id: "i-1",
          name: "Login",
          sequence_id: 12,
          project__identifier: "OWNIT",
          project_id: "p-1",
          priority: "high",
          state_id: null,
          type_id: null,
        },
      ],
      cycle: [
        {
          id: "c-1",
          name: "Sprint 1",
          project_id: "p-1",
          project__identifier: "OWNIT",
          status: "current",
          workspace__slug: "acme",
        },
      ],
      module: [
        {
          id: "m-1",
          name: "Auth",
          project_id: "p-1",
          project__identifier: "OWNIT",
          status: "in-progress",
          workspace__slug: "acme",
        },
      ],
      page: [{ id: "pg-1", name: "Spec", projects__id: ["p-1"], logo_props: undefined, workspace__slug: "acme" }],
      project: [
        { id: "p-1", name: "Ownit", identifier: "OWNIT", logo_props: { in_use: "icon" }, workspace__slug: "acme" },
      ],
      user_mention: [
        {
          member__id: "u-1",
          member__display_name: "Ada Lovelace",
          member__avatar_url: "",
          member__email: "ada@example.com",
        },
      ],
    };

    const mentions = mentionsFromSearchResponse(response);

    const workItem = mentions.find((mention) => mention.kind === "work_item");
    expect(workItem).toMatchObject({ id: "i-1", title: "Login", label: "OWNIT-12" });
    expect(workItem?.summary).toMatchObject({ identifier: "OWNIT-12", project_id: "p-1" });

    const member = mentions.find((mention) => mention.kind === "member");
    expect(member).toMatchObject({ id: "u-1", title: "Ada Lovelace" });

    expect(mentions.find((mention) => mention.kind === "page")).toMatchObject({ id: "pg-1", title: "Spec" });
    expect(mentions.find((mention) => mention.kind === "cycle")).toMatchObject({ id: "c-1", label: "OWNIT" });
    expect(mentions.find((mention) => mention.kind === "module")).toMatchObject({ id: "m-1", label: "OWNIT" });
    expect(mentions.find((mention) => mention.kind === "project")).toMatchObject({ id: "p-1", label: "OWNIT" });
  });

  it("deduplicates mentions by kind:id", () => {
    const a: TCopilotMention = { kind: "work_item", id: "i-1", title: "Login" };
    const b: TCopilotMention = { kind: "work_item", id: "i-1", title: "Login (dup)" };
    expect(uniqueMentions([a, b])).toEqual([a]);
    expect(mentionKey(a)).toBe("work_item:i-1");
  });
});
