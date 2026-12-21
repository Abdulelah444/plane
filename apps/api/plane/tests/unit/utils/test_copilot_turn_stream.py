# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The background turn's Redis event stream: append and resume by entry id."""

import pytest

from plane.utils.copilot_turn_stream import (
    append_event,
    is_cancelled,
    read_events_since,
    set_cancelled,
)


class FakeRedis:
    """A minimal in-memory Redis that implements exactly the stream surface.

    Entry ids are zero-padded so they sort correctly as strings, matching how
    the real client hands back ``<millis>-<seq>`` ids.
    """

    def __init__(self):
        self._streams = {}
        self._kv = {}
        self._next = 0

    def xadd(self, key, fields):
        self._next += 1
        entry_id = f"{self._next:012d}-0"
        self._streams.setdefault(key, []).append((entry_id, dict(fields)))
        return entry_id

    def xrange(self, key, min="-", max="+", **kwargs):
        entries = self._streams.get(key, [])
        result = []
        for entry_id, fields in entries:
            if min == "-":
                include = True
            elif str(min).startswith("("):
                include = entry_id > str(min)[1:]
            else:
                include = entry_id >= str(min)
            if include:
                result.append((entry_id, fields))
        return result

    def expire(self, key, ttl):
        return True

    def set(self, key, value, ex=None):
        self._kv[key] = value
        return True

    def get(self, key):
        return self._kv.get(key)


@pytest.mark.unit
class TestCopilotTurnStream:
    def test_replays_events_in_order(self):
        redis = FakeRedis()
        append_event(redis, "turn-1", {"type": "text_delta", "text": "a"})
        append_event(redis, "turn-1", {"type": "text_delta", "text": "b"})
        append_event(redis, "turn-1", {"type": "done", "proposed": []})

        events = read_events_since(redis, "turn-1")

        assert [e["text"] for _, e in events if e["type"] == "text_delta"] == ["a", "b"]
        assert events[-1][1]["type"] == "done"

    def test_resumes_strictly_after_last_event_id(self):
        redis = FakeRedis()
        ids = [
            append_event(redis, "turn-1", {"type": "text_delta", "text": "a"}),
            append_event(redis, "turn-1", {"type": "text_delta", "text": "b"}),
            append_event(redis, "turn-1", {"type": "text_delta", "text": "c"}),
        ]

        # A reconnect from the first event id replays only what came after it.
        events = read_events_since(redis, "turn-1", last_id=ids[0])
        assert [e["text"] for _, e in events] == ["b", "c"]

        # From the last id there is nothing new.
        assert read_events_since(redis, "turn-1", last_id=ids[2]) == []

    def test_a_different_turn_does_not_leak(self):
        redis = FakeRedis()
        append_event(redis, "turn-1", {"type": "text_delta", "text": "1"})
        append_event(redis, "turn-2", {"type": "text_delta", "text": "2"})

        assert [e["text"] for _, e in read_events_since(redis, "turn-2")] == ["2"]
        assert [e["text"] for _, e in read_events_since(redis, "turn-1")] == ["1"]

    def test_cancel_flag_survives_and_is_checked(self):
        redis = FakeRedis()
        assert is_cancelled(redis, "turn-1") is False
        set_cancelled(redis, "turn-1")
        assert is_cancelled(redis, "turn-1") is True
        assert is_cancelled(redis, "turn-2") is False