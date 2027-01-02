/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
// plane imports
import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";

/**
 * The message-controls card: one on/off switch per inline surface (the
 * per-message action bar and the follow-up chips under each answer).
 *
 * The person's own switch always writes; the workspace-admin allow switch is
 * only rendered for workspace admins, because flipping it changes what everyone
 * in the workspace sees. Both read and write through the Copilot store, which
 * uses the temporary settings-model fields on the copilot settings API (card 52
 * folds those into the unified settings model; the effective read stays the
 * same). This page writes through the store so an open panel updates at once.
 */

export type TCopilotMessageSurface = "richResults" | "sources" | "insertIntoPage" | "inlineEntries";

type Props = {
  /** The effective state of each surface (workspace allows AND the person has it on). */
  surfaces: Record<TCopilotMessageSurface, boolean>;
  /** The signed-in person's own switch, as stored (not combined with the workspace switch). */
  personal: Record<TCopilotMessageSurface, boolean>;
  /** Whether the signed-in person may change the workspace switches. */
  isWorkspaceAdmin: boolean;
  onTogglePersonal: (surface: TCopilotMessageSurface, enabled: boolean) => Promise<void>;
  onToggleWorkspace: (surface: TCopilotMessageSurface, enabled: boolean) => Promise<void>;
  /** The person's own switch for suggestions inferred from a selection (on by default). */
  selectionSuggestionsEnabled?: boolean;
  onToggleSelectionSuggestions?: (enabled: boolean) => Promise<void>;
  /** Whether approval cards show before/after diffs by default (on by default). */
  alwaysShowDiffs?: boolean;
  onToggleAlwaysShowDiffs?: (enabled: boolean) => Promise<void>;
};

type TSwitchProps = {
  label: string;
  description: string;
  checked: boolean;
  disabled?: boolean;
  testId: string;
  onChange: (next: boolean) => void;
};

/** A labelled switch row, keyboard-operable and announced as a press. */
function SurfaceSwitch(props: TSwitchProps) {
  const { label, description, checked, disabled, testId, onChange } = props;
  return (
    <div className={cn("flex items-start justify-between gap-3", disabled && "opacity-60")}>
      <span className="flex flex-col gap-0.5">
        <span className="text-body-sm-medium text-primary">{label}</span>
        <span className="text-caption-sm-regular text-tertiary">{description}</span>
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        data-testid={testId}
        onClick={() => onChange(!checked)}
        className={cn(
          "relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors",
          checked ? "bg-accent-primary" : "bg-layer-2",
          disabled && "cursor-not-allowed"
        )}
      >
        <span
          aria-hidden
          className={cn(
            "absolute top-0.5 size-4 rounded-full bg-white transition-all",
            checked ? "left-[18px]" : "left-0.5"
          )}
        />
      </button>
    </div>
  );
}

