/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { mutate as globalMutate } from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { InputField } from "@makeplane/propel/components/input-field";
import { setToast } from "@plane/blocks/toast";
import { AICopilotService } from "@plane/services";
import type { TAIProvider, TAIProviderInput, TAIProviderKind, TAIProviderTask } from "@plane/types";
import { cn } from "@plane/utils";
// components
import { ProfileSettingsHeading } from "@/components/settings/profile/heading";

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

const TASK_OPTIONS: { value: TAIProviderTask; label: string }[] = [
  { value: "chat", label: "Copilot chat" },
  { value: "description", label: "Work item descriptions" },
  { value: "sections", label: "Document sections" },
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

  const update = <K extends keyof TFormState>(key: K, value: TFormState[K]) =>
    setForm((previous) => ({ ...previous, [key]: value }));

  const handleKindChange = (kind: TAIProviderKind) => {
    const preset = KIND_OPTIONS.find((option) => option.value === kind);
    setForm((previous) => ({
      ...previous,
      kind,
      // Only follow the preset if the user has not typed a custom URL.
      base_url:
        preset && (!previous.base_url || KIND_OPTIONS.some((option) => option.baseUrl === previous.base_url))
          ? preset.baseUrl
          : previous.base_url,
    }));
  };

  const toggleTask = (task: TAIProviderTask) => {
    setForm((previous) => {
      const current = previous.task_overrides ?? [];
      const next = current.includes(task) ? current.filter((item) => item !== task) : [...current, task];
      return { ...previous, task_overrides: next };
    });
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
        <InputField
          label="Model"
          placeholder="anthropic/claude-sonnet-4"
          value={form.model}
          onChange={(e) => update("model", e.target.value)}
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
      </div>

      <div className="flex flex-col gap-2">
        <span className="text-caption-md-medium text-secondary">Use this provider for</span>
        <div className="flex flex-wrap gap-2">
          {TASK_OPTIONS.map((task) => {
            const isActive = (form.task_overrides ?? []).includes(task.value);
            return (
              <button
                key={task.value}
                type="button"
                onClick={() => toggleTask(task.value)}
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
        <label className="mt-1 flex items-center gap-2 text-body-sm-regular text-secondary">
          <input
            type="checkbox"
            checked={Boolean(form.is_default)}
            onChange={(e) => update("is_default", e.target.checked)}
          />
          Use as my default provider
        </label>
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
    </div>
  );
});
