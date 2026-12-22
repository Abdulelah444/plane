/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";
import type { TCopilotCommand } from "./commands";

type Props = {
  /** Commands to show, already filtered to the active query. */
  commands: readonly TCopilotCommand[];
  /** The highlighted command index. */
  active: number;
  onSelect: (command: TCopilotCommand) => void;
  onHover: (index: number) => void;
};

/**
 * The Copilot's slash-command picker. Presentational — the composer owns
 * filtering and keyboard navigation and passes the active index in.
 */
export function CommandPicker(props: Props) {
  const { commands, active, onSelect, onHover } = props;
  const { t } = useTranslation();

  return (
    <div
      role="listbox"
      aria-label={t("copilot.composer.command_label")}
      className="shadow-lg overflow-y-auto rounded-md border border-subtle bg-surface-1 p-1"
    >
      {commands.length === 0 ? (
        <p className="px-2 py-1.5 text-caption-sm-regular text-tertiary" data-testid="copilot-command-empty">
          {t("copilot.composer.no_results")}
        </p>
      ) : (
        commands.map((command, index) => (
          <button
            key={command.id}
            type="button"
            role="option"
            aria-selected={index === active}
            data-testid="copilot-command-option"
            onClick={() => onSelect(command)}
            onMouseEnter={() => onHover(index)}
            className={cn(
              "flex w-full items-baseline justify-between gap-2 rounded-md px-2 py-1 text-left",
              index === active ? "bg-layer-2 text-primary" : "text-secondary"
            )}
          >
            <span className="text-body-sm-medium">/{command.trigger}</span>
            <span className="min-w-0 truncate text-caption-sm-regular text-tertiary">{t(command.descriptionKey)}</span>
          </button>
        ))
      )}
    </div>
  );
}