export function CopilotMessageControlsSettings(props: Props) {
  const {
    surfaces,
    personal,
    isWorkspaceAdmin,
    onTogglePersonal,
    onToggleWorkspace,
    selectionSuggestionsEnabled = true,
    onToggleSelectionSuggestions,
    alwaysShowDiffs = true,
    onToggleAlwaysShowDiffs,
  } = props;
  const { t } = useTranslation();
  const [saving, setSaving] = useState<TCopilotMessageSurface | null>(null);
  const [showAdmin, setShowAdmin] = useState(false);

  const save = async (surface: TCopilotMessageSurface, next: boolean) => {
    setSaving(surface);
    try {
      await onTogglePersonal(surface, next);
    } finally {
      setSaving(null);
    }
  };

  return (
    <div className="flex flex-col gap-3 rounded-md border border-subtle p-4" data-testid="copilot-message-controls">
      <div className="flex flex-col gap-1">
        <h4 className="text-body-sm-medium text-primary">Answer controls</h4>
        <p className="text-caption-sm-regular text-tertiary">
          What the copilot puts around an answer, and where you can reach it: the app-native cards and charts, the
          Sources list, Insert into page, and the one-click entry points. Everything is on by default, and each person
          can turn any of it off. Personal setting: it follows you between devices.
        </p>
      </div>

      <div className="flex flex-col gap-3">
        <SurfaceSwitch
          label="Cards and charts"
          description="Work items shown as cards with their live state, assignees and priority, and charts drawn from aggregate answers."
          checked={surfaces.richResults}
          disabled={saving === "richResults"}
          testId="copilot-rich-results-switch"
          onChange={(next) => void save("richResults", next)}
        />
        <SurfaceSwitch
          label="Sources"
          description="A list of every work item, page or file an answer used, under the answer."
          checked={surfaces.sources}
          disabled={saving === "sources"}
          testId="copilot-sources-switch"
          onChange={(next) => void save("sources", next)}
        />
        <SurfaceSwitch
          label="Insert into page"
          description="Insert into page and Save as page on any answer."
          checked={surfaces.insertIntoPage}
          disabled={saving === "insertIntoPage"}
          testId="copilot-insert-into-page-switch"
          onChange={(next) => void save("insertIntoPage", next)}
        />
        <SurfaceSwitch
          label={t("copilot.panel.show_diffs_label")}
          description={t("copilot.panel.show_diffs_description")}
          checked={alwaysShowDiffs}
          testId="copilot-show-diffs-switch"
          onChange={(next) => void onToggleAlwaysShowDiffs?.(next)}
        />
        <SurfaceSwitch
          label="Suggestions on selected text"
          description="In the editor, a selection offers a few actions written for it (edit, answer, check, do). Off leaves the ask box and the usual actions."
          checked={selectionSuggestionsEnabled}
          testId="copilot-selection-suggestions-switch"
          onChange={(next) => void onToggleSelectionSuggestions?.(next)}
        />
        <SurfaceSwitch
          label="Copilot entry points"
          description="The Ask copilot button on every screen, Ask copilot in row menus, the Power-K command, comment actions and the suggestions in the work-item form."
          checked={surfaces.inlineEntries}
          disabled={saving === "inlineEntries"}
          testId="copilot-inline-entries-switch"
          onChange={(next) => void save("inlineEntries", next)}
        />
      </div>

      {isWorkspaceAdmin && (
        <div className="flex flex-col gap-2 border-t border-subtle pt-2">
          <button
            type="button"
            onClick={() => setShowAdmin((value) => !value)}
            aria-expanded={showAdmin}
            className="w-fit text-caption-sm-medium text-tertiary hover:text-primary"
            data-testid="copilot-workspace-controls-toggle"
          >
            {showAdmin ? "Hide workspace switches" : "Workspace switches (admins only)"}
          </button>
          {showAdmin && (
            <div className="flex flex-col gap-3" data-testid="copilot-workspace-controls">
              <p className="text-caption-sm-regular text-tertiary">
                Switch a surface off for everyone in this workspace. A person who turned it off stays off.
              </p>
              <SurfaceSwitch
                label="Allow cards and charts in this workspace"
                description="App-native work-item cards and charts are available to every member."
                checked={personal.richResults}
                testId="copilot-workspace-rich-results-switch"
                onChange={(next) => void onToggleWorkspace("richResults", next)}
              />
              <SurfaceSwitch
                label="Allow Sources in this workspace"
                description="Answers can list the entities they used to every member."
                checked={personal.sources}
                testId="copilot-workspace-sources-switch"
                onChange={(next) => void onToggleWorkspace("sources", next)}
              />
              <SurfaceSwitch
                label="Allow Insert into page in this workspace"
                description="Insert into page and Save as page are available to every member."
                checked={personal.insertIntoPage}
                testId="copilot-workspace-insert-into-page-switch"
                onChange={(next) => void onToggleWorkspace("insertIntoPage", next)}
              />
              <SurfaceSwitch
                label="Allow copilot entry points in this workspace"
                description="The Ask copilot buttons, row menus, Power-K command and form suggestions are available to every member."
                checked={personal.inlineEntries}
                testId="copilot-workspace-inline-entries-switch"
                onChange={(next) => void onToggleWorkspace("inlineEntries", next)}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
