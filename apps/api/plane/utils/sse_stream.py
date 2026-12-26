# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Serve an SSE generator live under ASGI (gunicorn+uvicorn), not in one lump.

Django's ``StreamingHttpResponse`` takes an async iterator as is, but a sync
generator under ASGI it consumes with ``sync_to_async(list)`` — the whole stream
is collected and sent once the turn is over, which is what production did while
runserver (WSGI) streamed live. So a view whose generator blocks on the model
gives ASGI a generator that runs it in a thread and hands each chunk over as it
appears. WSGI/runserver keeps the plain sync generator.
"""

from __future__ import annotations

import asyncio
import queue
import threading

from django.db import close_old_connections
from django.http import StreamingHttpResponse

from plane.utils.exception_logger import log_exception


def is_asgi(request) -> bool:
    """Whether this request is served by ASGI (``ASGIRequest``) rather than WSGI."""
    return request._request.__class__.__name__ == "ASGIRequest"


def sse_response(chunks, *, asgi: bool) -> StreamingHttpResponse:
    """The ``text/event-stream`` response for ``chunks``.

    With ``asgi`` an async generator may be passed as is, while a blocking sync
    generator is run in a thread — never on the loop, which a worker shares with
    every other request. Without it (WSGI) ``chunks`` is used as it is.
    """
    iterable = chunks if hasattr(chunks, "__aiter__") or not asgi else _in_thread(chunks)
    response = StreamingHttpResponse(iterable, content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


async def _in_thread(produce):
    """Yield what the blocking generator ``produce`` yields, the moment it exists."""
    loop = asyncio.get_running_loop()
    chunks: queue.Queue = queue.Queue()
    stop = threading.Event()

    def run():
        # Not an ASGI request: its DB connection would idle in the pool forever.
        close_old_connections()
        try:
            for chunk in produce:
                while not stop.is_set():
                    try:
                        chunks.put(chunk, timeout=1)
                        break
                    except queue.Full:
                        continue
        except BaseException as e:  # noqa: BLE001 - re-raised on the loop, which logs it
            chunks.put(e)
        finally:
            chunks.put(None)
            close_old_connections()

    threading.Thread(target=run, daemon=True).start()
    try:
        while True:
            chunk = await loop.run_in_executor(None, chunks.get)
            if chunk is None:
                return
            if isinstance(chunk, BaseException):
                log_exception(chunk)
                return
            yield chunk
    finally:
        stop.set()
