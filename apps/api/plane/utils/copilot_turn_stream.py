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


def read_events_after(redis, turn_id, last_id=None, *, block_ms: int = 0) -> list[tuple[str, dict]]:
    """Read a turn's stream, waiting up to ``block_ms`` for new entries.

    This is the streaming reader: ``XREAD BLOCK`` returns the moment the worker
    appends the next event instead of the caller sleeping between polls, so a
    token reaches the browser as soon as it is written. ``block_ms=0`` behaves
    like ``read_events_since`` (everything already there, no waiting).

    ``BLOCK`` is a server-side wait — Redis gets no client traffic while the
    reader sleeps — so it costs nothing to hold one open per connected viewer.
    The blocking read resumes strictly after ``last_id``; the caller keeps the
    stream's own order.
    """
    key = _stream_key(turn_id)
    if not last_id:
        # No cursor yet: take the backlog first, so a viewer that connects after
        # the turn started still sees everything. ``XREAD`` reads from the start
        # with ``0`` (``-`` is an ``XRANGE`` marker and Redis rejects it), and
        # ``$`` would mean "only what arrives from now on", dropping the backlog.
        backlog = _decode_entries(redis.xread({key: "0"}))
        if backlog:
            return backlog
        if not block_ms:
            return []
        # Nothing written yet: wait for the first event instead of spinning.
        return _decode_entries(redis.xread({key: "$"}, count=None, block=block_ms))
    # ``XREAD`` is already exclusive: an entry id returns only the entries after
    # it (the ``(`` prefix is ``XRANGE``/``XREVRANGE`` syntax and Redis rejects
    # it here), so resuming never replays the event the client already saw.
    return _decode_entries(redis.xread({key: last_id}, count=None, block=block_ms or None))


def _decode_entries(batches) -> list[tuple[str, dict]]:
    events = []
    for _key, entries in batches or []:
        for entry_id, fields in entries:
            data = fields.get("data", fields.get(b"data")) if isinstance(fields, dict) else None
            if isinstance(data, bytes):
                data = data.decode("utf-8")
            if data is None:
                continue
            events.append((_decode(entry_id), json.loads(data)))
    return events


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
