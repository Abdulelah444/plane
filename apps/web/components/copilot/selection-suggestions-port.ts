/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { AICopilotService } from "@plane/services";
import type { TSelectionSuggestion, TSelectionSuggestionStreamEvent } from "@plane/types";
import type { TSelectionSuggestionReply, TSelectionSuggestionsPort } from "@plane/editor";

const copilotService = new AICopilotService();

/**
 * The selection dropdown's endpoint, for one workspace.
 *
 * The editor owns the dropdown and the timing; this is the seam where the app
 * hands it its own transport. Three things happen here and nowhere else: the
 * request is translated into the app's service call, the stream is folded into
 * the dropdown's reply shape, and a pick is recorded (the kind and the context,
 * never the text).
 *
 * A surface with no provider, a workspace over budget or a switched-off setting
 * answers an empty inferred list: the instant rows and the text box still work,
 * and nothing is sent to a model.
 */
export const selectionSuggestionsPort = (workspaceSlug: string): TSelectionSuggestionsPort => ({
  request: async ({ selection, context, signal, onPartial, cached }) => {
    let instant: TSelectionSuggestion[] = [];
    let inferred: TSelectionSuggestion[] = [];
    let reason: string | undefined;

    const reply = (isStreaming: boolean, isComplete: boolean): TSelectionSuggestionReply => ({
      instant,
      inferred,
      isStreaming,
      isComplete,
      reason,
    });

    await copilotService.streamSelectionSuggestions(
      workspaceSlug,
      { selection, context: context as unknown as Record<string, unknown>, cached },
      {
        signal,
        onEvent: (event: TSelectionSuggestionStreamEvent) => {
          if (event.type === "instant") {
            instant = event.items ?? [];
            onPartial?.(reply(true, false));
            return;
          }
          if (event.type === "suggestions") {
            inferred = event.items ?? [];
            reason = event.reason ?? reason;
            onPartial?.(reply(event.partial !== false, event.partial === false));
          }
        },
      }
    );

    return reply(false, true);
  },

  recordPick: ({ kind, textKind, sectionKey }) => {
    // Fire and forget: a lost pick costs a little ranking, never a selection.
    void copilotService
      .recordSelectionPick(workspaceSlug, { kind, text_kind: textKind, section_key: sectionKey })
      .catch(() => undefined);
  },
});
