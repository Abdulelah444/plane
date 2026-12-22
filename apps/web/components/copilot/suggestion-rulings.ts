/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * A ruling on one suggestion, collected before it is applied.
 *
 * ``approve`` and ``reject`` are decisions the shared resume path executes (one
 * request settles every ruling at once). ``clear`` removes a ruling made by
 * mistake. Snooze is not a ruling: it acts immediately and per person, so it
 * never appears here.
 */
export type TSuggestionRuling = { action: "approve" } | { action: "reject"; note?: string } | { action: "clear" };
