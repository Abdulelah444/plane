# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The turn stream reader: everything already written, then only what is new.

Driven against the real Redis that the running app uses, because the two bugs
that matter here are Redis-protocol ones a fake cannot catch: ``XREAD`` wants
``0`` (not ``-``) to read from the start, and a blocking read must return the
moment the worker appends rather than after a sleep.
"""

import threading
import time
import uuid

import pytest

from plane.utils.copilot_turn_stream import append_event, read_events_after, redis_client


@pytest.fixture()
def turn_id():
    """A throwaway turn id, so each test reads its own stream."""
    return f"test-{uuid.uuid4()}"


@pytest.mark.unit
class TestReadEventsAfter:
    def test_a_fresh_viewer_reads_the_backlog(self, turn_id):
        redis = redis_client()
        append_event(redis, turn_id, {"type": "text_delta", "text": "one"})
        append_event(redis, turn_id, {"type": "text_delta", "text": "two"})

        events = read_events_after(redis, turn_id)

        # Each read is ``(entry_id, event)``: the id is the SSE ``id:`` line.
        assert [event["text"] for _entry_id, event in events] == ["one", "two"]

    def test_a_cursor_resumes_strictly_after_it(self, turn_id):
        redis = redis_client()
        first = append_event(redis, turn_id, {"type": "text_delta", "text": "one"})
        append_event(redis, turn_id, {"type": "text_delta", "text": "two"})

        events = read_events_after(redis, turn_id, first)

        # The event the client already saw is never replayed.
        assert [event["text"] for _entry_id, event in events] == ["two"]

    def test_a_blocking_read_returns_as_soon_as_a_chunk_arrives(self, turn_id):
        redis = redis_client()
        start = append_event(redis, turn_id, {"type": "text_delta", "text": "start"})
        result = {}

        def reader():
            began = time.monotonic()
            result["events"] = read_events_after(redis, turn_id, start, block_ms=5000)
            result["waited"] = time.monotonic() - began

        thread = threading.Thread(target=reader)
        thread.start()
        # The reader is now parked in XREAD BLOCK; the next append wakes it.
        time.sleep(0.3)
        append_event(redis, turn_id, {"type": "text_delta", "text": "late"})
        thread.join(timeout=5)

        assert [event["text"] for _entry_id, event in result["events"]] == ["late"]
        # It must not have waited out the 5s block: the append woke it.
        assert result["waited"] < 2, result["waited"]

    def test_an_empty_stream_reads_nothing_without_blocking(self, turn_id):
        assert read_events_after(redis_client(), turn_id) == []
