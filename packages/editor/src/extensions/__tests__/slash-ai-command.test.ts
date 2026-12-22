/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { getSlashCommandFilteredSections } from "../slash-commands/command-items-list";

describe("slash command ai item", () => {
  const sectionsFor = (onInlineEdit?: (params: unknown) => Promise<string | null>) =>
    getSlashCommandFilteredSections({
      disabledExtensions: [],
      flaggedExtensions: [],
      onInlineEdit,
    })({ query: "ai" });

  it("shows Ask AI when the app wires onInlineEdit", () => {
    const sections = sectionsFor(async () => null);
    const hasAi = sections.some((section) => section.items.some((item) => item.key === "ai"));
    expect(hasAi).toBe(true);
  });

  it("hides Ask AI when no handler is provided", () => {
    const sections = sectionsFor(undefined);
    const hasAi = sections.some((section) => section.items.some((item) => item.key === "ai"));
    expect(hasAi).toBe(false);
  });

  it("runs the command and inserts the streamed draft", async () => {
    const sections = sectionsFor(async () => "<p>drafted</p>");

    const aiItem = sections.flatMap((section) => section.items).find((item) => item.key === "ai");
    expect(aiItem).toBeDefined();

    const inserted: string[] = [];
    const chain = {
      focus: () => chain,
      deleteRange: (range: unknown) => {
        chain._range = range;
        return chain;
      },
      insertContentAt: (from: number, html: string) => {
        inserted.push(html);
        chain._from = from;
        return chain;
      },
      run: () => {},
      _range: undefined as unknown,
      _from: -1,
    };
    const mockEditor = { chain: () => chain, getText: () => "the document" };

    await aiItem!.command({
      editor: mockEditor as never,
      range: { from: 4, to: 12 },
    });

    expect(inserted).toEqual(["<p>drafted</p>"]);
  });
});
