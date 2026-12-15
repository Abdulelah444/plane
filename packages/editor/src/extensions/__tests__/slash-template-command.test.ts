/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { getSlashCommandFilteredSections } from "../slash-commands/command-items-list";

describe("slash command template item", () => {
  const sectionsFor = (onPickTemplate?: () => Promise<string | null>) =>
    getSlashCommandFilteredSections({
      disabledExtensions: [],
      flaggedExtensions: [],
      onPickTemplate,
    })({ query: "template" });

  it("shows Template when the app wires onPickTemplate", () => {
    const sections = sectionsFor(async () => null);
    const hasTemplate = sections.some((section) => section.items.some((item) => item.key === "template"));
    expect(hasTemplate).toBe(true);
  });

  it("hides Template when no picker is provided", () => {
    const sections = sectionsFor(undefined);
    const hasTemplate = sections.some((section) => section.items.some((item) => item.key === "template"));
    expect(hasTemplate).toBe(false);
  });

  it("runs the command and inserts the chosen HTML", async () => {
    const sections = sectionsFor(async () => '<h2>A</h2><p data-hint="h"></p>');

    const templateItem = sections.flatMap((section) => section.items).find((item) => item.key === "template");
    expect(templateItem).toBeDefined();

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
    const mockEditor = { chain: () => chain };

    await templateItem!.command({
      editor: mockEditor as never,
      range: { from: 4, to: 12 },
    });

    expect(inserted).toEqual(['<h2>A</h2><p data-hint="h"></p>']);
  });
});
