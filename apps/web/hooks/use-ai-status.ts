/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import useSWR from "swr";
// plane imports
import { AICopilotService } from "@plane/services";

const copilotService = new AICopilotService();

const AI_STATUS_KEY = "USER_AI_STATUS";

/**
 * Whether the signed-in user can use AI features.
 *
 * The instance config is cached server-wide and only reports the instance key,
 * so gating on it hid the AI affordances from users who configured their own
 * provider. This is per-user and refreshes when providers change.
 */
export const useAIStatus = () => {
  const { data, isLoading } = useSWR(AI_STATUS_KEY, () => copilotService.getAIStatus());

  return {
    isLoading,
    isAIConfigured: Boolean(data?.is_ai_configured),
    // The copilot refuses the instance key, so it gates on this: true only
    // when the user has configured a personal provider.
    isPersonalProviderConfigured: Boolean(data?.is_personal_provider_configured),
    providerCount: data?.provider_count ?? 0,
    // The active provider's context window in tokens, for the composer's budget
    // readout; null when no personal provider is configured.
    contextWindow: data?.context_window ?? null,
  };
};
