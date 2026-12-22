/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// helpers
import { API_BASE_URL } from "@plane/constants";
// services
import { APIService } from "@/services/api.service";

export class AIService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  async regenerateSection(
    workspaceSlug: string,
    projectId: string,
    data: { heading: string; prompt: string; current_body: string }
  ): Promise<{ heading: string; markdown: string; html: string }> {
    return this.post(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/sections/regenerate/`, data)
      .then((res) => res?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}
