# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.middleware.gzip import GZipMiddleware


class GZipExceptEventStreamMiddleware(GZipMiddleware):
    """Gzip for ordinary responses, and never for a streamed one.

    ``GZipMiddleware`` compresses a whole body, which means buffering it until
    it ends. On a server-sent event stream that turns a token-by-token answer
    into one lump delivered when the turn finishes, so the stream is passed
    through untouched. A ``text/event-stream`` response is not something anyone
    asks to gzip, and the copilot's own SSE views set ``Cache-Control: no-cache``
    and ``X-Accel-Buffering: no`` — this is the one hop that could still hold it.
    """

    def process_response(self, request, response):
        if response.get("Content-Type", "").startswith("text/event-stream"):
            return response
        return super().process_response(request, response)
