# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Redis-backed event stream for a background copilot turn.

A turn's worker appends every SSE event to a Redis stream keyed by its turn id;
the ``GET turns/<id>/events`` endpoint replays that stream. The SSE ``id:`` line
is the Redis stream entry id, so a reconnect sends it back as ``Last-Event-ID``
and resumes from exactly where the connection dropped. The stream (and the
cancel flag) carries a TTL, so an abandoned turn cleans itself up.
"""

from __future__ import annotations

import json

# How long a turn's stream and cancel flag live once the turn stops being
# written to. Generous enough to cover a long turn plus a delayed reconnect;
# a reload after the TTL still recovers the messages from the database.
TURN_STREAM_TTL_SECONDS = 24 * 60 * 60


def redis_client():
    """The shared Redis connection, imported lazily so tests can patch it."""
    from plane.settings.redis import redis_instance

    return redis_instance()


def _stream_key(turn_id) -> str:
    return f"copilot:turn:{turn_id}"


def _cancel_key(turn_id) -> str:
    return f"copilot:turn:{turn_id}:cancel"


def _decode(value):
    """redis-py returns bytes by default; normalise to str for SSE ids/JSON."""
    return value.decode("utf-8") if isinstance(value, bytes) else value


def append_event(redis, turn_id, event: dict) -> str:
    """Write one event to a turn's stream and keep the stream's TTL fresh.

    Returns the Redis stream entry id (the SSE ``id:``).
    """
    key = _stream_key(turn_id)
    entry_id = redis.xadd(key, {"data": json.dumps(event, default=str)})
    redis.expire(key, TURN_STREAM_TTL_SECONDS)
    return _decode(entry_id)


def read_events_since(redis, turn_id, last_id=None) -> list[tuple[str, dict]]:
    """Read a turn's stream, optionally resuming strictly after ``last_id``.

    Returns ``[(entry_id, event), ...]`` in stream order. ``last_id`` is an SSE
    ``Last-Event-ID`` (a Redis stream entry id): events from the exact id are
    excluded, so a replay never duplicates the event the client already saw.
    """
    key = _stream_key(turn_id)
    entries = redis.xrange(key, min=f"({last_id}" if last_id else "-", max="+")
    events = []
    for entry_id, fields in entries:
        data = None
        if isinstance(fields, dict):
            data = fields.get("data", fields.get(b"data"))
            if isinstance(data, bytes):
                data = data.decode("utf-8")
        if data is None:
            continue
        events.append((_decode(entry_id), json.loads(data)))
    return events


def set_cancelled(redis, turn_id) -> None:
    redis.set(_cancel_key(turn_id), "1", ex=TURN_STREAM_TTL_SECONDS)


def is_cancelled(redis, turn_id) -> bool:
    return bool(redis.get(_cancel_key(turn_id)))