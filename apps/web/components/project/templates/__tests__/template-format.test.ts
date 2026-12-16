/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import {
  assignSectionKeys,
  defaultBlock,
  describeBlock,
  parseTemplateFile,
  slugify,
  templateFileName,
  templateToFile,
} from "../template-format";

const SEED = {
  name: "Module design document",
  kind: "task",
  description: "The ten-part plan for one module.",
  rules: "Use only the source document.",
  sections: [
    { key: "what", heading: "What it is", prompt: "Three lines.", blocks: [{ type: "prose", exact_lines: 3 }] },
    {
      key: "tests",
      heading: "Tests",
      prompt: "One test per request.",
      blocks: [
        {
          type: "table",
          columns: [
            { key: "request", label: "Request", ref: "requests.id" },
            { key: "name", label: "Test name" },
          ],
        },
      ],
      coverage: ["each request has a tests row"],
    },
    { key: "open", heading: "Open questions", source: "collected", collector: "open_items" },
  ],
};

describe("slugify / keys", () => {
  it("slugifies headings", () => {
    expect(slugify("What it is")).toBe("what-it-is");
    expect(slugify("  Needs & gives  ")).toBe("needs-gives");
    expect(slugify("")).toBe("section");
  });

  it("derives keys and suffixes duplicates", () => {
    const keyed = assignSectionKeys<{ heading: string; key?: string }>([
      { heading: "Tasks" },
      { heading: "Tasks" },
      { heading: "Tasks" },
    ]);
    expect(keyed.map((s) => s.key)).toEqual(["tasks", "tasks-2", "tasks-3"]);
  });

  it("keeps an existing stable key", () => {
    const keyed = assignSectionKeys<{ heading: string; key?: string }>([{ key: "what", heading: "Renamed heading" }]);
    expect(keyed[0].key).toBe("what");
  });

  it("deduplicates an explicitly repeated key", () => {
    const keyed = assignSectionKeys<{ heading: string; key?: string }>([
      { key: "same", heading: "A" },
      { key: "same", heading: "B" },
    ]);
    expect(keyed.map((s) => s.key)).toEqual(["same", "same-2"]);
  });
});

describe("defaultBlock / describeBlock", () => {
  it("describes each block type", () => {
    expect(describeBlock(defaultBlock("prose", 0))).toBe("Prose");
    expect(describeBlock(defaultBlock("table", 0))).toBe("Table · 1 column");
    expect(describeBlock(defaultBlock("cards", 0))).toBe("Cards · 1 field");
    expect(describeBlock({ type: "table", columns: [], min_rows: 5 })).toBe("Table · 0 columns · at least 5 rows");
  });
});

describe("parseTemplateFile", () => {
  it("accepts the shipped seed file shape", () => {
    const result = parseTemplateFile(JSON.stringify(SEED));
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.template.name).toBe("Module design document");
    expect(result.template.rules).toBe("Use only the source document.");
    expect(result.template.sections).toHaveLength(3);
    expect(result.template.sections[2].source).toBe("collected");
  });

  it("reports invalid JSON with a line number", () => {
    const result = parseTemplateFile('{\n  "name": "x",\n  oops\n}');
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors[0].line).toBe(3);
    expect(result.errors[0].message).toContain("Invalid JSON");
  });

  it("rejects a missing name, pointing at its line", () => {
    const result = parseTemplateFile('{\n  "kind": "task",\n  "sections": [{"heading": "A"}]\n}');
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.path === "name")).toBe(true);
  });

  it("rejects a bad kind", () => {
    const result = parseTemplateFile(JSON.stringify({ name: "x", kind: "module", sections: [{ heading: "A" }] }));
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.path === "kind")).toBe(true);
  });

  it("rejects duplicate headings", () => {
    const result = parseTemplateFile(
      JSON.stringify({ name: "x", sections: [{ heading: "Tasks" }, { heading: "Tasks" }] })
    );
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.message.includes("Duplicate heading"))).toBe(true);
  });

  it("rejects duplicate keys", () => {
    const result = parseTemplateFile(
      JSON.stringify({
        name: "x",
        sections: [
          { key: "a", heading: "A" },
          { key: "a", heading: "B" },
        ],
      })
    );
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.message.includes("Duplicate section key"))).toBe(true);
  });

  it("rejects an over-long placeholder with the numbers", () => {
    const long = "x".repeat(141);
    const result = parseTemplateFile(JSON.stringify({ name: "x", sections: [{ heading: "A", placeholder: long }] }));
    expect(result.ok).toBe(false);
    if (result.ok) return;
    const error = result.errors.find((e) => e.path.endsWith(".placeholder"));
    expect(error?.message).toContain("141");
    expect(error?.message).toContain("140");
  });

  it("rejects an unknown block type naming the known ones", () => {
    const result = parseTemplateFile(
      JSON.stringify({ name: "x", sections: [{ heading: "A", blocks: [{ type: "grid" }] }] })
    );
    expect(result.ok).toBe(false);
    if (result.ok) return;
    const error = result.errors.find((e) => e.path.endsWith(".type"));
    expect(error?.message).toContain("grid");
    expect(error?.message).toContain("table");
  });

  it("rejects a table without columns", () => {
    const result = parseTemplateFile(
      JSON.stringify({ name: "x", sections: [{ heading: "A", blocks: [{ type: "table" }] }] })
    );
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.path.includes(".columns"))).toBe(true);
  });

  it("fills a missing key from the heading", () => {
    const result = parseTemplateFile(JSON.stringify({ name: "x", sections: [{ heading: "Done means" }] }));
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.template.sections[0].key).toBe("done-means");
  });

  it("rejects an empty file", () => {
    const result = parseTemplateFile("   ");
    expect(result.ok).toBe(false);
  });
});

describe("templateToFile", () => {
  it("round-trips through the parser", () => {
    const json = templateToFile({
      name: "T",
      kind: "task",
      description: "d",
      rules: "r",
      sections: [
        { key: "a", heading: "A", placeholder: "p", prompt: "q", blocks: [{ type: "prose" }] },
        { key: "b", heading: "B", source: "collected", collector: "open_items" },
      ],
    });
    const result = parseTemplateFile(json);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.template.description).toBe("d");
    expect(result.template.rules).toBe("r");
    expect(result.template.sections[0].blocks).toEqual([{ type: "prose" }]);
    expect(result.template.sections[1].source).toBe("collected");
    expect(result.template.sections[1].collector).toBe("open_items");
  });

  it("omits empty optional fields", () => {
    const json = templateToFile({
      name: "T",
      kind: "page",
      sections: [{ key: "a", heading: "A" }],
    });
    expect(json).not.toContain('"rules"');
    expect(json).not.toContain('"placeholder"');
    expect(json).not.toContain('"blocks"');
  });

  it("names the download after the template", () => {
    expect(templateFileName("Module design document")).toBe("module-design-document.json");
  });
});
