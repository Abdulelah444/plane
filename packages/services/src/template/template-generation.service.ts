/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
import { APIService } from "../api.service";

export type TGenerationSectionStatus = "queued" | "generating" | "done" | "partial" | "failed" | "stopped";

export type TGenerationSection = {
  key: string;
  heading: string;
  order: number;
  status: TGenerationSectionStatus;
  /** "generated" (the model wrote it) or "collected" (code built it from the others). */
  source: "generated" | "collected";
  /** For a collected section: which collector built it ("checks" or "open_items"). */
  collector: string;
  html: string;
  markdown: string;
  error: string;
  attempts: number;
  elapsed_ms: number;
};

export type TGenerationRun = {
  id: string;
  status: "pending" | "running" | "done" | "failed" | "stopped";
  template_id: string;
  provider: string;
  model: string;
  source_name: string;
  source_chars: number;
  source_truncated: boolean;
  source_limit: number;
  /** The pasted/uploaded source, kept with the run and shown again on return. */
  source_text: string;
  target_kind: "issue" | "page" | "new_issue";
  target_id: string;
  draft_html: string;
  draft_title: string;
  /** "" while waiting, "accepted" or "dismissed" once the person settled it. */
  resolution: "" | "accepted" | "dismissed";
  error: string;
  sections: TGenerationSection[];
  checks?: { section?: string; message: string }[];
  open_items?: { question: string; section?: string }[];
};

/**
 * Generation runs. Starting returns immediately: the model work happens in a
 * background job whose progress is streamed, so no request waits on the whole
 * document.
 */
export class TemplateGenerationService extends APIService {
  constructor(BASE_URL?: string) {
    super(BASE_URL || API_BASE_URL);
  }

  private base = (workspaceSlug: string, projectId: string, templateId: string) =>
    `/api/workspaces/${workspaceSlug}/projects/${projectId}/templates/${templateId}/generations`;

  async start(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    data: {
      source?: string;
      file?: File;
      target_kind?: "issue" | "page" | "new_issue";
      target_id?: string;
      draft_html?: string;
      draft_title?: string;
    }
  ): Promise<TGenerationRun> {
    const form = new FormData();
    if (data.file) form.append("file", data.file);
    else if (data.source) form.append("source", data.source);
    if (data.target_kind) form.append("target_kind", data.target_kind);
    if (data.target_id) form.append("target_id", data.target_id);
    if (data.draft_html) form.append("draft_html", data.draft_html);
    if (data.draft_title) form.append("draft_title", data.draft_title);

    return this.post(this.base(workspaceSlug, projectId, templateId) + "/", form, {
      headers: { "Content-Type": "multipart/form-data" },
    })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The generation could not start." };
      });
  }

  /**
   * List a target's unfinished or unaccepted runs, newest first. This is how the
   * UI finds a run to reopen after a close, minimise, reload or navigation.
   */
  async list(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    targetKind: "issue" | "page" | "new_issue",
    targetId: string,
    includeResolved = false
  ): Promise<TGenerationRun[]> {
    const query = new URLSearchParams({ target_kind: targetKind, target_id: targetId });
    if (includeResolved) query.set("include_resolved", "true");
    return this.get(`${this.base(workspaceSlug, projectId, templateId)}/list/?${query}`)
      .then((response) => response?.data?.runs ?? [])
      .catch((error) => {
        throw error?.response?.data ?? { error: "The runs could not be read." };
      });
  }

  /** Accept or dismiss a finished run, so it stops waiting for the person. */
  async resolve(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    generationId: string,
    action: "accepted" | "dismissed"
  ): Promise<TGenerationRun> {
    return this.post(`${this.base(workspaceSlug, projectId, templateId)}/${generationId}/resolve/`, { action })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The run could not be settled." };
      });
  }

  /**
   * List a target's unfinished or unaccepted runs across every template. The
   * banner on a work item or Page uses this: it knows the target, not the
   * template a run used.
   */
  async listForTarget(
    workspaceSlug: string,
    projectId: string,
    targetKind: "issue" | "page",
    targetId: string
  ): Promise<TGenerationRun[]> {
    const query = new URLSearchParams({ target_kind: targetKind, target_id: targetId });
    return this.get(`/api/workspaces/${workspaceSlug}/projects/${projectId}/generations/?${query}`)
      .then((response) => response?.data?.runs ?? [])
      .catch((error) => {
        throw error?.response?.data ?? { error: "The runs could not be read." };
      });
  }

  /**
   * Read one run. Named fetchRun, not get: a method called ``get`` that calls
   * ``this.get`` resolves to itself and recurses forever instead of issuing the
   * request, which silently broke the polling fallback.
   */
  async fetchRun(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    generationId: string
  ): Promise<TGenerationRun> {
    return this.get(`${this.base(workspaceSlug, projectId, templateId)}/${generationId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The generation could not be read." };
      });
  }

  async stop(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    generationId: string
  ): Promise<TGenerationRun> {
    return this.post(`${this.base(workspaceSlug, projectId, templateId)}/${generationId}/stop/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The generation could not be stopped." };
      });
  }

  async regenerateDependants(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    generationId: string,
    key: string
  ): Promise<{
    regenerated: TGenerationSection[];
    failed: { key: string; heading: string; error: string }[];
    dependants: { key: string; heading: string }[];
    run: TGenerationRun;
  }> {
    return this.post(
      `${this.base(workspaceSlug, projectId, templateId)}/${generationId}/sections/${key}/regenerate-dependants/`,
      {}
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The dependants could not be regenerated." };
      });
  }

  async regenerateSection(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    generationId: string,
    key: string
  ): Promise<{
    section: TGenerationSection;
    dependants: { key: string; heading: string }[];
    may_be_out_of_date: { key: string; heading: string }[];
  }> {
    return this.post(
      `${this.base(workspaceSlug, projectId, templateId)}/${generationId}/sections/${key}/regenerate/`,
      {}
    )
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "That section could not be regenerated." };
      });
  }
}
