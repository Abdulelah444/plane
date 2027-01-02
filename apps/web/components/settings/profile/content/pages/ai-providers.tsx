/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { mutate as globalMutate } from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { ComboboxField } from "@makeplane/propel/components/combobox-field";
import { useFilter } from "@makeplane/propel/components/combobox";
import { InputField } from "@makeplane/propel/components/input-field";
import { setToast } from "@plane/blocks/toast";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { AICopilotService } from "@plane/services";
import type { TAIProvider, TAIProviderInput, TAIProviderKind, TAIProviderTask } from "@plane/types";
import { cn } from "@plane/utils";
// components
import { ProfileSettingsHeading } from "@/components/settings/profile/heading";
import { useCopilot } from "@/hooks/store/use-copilot";
import { useUserPermissions } from "@/hooks/store/user";
import { useWorkspace } from "@/hooks/store/use-workspace";
import { CopilotMemorySettings } from "./copilot-memory";
import { CopilotMyAgentsSettings } from "./copilot-my-agents";
import { CopilotMessageControlsSettings } from "./copilot-message-controls";
import { CopilotWindowModeSettings } from "./copilot-window-mode";

const copilotService = new AICopilotService();

const AI_PROVIDERS_KEY = "AI_PROVIDERS";

const KIND_OPTIONS: { value: TAIProviderKind; label: string; hint: string; baseUrl: string }[] = [
  {
    value: "openrouter",
    label: "OpenRouter",
    hint: "Hundreds of models behind one key.",
    baseUrl: "https://openrouter.ai/api/v1",
  },
  {
    value: "local",
    label: "Local server",
    hint: "Ollama, vLLM, LM Studio — any OpenAI-compatible server, including one on your network.",
    baseUrl: "http://localhost:11434/v1",
  },
  {
    value: "openai-compatible",
    label: "Other",
    hint: "Any endpoint that speaks the OpenAI chat-completions API.",
    baseUrl: "https://api.openai.com/v1",
  },
];

const TASK_OPTIONS: { value: TAIProviderTask; label: string; hint: string }[] = [
  { value: "chat", label: "Copilot chat", hint: "Talking to the copilot in the panel." },
  { value: "description", label: "Work item descriptions", hint: "Generating a work item's description." },
  { value: "sections", label: "Document sections", hint: "Generating and regenerating template sections." },
  {
    value: "suggestions",
    label: "Selected-text suggestions",
    hint: "What to do with the text someone selected in the editor. Point it at a small, quick model so suggestions appear in a blink while the chat keeps the strong one.",
  },
  {
    value: "agents",
    label: "Background agents",
    hint: "Digests, stale work, cycle reports, intake triage and any agent you write — so a cheap model can do the background work while your chat keeps the strong one.",
  },
];

type TFormState = TAIProviderInput & { api_key: string };

const emptyForm = (): TFormState => ({
  label: "",
  kind: "openrouter",
  base_url: KIND_OPTIONS[0].baseUrl,
  model: "",
  task_overrides: [],
  is_default: false,
  api_key: "",
});

type TTestState =
  | { status: "idle" }
  | { status: "testing" }
  | { status: "ok"; message: string; latencyMs: number | null }
  | { status: "error"; message: string };

