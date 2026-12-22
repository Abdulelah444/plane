/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";

/**
 * One switch row: a plain label, one sentence saying what it does, and the
 * toggle. Every agent setting is built from this, so the explanations stay
 * consistent and no setting ships without one.
 */
export function SettingRow({
  label,
  explanation,
  checked,
  disabled,
  onChange,
  testId,
}: {
  label: string;
  explanation: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
  testId?: string;
}) {
  return (
    <label
      // The visible label is a span, not the accessible name, so name the control
      // explicitly: a screen reader then announces the setting, not just "checkbox".
      aria-label={label}
      className={cn(
        "flex items-start justify-between gap-4 px-4 py-3",
        disabled ? "cursor-not-allowed opacity-70" : "cursor-pointer"
      )}
    >
      <span className="flex flex-col gap-0.5">
        <span className="text-body-sm-regular text-primary">{label}</span>
        <span className="text-caption-sm-regular text-tertiary">{explanation}</span>
      </span>
      <input
        type="checkbox"
        className="mt-0.5 size-4"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        data-testid={testId}
      />
    </label>
  );
}

/** A banner for "an admin switched agents off for this workspace". */
export function AgentsOffBanner() {
  const { t } = useTranslation();
  return (
    <div
      className="rounded-md border border-warning-subtle bg-warning-subtle/40 px-3 py-2 text-body-sm-regular text-secondary"
      data-testid="agents-off-banner"
    >
      {t("copilot.agents.kill_switch_banner")}
    </div>
  );
}
