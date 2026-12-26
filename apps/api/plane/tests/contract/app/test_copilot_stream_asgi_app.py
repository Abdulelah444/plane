# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The copilot's SSE endpoints stream live under ASGI, not in one lump.

Django consumes a sync streaming generator under ASGI with
``sync_to_async(list)``: the whole answer is collected and sent at the end, which
is how production behaved while runserver (WSGI) streamed fine. This test takes
the events endpoint down the ASGI path (an ``ASGIRequest``, the async reader) and
requires the first event to reach the client *before* the stream is over — the
rest does not exist yet when it is read.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from plane.app.views.ai_copilot import CopilotTurnEventsEndpoint
from plane.db.models import CopilotTurn
from plane.utils.copilot_turn_reader import TurnEventReader


def _frames(chunk) -> list[dict]:
    text = chunk.decode() if isinstance(chunk, bytes) else chunk
    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data: ")]


@pytest.mark.contract
class TestCopilotStreamsUnderAsgi:
    @pytest.mark.django_db(transaction=True)
    def test_turn_events_reach_the_client_before_the_turn_is_over(self, create_user, workspace, monkeypatch):
        import plane.utils.copilot_turn_async as async_stream
        import plane.utils.copilot_turn_reader as reader_module

        turn = CopilotTurn.objects.create(
            workspace=workspace,
            user=create_user,
            kind=CopilotTurn.KIND_PROPOSE,
            payload={"messages": [{"role": "user", "content": "hi"}]},
        )

        # Stands in for the worker, still running when the first event arrives: it
        # appends the rest only once the test has read that event.
        appended = asyncio.Event()
        #: Every event the reader has taken off the stream so far.
        taken = []

        class AsyncRedis:
            async def aclose(self):
                pass

        async def fake_read(redis, turn_id, last_id=None, *, block_ms=0):
            if last_id is None:
                return [("1-0", {"type": "text_delta", "text": "hel"})]
            await asyncio.wait_for(appended.wait(), 10)
            return [("2-0", {"type": "text_delta", "text": "lo"}), ("3-0", {"type": "done", "proposed": []})]

        monkeypatch.setattr(async_stream, "redis_client", lambda: AsyncRedis())
        monkeypatch.setattr(async_stream, "read_events_after", fake_read)
        monkeypatch.setattr(reader_module, "terminal", lambda turn_id: appended.is_set())

        async def no_connection(_):
            return None

        def no_lookup(pk, **kwargs):
            # The test's own thread holds the turn row; this connection cannot be
            # shared with the event loop, so the view's lookup answers from here.
            return SimpleNamespace(first=lambda: turn if str(pk) == str(turn.id) else None)

        async def run():
            instance = CopilotTurnEventsEndpoint()
            reader = TurnEventReader(turn.id, None, max_open_seconds=instance.MAX_OPEN_SECONDS)
            reader.read = lambda events: taken.extend(events) or TurnEventReader.read(reader, events)

            with (
                patch("plane.app.views.ai_copilot.CopilotTurn.objects.filter", no_lookup),
                patch("plane.utils.copilot_turn_reader.close_old_connections", no_connection),
            ):
                chunks = instance._async_event_stream(turn, reader).__aiter__()
                first = await asyncio.wait_for(chunks.__anext__(), 5)
                # Read while the rest does not exist yet: a reader that stacked
                # every read before handing one over has already taken the answer.
                assert [entry_id for entry_id, _ in taken] == ["1-0"]
                assert [frame["text"] for frame in _frames(first)] == ["hel"]
                appended.set()
                return [chunk async for chunk in chunks]

        rest = asyncio.run(run())

        assert [frame["text"] for chunk in rest for frame in _frames(chunk) if "text" in frame] == ["lo"]
        assert [frame["type"] for chunk in rest for frame in _frames(chunk)][-1] == "done"
