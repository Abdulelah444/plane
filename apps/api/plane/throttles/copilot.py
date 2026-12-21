# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Rate limit for copilot turn endpoints.

``AnonRateThrottle`` (the default) only binds anonymous callers, so an
authenticated user could otherwise hammer the copilot with no bound. This
throttle keys on the signed-in user and caps how many turns one person may
start per minute — a guard against runaway loops, not a billing tool.
"""

from rest_framework.throttling import UserRateThrottle


class CopilotTurnRateThrottle(UserRateThrottle):
    """Turns per minute per user, read from ``copilot_turn`` in the DRF rates."""

    scope = "copilot_turn"