function ProviderForm(props: {
  initial?: TAIProvider;
  onCancel: () => void;
  onSaved: () => void;
  submitLabel: string;
}) {
  const { initial, onCancel, onSaved, submitLabel } = props;
  const [form, setForm] = useState<TFormState>(() =>
    initial
      ? {
          label: initial.label,
          kind: initial.kind,
          base_url: initial.base_url,
          model: initial.model,
          task_overrides: initial.task_overrides,
          is_default: initial.is_default,
          api_key: "",
        }
      : emptyForm()
  );
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [test, setTest] = useState<TTestState>({ status: "idle" });
  // Discovery results, keyed by the (base_url, key) they were fetched for so a
  // changed URL cannot show a stale model list.
  const [discovery, setDiscovery] = useState<{
    key: string;
    status: "loading" | "ready" | "error";
    models: string[];
    error?: string;
  } | null>(null);
  const { contains } = useFilter();

  const update = <K extends keyof TFormState>(key: K, value: TFormState[K]) =>
    setForm((previous) => ({ ...previous, [key]: value }));

  const credentialKey = `${form.base_url.trim()}|${form.api_key.trim()}|${initial?.id ?? "new"}`;

  // Discover models as soon as there is a URL and (for a new provider) a key.
  // A saved provider can discover with its stored key, so only the URL is
  // needed there.
  useEffect(() => {
    const baseUrl = form.base_url.trim();
    const hasCredentials = Boolean(initial) || Boolean(form.api_key.trim());
    if (!baseUrl || !hasCredentials) return;
    if (discovery?.key === credentialKey && discovery.status !== "error") return;

    let cancelled = false;
    setDiscovery({ key: credentialKey, status: "loading", models: [] });

    copilotService
      .discoverModels({
        base_url: baseUrl,
        api_key: form.api_key.trim() || undefined,
        provider_id: initial?.id,
      })
      .then((result) => {
        if (cancelled) return null;
        setDiscovery({
          key: credentialKey,
          status: result.error ? "error" : "ready",
          models: result.models ?? [],
          error: result.error ?? undefined,
        });
        return result;
      })
      .catch(() => {
        if (cancelled) return null;
        setDiscovery({
          key: credentialKey,
          status: "error",
          models: [],
          error: "Could not load the model list. You can still type a model name.",
        });
        return null;
      });

    return () => {
      cancelled = true;
    };
    // `discovery` is intentionally excluded: including it would re-run the
    // effect on every result and loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [credentialKey]);

  // Keep the fetched list even if the user then edits the URL: it is still the
  // right list until a new fetch lands.
  const models = useMemo(() => discovery?.models ?? [], [discovery]);
  const isDiscovering = discovery?.status === "loading";

  const modelOptions = useMemo(() => {
    const options = models.map((model) => ({ value: model, label: model, query: model }));
    // A model already saved (or typed) must remain selectable even when it is
    // not in the fetched list, e.g. a local model that was removed.
    if (form.model && !models.includes(form.model)) {
      options.unshift({ value: form.model, label: form.model, query: form.model });
    }
    return options;
  }, [models, form.model]);

  const handleKindChange = (kind: TAIProviderKind) => {
    const preset = KIND_OPTIONS.find((option) => option.value === kind);
    setForm((previous) => ({
      ...previous,
      kind,
      base_url:
        preset && (!previous.base_url || KIND_OPTIONS.some((option) => option.baseUrl === previous.base_url))
          ? preset.baseUrl
          : previous.base_url,
    }));
    setTest({ status: "idle" });
  };

  const toggleTask = (task: TAIProviderTask) => {
    setForm((previous) => {
      const current = previous.task_overrides ?? [];
      const next = current.includes(task) ? current.filter((item) => item !== task) : [...current, task];
      return { ...previous, task_overrides: next };
    });
  };

  const handleTest = async () => {
    if (!form.base_url.trim() || !form.model.trim()) {
      setTest({ status: "error", message: "Choose a model and base URL first." });
      return;
    }
    setTest({ status: "testing" });
    try {
      const result = await copilotService.testProvider({
        base_url: form.base_url.trim(),
        model: form.model.trim(),
        api_key: form.api_key.trim() || undefined,
        provider_id: initial?.id,
      });
      if (result.ok) {
        setTest({ status: "ok", message: result.message ?? "ok", latencyMs: result.latency_ms });
      } else {
        setTest({ status: "error", message: result.error ?? "The provider did not answer." });
      }
    } catch {
      setTest({ status: "error", message: "Could not run the test." });
    }
  };

  const handleSubmit = async () => {
    setError(null);
    if (!form.label.trim() || !form.model.trim() || !form.base_url.trim()) {
      setError("Name, model and base URL are required.");
      return;
    }
    if (!initial && !form.api_key.trim()) {
      setError("An API key is required. For a local server, any non-empty value works.");
      return;
    }

    setIsSaving(true);
    try {
      const payload: TAIProviderInput = {
        label: form.label.trim(),
        kind: form.kind,
        base_url: form.base_url.trim(),
        model: form.model.trim(),
        task_overrides: form.task_overrides,
        is_default: form.is_default,
      };
      // An empty key on update keeps the stored one.
      if (form.api_key.trim()) payload.api_key = form.api_key.trim();

      if (initial) await copilotService.updateProvider(initial.id, payload);
      else await copilotService.createProvider(payload);

      setToast({ type: "success", title: "Saved", message: "AI provider saved." });
      onSaved();
    } catch (caught) {
      const message =
        typeof caught === "object" && caught !== null
          ? Object.values(caught as Record<string, unknown>)
              .flat()
              .join(" ")
          : "Could not save the provider.";
      setError(message || "Could not save the provider.");
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 rounded-md border border-subtle p-4">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <InputField
          label="Name"
          placeholder="Work laptop Ollama"
          value={form.label}
          onChange={(e) => update("label", e.target.value)}
          orientation="vertical"
          size="lg"
        />
        <div className="flex flex-col gap-1">
          <label className="text-caption-md-medium text-secondary" htmlFor={`kind-${initial?.id ?? "new"}`}>
            Type
          </label>
          <select
            id={`kind-${initial?.id ?? "new"}`}
            className="h-9 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
            value={form.kind}
            onChange={(e) => handleKindChange(e.target.value as TAIProviderKind)}
          >
            {KIND_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <span className="text-caption-sm-regular text-tertiary">
            {KIND_OPTIONS.find((option) => option.value === form.kind)?.hint}
          </span>
        </div>
        <InputField
          label="Base URL"
          placeholder="https://openrouter.ai/api/v1"
          value={form.base_url}
          onChange={(e) => update("base_url", e.target.value)}
          orientation="vertical"
          size="lg"
        />
        <div className="sm:col-span-2">
          <InputField
            label={initial ? "API key (leave blank to keep the current one)" : "API key"}
            type="password"
            placeholder="sk-..."
            value={form.api_key}
            onChange={(e) => update("api_key", e.target.value)}
            orientation="vertical"
            size="lg"
          />
        </div>

        <div className="flex flex-col gap-1 sm:col-span-2">
          <ComboboxField<string, { value: string; label: string; query: string }>
            label="Model"
            aria-label="Model"
            size="lg"
            items={modelOptions}
            value={form.model || null}
            onValueChange={(nextValue) => {
              if (nextValue !== null) update("model", nextValue);
              setTest({ status: "idle" });
            }}
            getItemValue={(option) => option.value}
            getItemLabel={(option) => option.label}
            filter={(option, query) => contains(option.query, query)}
            empty={
              isDiscovering
                ? "Loading models…"
                : discovery?.status === "error"
                  ? "No models found — type a name below"
                  : "No matching model"
            }
            searchLabel="Search models"
            placeholder={isDiscovering ? "Loading models…" : "Select a model"}
          />
          {/* Fallback for endpoints without a working /models route, and a
              manual entry field for models added out of band. */}
          <InputField
            label="Or type a model name"
            placeholder="anthropic/claude-sonnet-4"
            value={form.model}
            onChange={(e) => {
              update("model", e.target.value);
              setTest({ status: "idle" });
            }}
            orientation="vertical"
            size="md"
          />
          {isDiscovering && <span className="text-caption-sm-regular text-tertiary">Discovering models…</span>}
          {discovery?.status === "error" && discovery.error && (
            <span className="text-caption-sm-regular text-warning-primary">{discovery.error}</span>
          )}
          {discovery?.status === "ready" && (
            <span className="text-caption-sm-regular text-tertiary">
              {models.length} model(s) available from this endpoint.
            </span>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <span className="text-caption-md-medium text-secondary">Use this provider for</span>
        <span className="text-caption-sm-regular text-tertiary">
          Pin a provider to the kinds of work it should run. Anything you do not pin uses your default provider.
        </span>
        <div className="flex flex-wrap gap-2">
          {TASK_OPTIONS.map((task) => {
            const isActive = (form.task_overrides ?? []).includes(task.value);
            return (
              <button
                key={task.value}
                type="button"
                onClick={() => toggleTask(task.value)}
                title={task.hint}
                className={cn(
                  "rounded-full border px-3 py-1 text-caption-sm-regular transition-colors",
                  isActive
                    ? "border-accent-strong bg-accent-subtle text-accent-primary"
                    : "border-subtle text-tertiary hover:bg-layer-1"
                )}
                aria-pressed={isActive}
              >
                {task.label}
              </button>
            );
          })}
        </div>
        <span className="text-caption-sm-regular text-tertiary">
          {TASK_OPTIONS.find((option) => option.value === "agents")?.hint}
        </span>
        <label className="mt-1 flex items-center gap-2 text-body-sm-regular text-secondary">
          <input
            type="checkbox"
            checked={Boolean(form.is_default)}
            onChange={(e) => update("is_default", e.target.checked)}
          />
          Use as my default provider
        </label>
      </div>

      <div className="flex flex-col gap-2 rounded-sm border border-subtle bg-layer-1/40 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-col">
            <span className="text-body-sm-medium text-primary">Test this provider</span>
            <span className="text-caption-sm-regular text-tertiary">
              Sends a one-line prompt. This is the only check that proves the key, model and quota really work.
            </span>
          </div>
          <Button
            variant="secondary"
            size="md"
            stretch="auto"
            label={test.status === "testing" ? "Testing…" : "Run test"}
            onClick={() => void handleTest()}
            loading={test.status === "testing"}
            disabled={!form.base_url.trim() || !form.model.trim()}
          />
        </div>
        {test.status === "ok" && (
          <span className="text-caption-sm-regular text-success-primary">
            Working — the model replied{test.latencyMs ? ` in ${test.latencyMs} ms` : ""}.
            {test.message && test.message !== "ok" ? ` Response: “${test.message}”` : ""}
          </span>
        )}
        {test.status === "error" && <span className="text-caption-sm-regular text-danger-primary">{test.message}</span>}
      </div>

      {error && <p className="text-body-sm-regular text-danger-primary">{error}</p>}

      <div className="flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          onClick={handleSubmit}
          loading={isSaving}
          label={submitLabel}
        />
        <Button variant="secondary" size="md" stretch="auto" onClick={onCancel} label="Cancel" />
      </div>
    </div>
  );
}

/**
 * The per-person message-control switches, plus the workspace-admin allow
 * switches. Reads and writes through the Copilot store so an open panel picks
 * the change up at once (the store also refreshes the effective state from the
 * settings API after every save).
 */
const CopilotMessageControlsSection = observer(function CopilotMessageControlsSection() {
  const {
    surfaces,
    surfaceOverrides,
    selectionSuggestionsEnabled,
    setSelectionSuggestionsEnabled,
    alwaysShowDiffs,
    setAlwaysShowDiffs,
    loadWindowSettings,
    setSurfaceEnabled,
    setSurfaceWorkspaceEnabled,
  } = useCopilot();
  const { currentWorkspace } = useWorkspace();
  const { allowPermissions } = useUserPermissions();
  const workspaceSlug = currentWorkspace?.slug;
  const isWorkspaceAdmin = allowPermissions(
    [EUserPermissions.ADMIN],
    EUserPermissionsLevel.WORKSPACE,
    workspaceSlug ?? ""
  );

  // The settings API is the source of truth; read it when the section mounts.
  useEffect(() => {
    void loadWindowSettings();
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <CopilotMessageControlsSettings
      surfaces={surfaces}
      personal={surfaceOverrides}
      isWorkspaceAdmin={isWorkspaceAdmin}
      onTogglePersonal={setSurfaceEnabled}
      onToggleWorkspace={setSurfaceWorkspaceEnabled}
      selectionSuggestionsEnabled={selectionSuggestionsEnabled}
      onToggleSelectionSuggestions={setSelectionSuggestionsEnabled}
      alwaysShowDiffs={alwaysShowDiffs}
      onToggleAlwaysShowDiffs={setAlwaysShowDiffs}
    />
  );
});

export const AIProvidersProfileSettings = observer(function AIProvidersProfileSettings() {
  const { data, mutate, isLoading } = useSWR(AI_PROVIDERS_KEY, () => copilotService.listProviders());
  const [isCreating, setIsCreating] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);

  // A single default is enforced server-side; refresh after any mutation.
  // The AI-status key is shared app-wide so the copilot affordances appear as
  // soon as a provider exists.
  const refresh = () => {
    setIsCreating(false);
    setEditingId(null);
    void mutate();
    void globalMutate("USER_AI_STATUS");
  };

  const handleDelete = async (provider: TAIProvider) => {
    if (!window.confirm(`Delete “${provider.label}”?`)) return;
    try {
      await copilotService.deleteProvider(provider.id);
      setToast({ type: "success", title: "Deleted", message: "Provider deleted." });
      void mutate();
      void globalMutate("USER_AI_STATUS");
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not delete the provider." });
    }
  };

  const providers = data ?? [];

  return (
    <div className="flex size-full flex-col gap-4">
      <ProfileSettingsHeading
        title="AI providers"
        description="Connect the AI you want the copilot to use. OpenRouter, a local model server, or any OpenAI-compatible endpoint. Keys are encrypted and never sent back to the browser."
        control={
          !isCreating && (
            <Button
              variant="primary"
              size="md"
              stretch="auto"
              label="Add provider"
              onClick={() => setIsCreating(true)}
            />
          )
        }
      />

      {isCreating && (
        <ProviderForm onCancel={() => setIsCreating(false)} onSaved={refresh} submitLabel="Add provider" />
      )}

      {isLoading && <div className="py-6 text-body-sm-regular text-tertiary">Loading providers…</div>}

      {!isLoading && providers.length === 0 && !isCreating && (
        <div className="rounded-md border border-dashed border-subtle p-6">
          <p className="text-body-sm-medium text-primary">No AI provider configured yet.</p>
          <p className="mt-1 text-body-sm-regular text-tertiary">
            The copilot, section generation and description writing stay hidden until you add one.
          </p>
        </div>
      )}

      <div className="flex flex-col gap-3">
        {providers.map((provider) =>
          editingId === provider.id ? (
            <ProviderForm
              key={provider.id}
              initial={provider}
              onCancel={() => setEditingId(null)}
              onSaved={refresh}
              submitLabel="Save changes"
            />
          ) : (
            <div
              key={provider.id}
              className="flex flex-col gap-2 rounded-md border border-subtle p-4 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex flex-col gap-1">
                <div className="flex items-center gap-2">
                  <span className="text-body-sm-medium text-primary">{provider.label}</span>
                  {provider.is_default && (
                    <span className="rounded-full bg-accent-subtle px-2 py-0.5 text-caption-sm-regular text-accent-primary">
                      Default
                    </span>
                  )}
                  {!provider.has_key && (
                    <span className="rounded-full bg-danger-subtle px-2 py-0.5 text-caption-sm-regular text-danger-primary">
                      No key
                    </span>
                  )}
                </div>
                <span className="text-caption-sm-regular text-tertiary">
                  {provider.model} · {provider.base_url}
                </span>
                {provider.task_overrides.length > 0 && (
                  <span className="text-caption-sm-regular text-tertiary">
                    Used for:{" "}
                    {provider.task_overrides
                      .map((task) => TASK_OPTIONS.find((option) => option.value === task)?.label ?? task)
                      .join(", ")}
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label="Edit"
                  onClick={() => {
                    setIsCreating(false);
                    setEditingId(provider.id);
                  }}
                />
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label="Delete"
                  onClick={() => handleDelete(provider)}
                />
              </div>
            </div>
          )
        )}
      </div>

      <CopilotWindowModeSettings />
      <CopilotMessageControlsSection />
      <CopilotMemorySettings />
      <CopilotMyAgentsSettings />
    </div>
  );
});
