/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useEffect, useMemo, useState } from "react";
// plane imports
import { useTranslation } from "@plane/i18n";
import { Popover, PopoverContent, PopoverTrigger } from "@makeplane/propel/components/popover";
import { SearchOutline } from "@makeplane/propel/icons";
import { AICopilotService } from "@plane/services";
import { cn } from "@plane/utils";
import type { TAIProvider } from "@plane/types";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";

const copilotService = new AICopilotService();

/** A compact human context size, e.g. "128K". */
function formatContext(tokens: number | undefined): string {
  if (!tokens) return "";
  if (tokens >= 1_000_000) return `${Math.round(tokens / 1_000_000)}M`;
  if (tokens >= 1_000) return `${Math.round(tokens / 1_000)}K`;
  return `${tokens}`;
}

/**
 * The chat's model picker: a header control that lists the user's providers
 * (each with its provider label, model, context size and capabilities), lets
 * them pick one for this conversation, and offers "Set as my default". Picking
 * applies from the next message — it never restarts the chat or drops the
 * conversation.
 */
export const CopilotModelPicker = observer(function CopilotModelPicker(props: {
  /** True while a turn is running; the picker then offers "Stop and switch". */
  isStreaming: boolean;
  /** Stop the running turn before switching. */
  onStop: () => void;
  /** True on a phone (under 820px): the picker opens as a bottom sheet. */
  isMobile: boolean;
  /** Total characters attached to the chat, for the context-size warning. */
  attachedCharacters: number;
}) {
  const { isStreaming, onStop, isMobile, attachedCharacters } = props;
  const { t } = useTranslation();
  const copilot = useCopilot();
  const { chatProviderId, setChatProvider } = copilot;

  const [providers, setProviders] = useState<TAIProvider[]>([]);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [warning, setWarning] = useState<string | null>(null);
  // The provider the user is trying to switch to, held while the warning shows.
  const [pending, setPending] = useState<TAIProvider | null>(null);

  // Load the providers when the panel mounts (not only when the picker opens),
  // so the header shows the current provider and model without a click.
  useEffect(() => {
    copilotService
      .listProviders()
      .then(setProviders)
      .catch(() => setProviders([]));
  }, []);

  // A keyboard shortcut (handled by the panel) opens the picker via this event.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const openPicker = () => setOpen(true);
    window.addEventListener("plane:copilot-open-model-picker", openPicker);
    return () => window.removeEventListener("plane:copilot-open-model-picker", openPicker);
  }, []);

  const current = useMemo(() => {
    const chosen = providers.find((provider) => provider.id === chatProviderId);
    if (chosen) return chosen;
    return providers.find((provider) => provider.is_default) ?? providers[0];
  }, [providers, chatProviderId]);

  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase();
    if (!term) return providers;
    return providers.filter(
      (provider) => provider.label.toLowerCase().includes(term) || provider.model.toLowerCase().includes(term)
    );
  }, [providers, query]);

  const pick = (provider: TAIProvider) => {
    const capabilities = provider.capabilities;
    const problems: string[] = [];
    if (capabilities && !capabilities.supports_tools) {
      problems.push(t("copilot.panel.no_tools_warning", { model: provider.model }));
    }
    if (capabilities && !capabilities.supports_images) {
      problems.push(t("copilot.panel.no_images_warning", { model: provider.model }));
    }
    // The context window must hold what is attached (roughly 4 chars per token),
    // not just a fixed floor.
    if (provider.context_size && attachedCharacters > 0 && provider.context_size * 4 < attachedCharacters) {
      problems.push(
        t("copilot.panel.small_context_warning", {
          model: provider.model,
          size: formatContext(provider.context_size),
        })
      );
    }
    if (problems.length > 0) {
      setPending(provider);
      setWarning(problems.join(" "));
      return;
    }
    setPending(null);
    setWarning(null);
    setOpen(false);
    setChatProvider(provider.id);
  };

  const confirmSwitch = () => {
    if (!pending) return;
    setPending(null);
    setWarning(null);
    setOpen(false);
    setChatProvider(pending.id);
  };

  const setDefault = async (provider: TAIProvider) => {
    try {
      await copilotService.updateProvider(provider.id, { is_default: true });
      setProviders((prev) => prev.map((p) => ({ ...p, is_default: p.id === provider.id })));
    } catch {
      // The default stays as it was; the picker still shows the current choice.
    }
  };

  const label = current ? `${current.label} · ${current.model}` : t("copilot.panel.model");

  const list = (
    <div className="flex w-full flex-col gap-1 p-1">
      <div className="flex items-center gap-1.5 rounded-sm border border-subtle px-2 py-1">
        <SearchOutline className="size-3.5 shrink-0 text-tertiary" />
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t("copilot.panel.search_models")}
          className="w-full bg-transparent text-caption-sm-regular text-primary outline-none placeholder:text-tertiary"
          data-testid="copilot-model-search"
        />
      </div>

      {warning && (
        <div
          className="rounded-sm border border-danger-subtle bg-danger-subtle px-2 py-1.5 text-caption-sm-regular text-danger-primary"
          data-testid="copilot-model-warning"
        >
          {warning}
          <div className="mt-1 flex gap-2">
            <button
              type="button"
              onClick={confirmSwitch}
              className="text-caption-sm-medium text-accent-primary hover:underline"
              data-testid="copilot-model-switch-anyway"
            >
              {t("copilot.panel.switch_anyway")}
            </button>
            <button
              type="button"
              onClick={() => {
                setWarning(null);
                setPending(null);
              }}
              className="text-caption-sm-medium text-tertiary hover:underline"
            >
              {t("copilot.panel.cancel")}
            </button>
          </div>
        </div>
      )}

      {isStreaming && (
        <button
          type="button"
          onClick={onStop}
          className="flex w-full items-center justify-center rounded-sm border border-subtle px-2 py-1 text-caption-sm-medium text-danger-primary hover:bg-layer-2"
          data-testid="copilot-stop-and-switch"
        >
          {t("copilot.panel.stop_and_switch")}
        </button>
      )}

      <ul className="flex max-h-72 flex-col gap-0.5 overflow-y-auto" data-testid="copilot-model-list">
        {filtered.length === 0 && (
          <li className="px-2 py-1 text-caption-sm-regular text-tertiary">{t("copilot.panel.no_models")}</li>
        )}
        {filtered.map((provider) => {
          const active = provider.id === (chatProviderId ?? providers.find((p) => p.is_default)?.id);
          const capabilities = provider.capabilities;
          return (
            <li key={provider.id}>
              <button
                type="button"
                onClick={() => pick(provider)}
                className={cn(
                  "flex w-full flex-col gap-0.5 rounded-sm px-2 py-1.5 text-left hover:bg-layer-2",
                  active && "bg-layer-2"
                )}
                data-testid="copilot-model-option"
                data-provider-id={provider.id}
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="min-w-0">
                    <span className="block truncate text-caption-sm-medium text-primary">{provider.model}</span>
                    <span className="block truncate text-caption-xs-regular text-tertiary">{provider.label}</span>
                  </span>
                  {provider.is_default && (
                    <span className="shrink-0 text-caption-xs-regular text-tertiary">
                      {t("copilot.panel.default_model")}
                    </span>
                  )}
                </span>
                <span className="flex flex-wrap items-center gap-1 text-caption-xs-regular text-tertiary">
                  {provider.context_size ? (
                    <span>{t("copilot.panel.context_size", { size: formatContext(provider.context_size) })}</span>
                  ) : null}
                  {capabilities?.supports_tools ? <span>{t("copilot.panel.supports_tools")}</span> : null}
                  {capabilities?.supports_images ? <span>{t("copilot.panel.supports_images")}</span> : null}
                  {capabilities?.supports_reasoning ? <span>{t("copilot.panel.supports_reasoning")}</span> : null}
                </span>
              </button>
              {active && !provider.is_default && (
                <button
                  type="button"
                  onClick={() => void setDefault(provider)}
                  className="w-full px-2 py-0.5 text-left text-caption-xs-regular text-accent-primary hover:underline"
                  data-testid="copilot-set-default"
                >
                  {t("copilot.panel.set_as_default")}
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );

  // `min-w-24` lets the model name be the first thing to shrink in a narrow
  // header (it truncates with an ellipsis, down to a readable 96px) before any
  // icon folds away; it never grows past 160px.
  const trigger = (
    <button
      type="button"
      className="flex max-w-40 min-w-24 items-center gap-1 rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:bg-layer-1 hover:text-primary"
      aria-label={t("copilot.panel.change_model")}
      title={t("copilot.panel.change_model")}
      data-testid="copilot-model-picker"
    >
      <span className="truncate">{label}</span>
    </button>
  );

  if (isMobile) {
    return (
      <>
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="flex max-w-40 min-w-24 items-center gap-1 rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:bg-layer-1 hover:text-primary"
          aria-label={t("copilot.panel.change_model")}
          title={t("copilot.panel.change_model")}
          data-testid="copilot-model-picker"
        >
          <span className="truncate">{label}</span>
        </button>
        {open && (
          <div
            role="presentation"
            className="fixed inset-0 z-[60] flex flex-col justify-end bg-black/40"
            onClick={() => setOpen(false)}
            onKeyDown={(event) => {
              if (event.key === "Escape") setOpen(false);
            }}
            data-testid="copilot-model-sheet"
          >
            <div
              role="dialog"
              aria-label={t("copilot.panel.change_model")}
              className="max-h-[80vh] overflow-y-auto rounded-t-lg bg-surface-1 p-2"
              onClick={(event) => event.stopPropagation()}
              onKeyDown={(event) => {
                if (event.key === "Escape") setOpen(false);
              }}
            >
              <div className="bg-border mx-auto mb-2 h-1 w-10 rounded-full" />
              {list}
            </div>
          </div>
        )}
      </>
    );
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger render={trigger} />
      <PopoverContent variant="rich" side="bottom" align="end" sideOffset={4}>
        <div className="w-72">{list}</div>
      </PopoverContent>
    </Popover>
  );
});
