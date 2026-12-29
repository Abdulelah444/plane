/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import {
  BLOCK_TYPES,
  assignSectionKeys,
  defaultBlock,
  describeBlock,
  errorMessage,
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

  it("starts a checklist with no fixed items", () => {
    expect(defaultBlock("checklist", 0).fixed_items).toEqual([]);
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

  it("rejects a table with duplicate column keys", () => {
    const result = parseTemplateFile(
      JSON.stringify({
        name: "x",
        sections: [
          {
            heading: "A",
            blocks: [
              {
                type: "table",
                columns: [
                  { key: "b", label: "1" },
                  { key: "b", label: "2" },
                ],
              },
            ],
          },
        ],
      })
    );
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.message.includes("used twice"))).toBe(true);
  });

  it("rejects a cards block with duplicate field keys", () => {
    const result = parseTemplateFile(
      JSON.stringify({
        name: "x",
        sections: [
          {
            heading: "A",
            blocks: [
              {
                type: "cards",
                fields: [
                  { key: "f", label: "1", kind: "text" },
                  { key: "f", label: "2", kind: "text" },
                ],
              },
            ],
          },
        ],
      })
    );
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((e) => e.message.includes("used twice"))).toBe(true);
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

describe("errorMessage", () => {
  it("reads a plain error body", () => {
    expect(errorMessage({ error: "A template named X already exists." }, "fallback")).toBe(
      "A template named X already exists."
    );
  });

  it("flattens a field-keyed validation body", () => {
    expect(errorMessage({ name: ["A template name is required"] }, "fallback")).toBe("A template name is required");
  });

  it("falls back when the body is not an object", () => {
    expect(errorMessage("boom", "fallback")).toBe("fallback");
    expect(errorMessage(null, "fallback")).toBe("fallback");
  });
});

describe("new block types", () => {
  it("offers every typed block in the builder", () => {
    const types = BLOCK_TYPES.map((block) => block.type);
    for (const kind of [
      "prose",
      "list",
      "checklist",
      "table",
      "cards",
      "coverage",
      "relations",
      "open_items",
      "checks",
      "html",
      "mermaid",
      "chart",
    ]) {
      expect(types).toContain(kind);
    }
  });

  it("makes an html block off by default", () => {
    expect(defaultBlock("html", 0).enabled).toBe(false);
    expect(describeBlock(defaultBlock("html", 0))).toBe("HTML · off");
  });

  it("gives coverage a row/column point of view", () => {
    const block = defaultBlock("coverage", 0);
    expect(block.from_column).toBeDefined();
    expect(block.to_column).toBeDefined();
    expect(describeBlock(block)).toContain("Coverage");
  });

  it("describes collected blocks as built by code", () => {
    expect(describeBlock(defaultBlock("open_items", 0))).toContain("collected by code");
    expect(describeBlock(defaultBlock("checks", 0))).toContain("collected by code");
  });

  it("imports a mermaid and a chart block", () => {
    const result = parseTemplateFile(
      JSON.stringify({
        name: "Visual",
        sections: [
          { heading: "A", blocks: [{ type: "mermaid", prompt: "a flow" }] },
          { heading: "B", blocks: [{ type: "chart", prompt: "a bar chart" }] },
        ],
      })
    );
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.template.sections[0].blocks?.[0].type).toBe("mermaid");
    expect(result.template.sections[1].blocks?.[0].type).toBe("chart");
  });
});

describe("shipped starter template", () => {
  // The starter is the same file the importer accepts, so it must parse clean.
  it("parses through the importer", async () => {
    const starter = (await import("../starters/module-design-document.json")).default as {
      sections: { key: string; blocks?: { type: string; role?: string }[]; source?: string }[];
    };
    const result = parseTemplateFile(JSON.stringify(starter));

    expect(result.ok).toBe(true);
    if (!result.ok) return;

    const byKey: Record<string, (typeof result.template.sections)[number]> = Object.fromEntries(
      result.template.sections.map((section) => [section.key, section])
    );
    // The checks strip sits at the top.
    expect(result.template.sections[0].key).toBe("checks");
    // Needs and gives also has a relations diagram.
    expect(byKey["needs_gives"].blocks?.some((block) => block.type === "relations")).toBe(true);
    // Tests also has a coverage grid.
    expect(byKey["tests"].blocks?.some((block) => block.type === "coverage")).toBe(true);
    // Tasks is a tasks table.
    expect(byKey["tasks"].blocks?.[0].role).toBe("tasks");
    // Open questions uses the panel.
    expect(byKey["open"].blocks?.[0].type).toBe("open_items");
    expect(byKey["open"].source).toBe("collected");
  });

  it("keeps a prompt and placeholder on every generated section", async () => {
    const starter = (await import("../starters/module-design-document.json")).default;
    for (const section of starter.sections as {
      key: string;
      prompt?: string;
      placeholder?: string;
      source?: string;
    }[]) {
      // A collected section (checks, open questions) is built by code and has
      // no prompt on purpose; only generated sections need one.
      if (section.source === "collected") continue;
      expect(section.prompt, `${section.key} prompt`).toBeTruthy();
      expect(section.placeholder, `${section.key} placeholder`).toBeTruthy();
    }
  });
});

describe("rules in template files", () => {
  const rule = {
    id: "r1",
    kind: "covered_by" as const,
    from: "requests",
    field: "refused_when",
    to: "tests",
    kind_value: "refused",
    link_field: "request",
    label: "each requests.refused_when item is covered by a tests row of kind refused for that request",
  };

  it("round-trips structured rules", () => {
    const json = templateToFile({
      name: "T",
      kind: "task",
      sections: [{ key: "tests", heading: "Tests", rules: [rule] }],
    });
    const result = parseTemplateFile(json);

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.template.sections[0].rules).toEqual([rule]);
  });

  it("translates an older file that only carries prose coverage", () => {
    const result = parseTemplateFile(
      JSON.stringify({
        name: "Old",
        sections: [
          {
            key: "tests",
            heading: "Tests",
            coverage: ["each tests.name appears in exactly one tasks.done_when"],
          },
        ],
      })
    );

    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const rules = result.template.sections[0].rules ?? [];
    // Unknown prose is kept, so the UI can say it was not checked.
    expect(rules[0].kind).toBe("unknown");
    expect(rules[0].label).toBe("each tests.name appears in exactly one tasks.done_when");
  });

  it("prefers structured rules over prose when both are present", () => {
    const result = parseTemplateFile(
      JSON.stringify({
        name: "Both",
        sections: [{ key: "t", heading: "T", rules: [rule], coverage: ["something old"] }],
      })
    );
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.template.sections[0].rules).toEqual([rule]);
  });
});
