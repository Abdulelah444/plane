/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
// local imports
import { TemplateRuleEditor } from "../template-rule-editor";
import type { TTemplateRule } from "../template-format";

function Harness(props: { initial: TTemplateRule[]; sections: { key: string; heading: string }[] }) {
  const [rules, setRules] = useState<TTemplateRule[]>(props.initial);
  return <TemplateRuleEditor rules={rules} onChange={setRules} sections={props.sections} />;
}

const SECTIONS = [
  { key: "requests", heading: "Requests" },
  { key: "tests", heading: "Tests" },
];

describe("TemplateRuleEditor", () => {
  it("offers a kind column box for a covered_by rule", async () => {
    const user = userEvent.setup();
    render(
      <Harness
        initial={[{ id: "r1", kind: "covered_by", from: "requests", to: "tests", field: "refused_when" }]}
        sections={SECTIONS}
      />
    );

    // The kind column box is what makes a covered_by rule runnable.
    expect(screen.getByText("Kind column")).toBeTruthy();
    expect(screen.getByText("Only rows of kind")).toBeTruthy();

    // Typing into it writes kind_field.
    const kindInput = screen.getByPlaceholderText("kind");
    await user.type(kindInput, "kind");
    expect((kindInput as HTMLInputElement).value).toBe("kind");
  });

  it("offers every section, including the one the rule sits on", () => {
    render(
      <Harness initial={[{ id: "r1", kind: "has_at_least_one", from: "tests", to: "tests" }]} sections={SECTIONS} />
    );

    // Both dropdowns list both sections, so a rule can point at its own section.
    const selects = screen.getAllByRole("combobox");
    for (const select of selects) {
      const options = Array.from(select.querySelectorAll("option")).map((option) => option.textContent);
      expect(options).toContain("Requests");
      expect(options).toContain("Tests");
    }
  });
});
