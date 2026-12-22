/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { setToast } from "@plane/blocks/toast";
import { AICopilotService } from "@plane/services";
import type { TCopilotUserMemory } from "@plane/types";
// hooks
import { useWorkspace } from "@/hooks/store/use-workspace";

const copilotService = new AICopilotService();

type TEditState = { id: string; text: string } | null;

/**
 * The personal "what the copilot remembers about you" settings. Memory is
 * stored per (user, workspace), so this page manages the currently-open
 * workspace's store. The on/off switch is a per-user preference
 * (``memory_enabled``), which stops the copilot from reading or proposing
 * memory everywhere.
 */
export const CopilotMemorySettings = observer(function CopilotMemorySettings() {
  const { currentWorkspace } = useWorkspace();
  const slug = currentWorkspace?.slug;
  const memoryKey = slug ? `COPILOT_USER_MEMORY_${slug}` : null;

  const { data, mutate, isLoading } = useSWR(memoryKey, () => copilotService.listUserMemory(slug as string));
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState<TEditState>(null);
  const [saving, setSaving] = useState(false);

  // The per-user on/off preference defaults to on; it is reported by the memory
  // list response so no separate settings round-trip is needed on first paint.
  const [enabled, setEnabled] = useState<boolean | null>(null);
  useEffect(() => {
    if (data) setEnabled(data.memory_enabled ?? true);
  }, [data]);

  const memories: TCopilotUserMemory[] = data?.memories ?? [];

  const toggleEnabled = async (next: boolean) => {
    setEnabled(next);
    try {
      await copilotService.updateUserCopilotSettings({ memory_enabled: next });
      void mutate();
    } catch {
      setEnabled(!next);
      setToast({ type: "error", title: "Error", message: "Could not save the memory setting." });
    }
  };

  const handleAdd = async () => {
    const text = draft.trim();
    if (!text || !slug) return;
    setSaving(true);
    try {
      await copilotService.createUserMemory(slug, { text, source_message: "Added from settings" });
      setDraft("");
      void mutate();
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save this memory." });
    } finally {
      setSaving(false);
    }
  };

  const handleSaveEdit = async () => {
    if (!editing || !slug) return;
    const text = editing.text.trim();
    if (!text) return;
    setSaving(true);
    try {
      await copilotService.updateUserMemory(slug, editing.id, { text });
      setEditing(null);
      void mutate();
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not update this memory." });
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (memory: TCopilotUserMemory) => {
    if (!slug) return;
    if (!window.confirm("Forget this memory?")) return;
    try {
      await copilotService.deleteUserMemory(slug, memory.id);
      void mutate();
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not delete this memory." });
    }
  };

  const handleClearAll = async () => {
    if (!slug) return;
    if (!window.confirm("Forget everything the copilot has remembered about you?")) return;
    try {
      await copilotService.clearUserMemory(slug);
      void mutate();
      setToast({ type: "success", title: "Cleared", message: "The copilot's memory is now empty." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not clear the memory." });
    }
  };

  return (
    <div className="flex flex-col gap-3 rounded-md border border-subtle p-4">
      <div className="flex flex-col gap-1">
        <h4 className="text-body-sm-medium text-primary">Personal memory</h4>
        <p className="text-caption-sm-regular text-tertiary">
          The copilot can remember your preferences and decisions across conversations, and propose a card to save or
          forget them. You can review, edit or clear them here, or turn memory off entirely.
        </p>
      </div>

      {!slug ? (
        <p className="text-caption-sm-regular text-tertiary">
          Open a workspace to manage what the copilot remembers about you.
        </p>
      ) : (
        <>
          <label className="flex items-center gap-2 text-body-sm-regular text-secondary">
            <input
              type="checkbox"
              checked={enabled !== false}
              disabled={enabled === null}
              onChange={(e) => void toggleEnabled(!e.target.checked)}
              data-testid="copilot-memory-toggle"
            />
            Remember things about me
          </label>

          {enabled === false ? (
            <p className="text-caption-sm-regular text-tertiary">
              Memory is off — the copilot will not read or propose memories. Turn it back on to manage saved entries.
            </p>
          ) : (
            <>
              <div className="flex flex-col gap-2">
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  placeholder="e.g. I like work item summaries in three bullet points"
                  rows={2}
                  className="h-auto w-full resize-none rounded-sm border border-subtle bg-layer-2 px-2 py-1.5 text-body-sm-regular text-primary outline-none placeholder:text-tertiary"
                />
                <div className="flex items-center gap-2">
                  <Button
                    variant="primary"
                    size="md"
                    stretch="auto"
                    label="Add memory"
                    onClick={() => void handleAdd()}
                    loading={saving}
                    disabled={!draft.trim()}
                  />
                  {memories.length > 0 && (
                    <Button variant="secondary" size="md" stretch="auto" label="Clear all" onClick={handleClearAll} />
                  )}
                </div>
              </div>

              {isLoading && <div className="py-2 text-caption-sm-regular text-tertiary">Loading…</div>}

              {!isLoading && memories.length === 0 && (
                <p className="text-caption-sm-regular text-tertiary">Nothing remembered yet.</p>
              )}

              <div className="flex flex-col gap-2">
                {memories.map((memory) => (
                  <div
                    key={memory.id}
                    className="flex flex-col gap-1 rounded-sm border border-subtle bg-layer-1/40 p-3"
                  >
                    {editing?.id === memory.id ? (
                      <textarea
                        value={editing.text}
                        onChange={(e) => setEditing({ id: memory.id, text: e.target.value })}
                        rows={2}
                        className="h-auto w-full resize-none rounded-sm border border-subtle bg-layer-2 px-2 py-1.5 text-body-sm-regular text-primary outline-none"
                        data-testid="copilot-memory-edit"
                      />
                    ) : (
                      <p className="text-body-sm-regular text-primary">{memory.text}</p>
                    )}
                    {memory.source_message && !editing && (
                      <span className="text-caption-sm-regular text-tertiary">Source: {memory.source_message}</span>
                    )}
                    <div className="flex items-center gap-2">
                      {editing?.id === memory.id ? (
                        <>
                          <Button
                            variant="primary"
                            size="sm"
                            stretch="auto"
                            label="Save"
                            onClick={() => void handleSaveEdit()}
                            loading={saving}
                          />
                          <Button
                            variant="secondary"
                            size="sm"
                            stretch="auto"
                            label="Cancel"
                            onClick={() => setEditing(null)}
                          />
                        </>
                      ) : (
                        <>
                          <Button
                            variant="secondary"
                            size="sm"
                            stretch="auto"
                            label="Edit"
                            onClick={() => setEditing({ id: memory.id, text: memory.text })}
                          />
                          <Button
                            variant="danger"
                            size="sm"
                            stretch="auto"
                            label="Delete"
                            onClick={() => void handleDelete(memory)}
                          />
                        </>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
});
