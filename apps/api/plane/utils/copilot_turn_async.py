# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The turn event stream's blocking ``XREAD``, awaited on the ASGI event loop.

``redis.asyncio`` waits server-side like the sync client's ``XREAD BLOCK``, but
the wait is a coroutine: a turn's viewer costs nothing while it waits and the
worker goes on serving every other request (a sync read would freeze the whole
process for each block timeout).
"""

from __future__ import annotations

import redis.asyncio
from django.conf import settings

from plane.utils.copilot_turn_stream import _decode_entries, _stream_key


def redis_client():
    """The async client (called per stream, so tests can patch this like the sync one)."""
    if settings.REDIS_SSL and settings.REDIS_URL and settings.REDIS_URL.startswith("rediss://"):
        return redis.asyncio.Redis.from_url(settings.REDIS_URL, db=0, **settings.REDIS_SSL_KWARGS)
    return redis.asyncio.Redis.from_url(settings.REDIS_URL, db=0)


async def read_events_after(redis, turn_id, last_id=None, *, block_ms: int = 0) -> list[tuple[str, dict]]:
    """``copilot_turn_stream.read_events_after``, awaited: same cursors, same order."""
    key = _stream_key(turn_id)
    if not last_id:
        # No cursor yet: the backlog first, so a viewer that connects after the
        # turn started still sees everything (``-`` is an ``XRANGE`` marker that
        # Redis rejects here, and ``$`` alone would drop the backlog).
        backlog = _decode_entries(await redis.xread({key: "0"}))
        if backlog:
            return backlog
        if not block_ms:
            return []
        return _decode_entries(await redis.xread({key: "$"}, count=None, block=block_ms))
    # Exclusive already: an entry id returns only the entries after it.
    return _decode_entries(await redis.xread({key: last_id}, count=None, block=block_ms or None))
