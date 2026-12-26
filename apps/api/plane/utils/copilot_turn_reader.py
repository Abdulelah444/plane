# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""One turn's event stream as SSE frames, for a WSGI and an ASGI reader alike.

The rules live here once — a closed thinking block, a stream that ends on a
terminal event or a terminal turn row, and the maximum time a stream stays open —
because the two readers differ only in *how* they wait: the WSGI one blocks on
``XREAD`` in its own thread, the ASGI one awaits ``redis.asyncio`` on the event
loop (a sync read there would block every other request on the worker).
"""

from __future__ import annotations

import json
import time

from asgiref.sync import sync_to_async
from django.db import close_old_connections

TERMINAL_TYPES = ("done", "error", "stopped")


class TurnEventReader:
    def __init__(self, turn_id, last_id, *, max_open_seconds: float):
        self.turn_id = str(turn_id)
        self.last_id = last_id
        self.deadline = time.monotonic() + max_open_seconds
        #: How long the current read waits for the next event (see ``next_block_ms``).
        self.block_ms = 0
        #: Set once a terminal event closed the turn.
        self.closed = False
        #: When the thinking block now showing started, or ``None``.
        self.thinking_started: float | None = None

    def read(self, events) -> list[str]:
        """The frames for one read; sets ``closed`` when a terminal event ends the turn."""
        frames = []
        for entry_id, event in events:
            self.last_id = str(entry_id)
            if event.get("type") == "reasoning_delta" and self.thinking_started is None:
                self.thinking_started = time.monotonic()
            frames.append(f"id: {self.last_id}\ndata: {json.dumps(event, default=str)}\n\n")
            if event.get("type") in TERMINAL_TYPES:
                self.closed = True
                return frames
        # A thinking block ends when a read that began in it holds anything else
        # — the next thought, a step or the answer — so the panel can collapse it
        # to "Thought for Ns" before the steps that follow it are shown. A read
        # that *ends* on the thought keeps it open: a provider that streams
        # reasoning on its own entry sends the content a moment later.
        if events and events[-1][1].get("type") != "reasoning_delta":
            frames.extend(self.end_thinking())
        return frames

    def end_thinking(self) -> list[str]:
        """The ``reasoning_done`` frame: an open thought always ends with the stream."""
        if self.thinking_started is None:
            return []
        seconds = max(1, round(time.monotonic() - self.thinking_started))
        self.thinking_started = None
        return [f"data: {json.dumps({'type': 'reasoning_done', 'seconds': seconds})}\n\n"]

    def next_block_ms(self, block_ms: int) -> int:
        """How long to wait for the next event: cut so no read overruns the deadline.

        Zero means the stream has been open ``max_open_seconds`` and closes.
        """
        self.block_ms = max(0, min(block_ms, int((self.deadline - time.monotonic()) * 1000)))
        return self.block_ms


def terminal(turn_id) -> bool:
    """Whether the turn row says the worker will write no more events.

    The worker appends every event the moment it has one, so a read that waited
    its whole block and saw nothing means the worker may have died — and a dead
    worker writes no ``done``, leaving the viewer to wait forever.
    """
    from plane.db.models import CopilotTurn

    close_old_connections()
    status = CopilotTurn.objects.filter(pk=turn_id).values_list("status", flat=True).first()
    return status is not None and status != CopilotTurn.STATUS_RUNNING


terminal_async = sync_to_async(terminal, thread_sensitive=False)
