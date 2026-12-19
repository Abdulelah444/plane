/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// plane imports
import { API_BASE_URL } from "@plane/constants";
import type { TProjectTemplate, TProjectTemplateInput, TProjectTemplateKind } from "@plane/types";
// services
import { APIService } from "../api.service";

export class TemplateService extends APIService {
  constructor(BASE_URL?: string) {
    super(BASE_URL || API_BASE_URL);
  }

  private base = (workspaceSlug: string, projectId: string) =>
    `/api/workspaces/${workspaceSlug}/projects/${projectId}/templates`;

  async list(workspaceSlug: string, projectId: string, kind?: TProjectTemplateKind): Promise<TProjectTemplate[]> {
    return this.get(this.base(workspaceSlug, projectId), { kind })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async create(workspaceSlug: string, projectId: string, data: TProjectTemplateInput): Promise<TProjectTemplate> {
    return this.post(this.base(workspaceSlug, projectId), data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async update(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    data: Partial<TProjectTemplateInput>
  ): Promise<TProjectTemplate> {
    return this.patch(`${this.base(workspaceSlug, projectId)}/${templateId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async destroy(workspaceSlug: string, projectId: string, templateId: string): Promise<void> {
    return this.delete(`${this.base(workspaceSlug, projectId)}/${templateId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async generate(
    workspaceSlug: string,
    projectId: string,
    templateId: string,
    data: { source: string }
  ): Promise<{
    sections: { heading: string; key?: string; markdown: string; html: string; error?: string }[];
    checks?: { section: string; message: string }[];
    open_items?: { question: string; section: string }[];
    source_truncated: boolean;
    model?: string;
    provider?: string;
  }> {
    return this.post(`${this.base(workspaceSlug, projectId)}/${templateId}/generate/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async duplicate(workspaceSlug: string, projectId: string, templateId: string): Promise<TProjectTemplate> {
    return this.post(`${this.base(workspaceSlug, projectId)}/${templateId}/duplicate/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}
