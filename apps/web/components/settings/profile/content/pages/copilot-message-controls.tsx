/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
// plane imports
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

export type TCopilotMessageSurface = "messageActions" | "followUps";

type Props = {
  /** The effective state of each surface (workspace allows AND the person has it on). */
  surfaces: Record<TCopilotMessageSurface, boolean>;
  /** The signed-in person's own switch, as stored (not combined with the workspace switch). */
  personal: Record<TCopilotMessageSurface, boolean>;
  /** Whether the signed-in person may change the workspace switches. */
  isWorkspaceAdmin: boolean;
  onTogglePersonal: (surface: TCopilotMessageSurface, enabled: boolean) => Promise<void>;
  onToggleWorkspace: (surface: TCopilotMessageSurface, enabled: boolean) => Promise<void>;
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
  const { surfaces, personal, isWorkspaceAdmin, onTogglePersonal, onToggleWorkspace } = props;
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
        <h4 className="text-body-sm-medium text-primary">Message controls</h4>
        <p className="text-caption-sm-regular text-tertiary">
          The controls under each message and the suggested follow-ups after an answer. Both are on by default, and each
          person can turn them off. Personal setting: it follows you between devices.
        </p>
      </div>

      <div className="flex flex-col gap-3">
        <SurfaceSwitch
          label="Message actions"
          description="Copy, Regenerate, rate and Edit and resend under each message."
          checked={surfaces.messageActions}
          disabled={saving === "messageActions"}
          testId="copilot-message-actions-switch"
          onChange={(next) => void save("messageActions", next)}
        />
        <SurfaceSwitch
          label="Follow-up suggestions"
          description="Two or three one-tap prompts under each finished answer."
          checked={surfaces.followUps}
          disabled={saving === "followUps"}
          testId="copilot-follow-ups-switch"
          onChange={(next) => void save("followUps", next)}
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
                label="Allow message actions in this workspace"
                description="The per-message bar is available to every member."
                checked={personal.messageActions}
                testId="copilot-workspace-message-actions-switch"
                onChange={(next) => void onToggleWorkspace("messageActions", next)}
              />
              <SurfaceSwitch
                label="Allow follow-up suggestions in this workspace"
                description="Answers can offer one-tap follow-ups to every member."
                checked={personal.followUps}
                testId="copilot-workspace-follow-ups-switch"
                onChange={(next) => void onToggleWorkspace("followUps", next)}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
