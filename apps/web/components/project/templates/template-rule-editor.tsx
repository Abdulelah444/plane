/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
// local imports
import type { TTemplateRule } from "./template-format";

type Props = {
  rules: TTemplateRule[];
  onChange: (rules: TTemplateRule[]) => void;
  /** The template's sections, offered as the two ends of a rule. */
  sections: { key: string; heading: string }[];
};

const input =
  "h-8 w-full min-w-0 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong";

const KINDS: { kind: TTemplateRule["kind"]; label: string; hint: string }[] = [
  {
    kind: "covered_by",
    label: "Covered by",
    hint: "Every row of one section that has a case must appear in another section's rows of a given kind.",
  },
  {
    kind: "has_at_least_one",
    label: "Has at least one",
    hint: "Every id of one section must appear in at least one row of another section.",
  },
  {
    kind: "appears_exactly_once",
    label: "Appears exactly once",
    hint: "Each value of one section's field must appear exactly once in another's field.",
  },
];

const newRule = (kind: TTemplateRule["kind"], sections: Props["sections"]): TTemplateRule => ({
  id: `r-${Math.random().toString(36).slice(2, 10)}`,
  kind,
  from: sections[0]?.key ?? "",
  field: "id",
  to: sections[1]?.key ?? sections[0]?.key ?? "",
  target_field: "id",
  label: "",
});

/**
 * Rules for one template section.
 *
 * These produce **flags** — pointers for a person to judge — never pass or fail.
 * A flag never blocks saving, is never auto-fixed, and only a person dismisses
 * it. Each rule keeps its plain-English label so the reason is readable later.
 */
export const TemplateRuleEditor = observer(function TemplateRuleEditor(props: Props) {
  const { rules, onChange, sections } = props;

  const patch = (index: number, next: Partial<TTemplateRule>) =>
    onChange(rules.map((rule, i) => (i === index ? { ...rule, ...next } : rule)));

  const add = (kind: TTemplateRule["kind"]) => onChange([...rules, newRule(kind, sections)]);

  const describe = (rule: TTemplateRule): string => {
    const from = sections.find((section) => section.key === rule.from)?.heading ?? rule.from;
    const to = sections.find((section) => section.key === rule.to)?.heading ?? rule.to;
    if (rule.kind === "covered_by") {
      return `each ${from}.${rule.field} case must be covered by a ${to} row of kind ${rule.kind_value || "…"}`;
    }
    if (rule.kind === "has_at_least_one") {
      return `each ${from} must have at least one ${to} row${rule.kind_value ? ` of kind ${rule.kind_value}` : ""}`;
    }
    return `each ${from}.${rule.field} appears exactly once in ${to}.${rule.target_field || "…"}`;
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-caption-md-medium text-secondary">Rules</span>
        <span className="text-caption-sm-regular text-tertiary">
          {rules.length === 0 ? "None" : `${rules.length} rule${rules.length === 1 ? "" : "s"}`} · these raise flags for
          people to judge, never a pass or fail
        </span>
      </div>

      {rules.map((rule, index) => (
        <div key={rule.id} className="flex flex-col gap-2 rounded-sm border border-subtle p-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-body-sm-medium text-primary">
              {KINDS.find((entry) => entry.kind === rule.kind)?.label ?? rule.kind}
            </span>
            <button
              type="button"
              className="ml-auto rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-danger-primary"
              onClick={() => onChange(rules.filter((_, i) => i !== index))}
            >
              Remove
            </button>
          </div>

          <p className="text-caption-sm-regular text-tertiary">{describe(rule)}</p>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className="text-caption-sm-regular text-secondary">From section</span>
              <select
                className={input}
                value={rule.from ?? ""}
                onChange={(event) => patch(index, { from: event.target.value })}
              >
                {sections.map((section) => (
                  <option key={section.key} value={section.key}>
                    {section.heading}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-caption-sm-regular text-secondary">To section</span>
              <select
                className={input}
                value={rule.to ?? ""}
                onChange={(event) => patch(index, { to: event.target.value })}
              >
                {sections.map((section) => (
                  <option key={section.key} value={section.key}>
                    {section.heading}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-caption-sm-regular text-secondary">From field</span>
              <input
                className={input}
                value={rule.field ?? ""}
                placeholder="id"
                onChange={(event) => patch(index, { field: event.target.value })}
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-caption-sm-regular text-secondary">
                {rule.kind === "appears_exactly_once" ? "To field" : "Link field"}
              </span>
              <input
                className={input}
                value={rule.kind === "appears_exactly_once" ? (rule.target_field ?? "") : (rule.link_field ?? "")}
                placeholder="id"
                onChange={(event) =>
                  patch(
                    index,
                    rule.kind === "appears_exactly_once"
                      ? { target_field: event.target.value }
                      : { link_field: event.target.value }
                  )
                }
              />
            </label>
            {rule.kind !== "appears_exactly_once" && (
              <label className="flex flex-col gap-1">
                <span className="text-caption-sm-regular text-secondary">
                  {rule.kind === "covered_by" ? "Kind column" : "Kind column (optional)"}
                </span>
                <input
                  className={input}
                  value={rule.kind_field ?? ""}
                  placeholder="kind"
                  onChange={(event) => patch(index, { kind_field: event.target.value })}
                />
              </label>
            )}
            {rule.kind !== "appears_exactly_once" && (
              <label className="flex flex-col gap-1">
                <span className="text-caption-sm-regular text-secondary">
                  {rule.kind === "covered_by" ? "Only rows of kind" : "Only rows of kind (optional)"}
                </span>
                <input
                  className={input}
                  value={rule.kind_value ?? ""}
                  placeholder="succeeds"
                  onChange={(event) => patch(index, { kind_value: event.target.value })}
                />
              </label>
            )}
          </div>
        </div>
      ))}

      <div className="flex flex-wrap items-center gap-1.5">
        {KINDS.map((entry) => (
          <Button
            key={entry.kind}
            variant="secondary"
            size="sm"
            stretch="auto"
            label={`+ ${entry.label}`}
            onClick={() => add(entry.kind)}
          />
        ))}
      </div>
    </div>
  );
});
