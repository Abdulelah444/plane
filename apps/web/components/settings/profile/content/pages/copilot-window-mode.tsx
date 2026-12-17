/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useEffect } from "react";
// plane imports
import type { TCopilotDockSide, TCopilotWindowMode } from "@plane/types";
import { cn } from "@plane/utils";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";

/**
 * The per-person Copilot "Window mode" setting: Floating window vs. Docked side
 * panel, plus the dock side (left/right). Lives on the personal AI providers
 * page, but writes through the Copilot store so the open panel and its header
 * reflect a change instantly, and vice versa.
 */
export const CopilotWindowModeSettings = observer(function CopilotWindowModeSettings() {
  const { mode, dockSide, loadWindowSettings, setMode, setDockSide } = useCopilot();

  // Keep the local view in sync with the server on first mount.
  useEffect(() => {
    void loadWindowSettings();
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pickMode = (next: TCopilotWindowMode) => {
    if (next !== mode) void setMode(next);
  };

  const pickDockSide = (next: TCopilotDockSide) => {
    if (next !== dockSide) void setDockSide(next);
  };

  return (
    <div className="flex flex-col gap-3 rounded-md border border-subtle p-4">
      <div className="flex flex-col gap-1">
        <h4 className="text-body-sm-medium text-primary">Window mode</h4>
        <p className="text-caption-sm-regular text-tertiary">
          How the Copilot opens. This is a personal setting and follows you between devices.
        </p>
      </div>

      <div
        className="flex w-fit items-center gap-1 rounded-md bg-layer-2 p-1"
        role="group"
        aria-label="Copilot window mode"
      >
        <button
          type="button"
          onClick={() => pickMode("floating")}
          aria-pressed={mode === "floating"}
          className={cn(
            "rounded px-3 py-1.5 text-body-sm-regular transition-colors",
            mode === "floating" ? "shadow-sm bg-layer-1 text-primary" : "text-tertiary hover:text-primary"
          )}
          data-testid="copilot-mode-floating"
        >
          Floating window
        </button>
        <button
          type="button"
          onClick={() => pickMode("docked")}
          aria-pressed={mode === "docked"}
          className={cn(
            "rounded px-3 py-1.5 text-body-sm-regular transition-colors",
            mode === "docked" ? "shadow-sm bg-layer-1 text-primary" : "text-tertiary hover:text-primary"
          )}
          data-testid="copilot-mode-docked"
        >
          Docked side panel
        </button>
      </div>

      {mode === "docked" && (
        <div className="flex flex-col gap-1.5">
          <span className="text-caption-sm-regular text-tertiary">Dock side</span>
          <div
            className="flex w-fit items-center gap-1 rounded-md bg-layer-2 p-1"
            role="group"
            aria-label="Copilot dock side"
          >
            <button
              type="button"
              onClick={() => pickDockSide("left")}
              aria-pressed={dockSide === "left"}
              className={cn(
                "rounded px-3 py-1.5 text-body-sm-regular transition-colors",
                dockSide === "left" ? "shadow-sm bg-layer-1 text-primary" : "text-tertiary hover:text-primary"
              )}
              data-testid="copilot-dock-left"
            >
              Left
            </button>
            <button
              type="button"
              onClick={() => pickDockSide("right")}
              aria-pressed={dockSide === "right"}
              className={cn(
                "rounded px-3 py-1.5 text-body-sm-regular transition-colors",
                dockSide === "right" ? "shadow-sm bg-layer-1 text-primary" : "text-tertiary hover:text-primary"
              )}
              data-testid="copilot-dock-right"
            >
              Right
            </button>
          </div>
        </div>
      )}
    </div>
  );
});
