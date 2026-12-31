#!/usr/bin/env python3
"""A deterministic, OpenAI-compatible stub AI provider for local testing.

Serves the endpoints the copilot/templates generation call through the OpenAI
SDK (`base_url`), returning fixed, scripted responses so generation tests can
assert exact outcomes. Self-contained (stdlib only); no API keys.

Run:
    python3 docs/qa/stub_provider.py [--port 9099] [--script docs/qa/stub_script.json]

Endpoints:
    POST /v1/chat/completions   -> a scripted chat completion or tool call
    GET  /v1/models             -> one model named "stub-model"
"""

import argparse
import json
import os
import time
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


DEFAULT_SCRIPT = {
    # Each key is a marker string matched against the last user message; the
    # value is the completion to return. First match wins; fallback is "ok".
    "section": {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": '```json\n{"blocks":[{"type":"prose","text":["One line of prose."]}]}\n```',
                }
            }
        ]
    },
    "default": {"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
}


class Handler(BaseHTTPRequestHandler):
    script = DEFAULT_SCRIPT
    #: The text the stub last used for ``$last_tool_result`` — served at
    #: ``/v1/last-spec`` so a spec can assert the attachment content it read
    #: reached the tool call whole, not a truncated copy.
    last_spec_text = ""

    def _send(self, payload, code=200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            return self._send({"object": "list", "data": [{"id": "stub-model", "object": "model"}]})
        if self.path.startswith("/v1/last-spec"):
            return self._send({"text": self.last_spec_text})
        self._send({"error": {"message": "not found"}}, 404)

    @staticmethod
    def _substitute(req, message):
        """Fill a scripted tool call's arguments from the request itself.

        Four placeholders keep the spec file in one place — it is never pasted
        into the script:

        * ``"arguments": "{\\"attachment_id\\": \\"$attachment_id\\"}"`` — the id of
          the first ``attachment id: <id>`` the request's messages mention, so a
          turn can read the file the user attached. The id has the shape the
          server prints; its length varies, so match the whole ``attachment id:``
          token rather than the dashed uuid alone;
        * ``"arguments": "{\\"document_id\\": \\"$document_id\\"}"`` — the id of
          the first ``document id: <id>`` the request's messages mention, so a
          turn can read a stored document with ``document_read``;
        * ``"arguments": "$last_tool_result"`` — the ``text`` of the last
          ``<tool_result>`` in the conversation (the ``read_attachment`` result the
          model just got), so ``create_template`` receives exactly the spec file
          that was attached, read whole;
        * ``"arguments_from": "<path>"`` — a file on disk, used verbatim;
        * ``"merge_env": {"<arg>": "<ENV VAR>"}`` — values merged into the parsed
          arguments from the stub's environment (the QA project id the model names
          on the call, taken from ``PLAPP_PROJECT_ID``, never hardcoded).
        """
        messages = req.get("messages") or []
        att_match = re.search(
            r"attachment id:\s*([0-9A-Za-z_-]+)",
            " ".join(str(m.get("content") or "") for m in messages),
        )
        doc_match = re.search(
            r"document id:\s*([0-9A-Za-z_-]+)",
            " ".join(str(m.get("content") or "") for m in messages),
        )

        spec_text = ""
        for entry in reversed(messages):
            if entry.get("role") != "tool" or not isinstance(entry.get("content"), str):
                continue
            # The tool message may carry a trailing instruction after the fence
            # (the working-note ask is appended to the last message), so take the
            # <tool_result>…</tool_result> span itself, not the whole content.
            matches = re.findall(r"<tool_result>\s*(.*?)\s*</tool_result>", entry["content"], flags=re.S)
            inner = matches[-1].strip() if matches else entry["content"].strip()
            try:
                payload = json.loads(inner)
            except Exception:
                payload = None
            if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                spec_text = payload["text"]
                break

        out = dict(message)
        tool_calls = out.get("tool_calls")
        if isinstance(tool_calls, list):
            substituted = []
            for call in tool_calls:
                call = dict(call)
                arguments = call.get("arguments") or (call.get("function") or {}).get("arguments") or "{}"
                source = call.get("arguments_from")
                if source:
                    with open(source) as handle:
                        arguments = handle.read()
                    Handler.last_spec_text = arguments
                if arguments.strip() == "$last_tool_result":
                    arguments = spec_text
                    Handler.last_spec_text = spec_text
                arguments = arguments.replace("$attachment_id", att_match.group(1) if att_match else "")
                arguments = arguments.replace("$document_id", doc_match.group(1) if doc_match else "")
                merge_env = call.get("merge_env")
                if isinstance(merge_env, dict) and merge_env:
                    parsed = json.loads(arguments)
                    for name, var in merge_env.items():
                        value = os.environ.get(str(var))
                        if value:
                            parsed[name] = value
                    arguments = json.dumps(parsed)
                if isinstance(call.get("function"), dict):
                    call["function"] = {**call["function"], "arguments": arguments}
                else:
                    call["arguments"] = arguments
                substituted.append(call)
            out["tool_calls"] = substituted
        return out

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            req = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            req = {}

        if getattr(self, "delay", 0):
            time.sleep(self.delay)

        if self.path.endswith("/chat/completions"):
            messages = req.get("messages") or []
            # The user's words, newest first: the copilot puts its own context
            # after them, so a script's key is matched against each in turn.
            user_texts = [
                m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"
            ]
            last_user = user_texts[0] if user_texts else ""
            # Section generation names the section on its own line
            # ("Section: What it is"), so match the script key against THAT line
            # only. Matching the whole conversation picks up headings and column
            # labels from other sections' schemas and answers the wrong section.
            system = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
            section_line = ""
            match = re.search(r"Section:\s*(.+)", system)
            if match:
                section_line = match.group(1).strip().lower()

            chosen = None
            if section_line:
                for key, entry in self.script.items():
                    if key == "default":
                        continue
                    heading = (entry.get("heading") or key).lower()
                    if heading == section_line:
                        chosen = key
                        break
                if chosen is None:
                    # Fall back to a key that is contained in the section heading.
                    for key in self.script:
                        if key != "default" and re.search(
                            r"(?<![\w-])" + re.escape(key.lower()) + r"(?![\w-])", section_line
                        ):
                            chosen = key
                            break
            # A script key may also name a line of a user message — the editor's
            # selection suggestions say "The text is code.", so a script can answer
            # per selection kind with one key that is not another key's substring.
            # Several keys can match one message, so the longest match wins.
            if chosen is None and last_user:
                for text in user_texts:
                    hit = None
                    for key, entry in self.script.items():
                        if key == "default" or not isinstance(entry, dict) or "match" not in entry:
                            continue
                        if re.search(r"(?<!\w)" + re.escape(str(entry["match"])) + r"(?!\w)", text):
                            if hit is None or len(str(entry["match"])) > len(str(hit[0]["match"])):
                                hit = (entry, key)
                    if hit:
                        chosen = hit[1]
                        break
            body = self.script.get(chosen) or self.script.get("default") or self.script
            # Support messages as str (older test idiom) or dict.
            resp = body.get("choices") or [{"message": {"content": body}} if isinstance(body, str) else body]
            # A scripted turn that calls a read gets a second request. ``rounds``
            # answers by how many times this conversation has asked already, so
            # the stub can hand out tool calls once and then answer, the way a
            # real model finishes a turn instead of looping until the budget.
            rounds = body.get("rounds")
            if isinstance(rounds, list) and rounds:
                # The round is the number of read rounds already answered: each
                # one adds an assistant message and its tool results. Counting
                # requests would break on the usage-only call and on a per-request
                # instruction, so the conversation's shape is the cursor.
                count = sum(1 for m in messages if m.get("role") == "assistant")
                step = rounds[min(count, len(rounds) - 1)]
                resp = (step.get("choices") or [step]) if isinstance(step, dict) else [{"message": {"content": step}}]
            return self._send_chat(req, resp)

        self._send({"error": {"message": "not found"}}, 404)

    def _send_chat(self, req, resp):
        """Answer a chat completion, streaming SSE chunks when `stream` is set.

        The copilot agent loop (propose_turn/resume_turn) always streams, so this
        supports the resume flow: the scripted entry may carry an optional
        ``tool_calls`` list alongside ``content`` which is emitted as the
        corresponding tool-call delta(s) before the text.
        """
        choice = resp[0] if resp else {"message": {"content": ""}}
        message = choice.get("message") or {}
        message = self._substitute(req, message)
        choice = {**choice, "message": message}
        resp = [choice, *resp[1:]]
        content = message.get("content") or ""
        # Optional inline working, written the way a model told to use tags does:
        # ``<thinking>`` first, then the answer. "before" (the default) streams
        # the thinking then the answer; "after" puts the answer first. The two
        # are split so the thinking can stream before the round's tool calls —
        # a model thinks before it acts.
        inline_thinking = message.get("inline_thinking") or ""
        thinking_text = f"<thinking>{inline_thinking}</thinking>" if inline_thinking else ""
        answer_text = content
        if inline_thinking and message.get("inline_thinking_after"):
            answer_text, thinking_text = thinking_text, answer_text
        tool_calls = message.get("tool_calls") or []

        stream_enabled = bool(req.get("stream"))
        if not stream_enabled:
            return self._send(
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion",
                    "model": req.get("model", "stub-model"),
                    "choices": resp,
                }
            )

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def emit(delta, finish=None):
            chunk = {
                "id": "chatcmpl-stub",
                "object": "chat.completion.chunk",
                "model": req.get("model", "stub-model"),
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

        # How the text is sliced into streamed pieces. Default: 24-char runs. A
        # message may ask for "leading-space" (pieces that start with their
        # whitespace, e.g. " template", " has") or "single-char", to exercise a
        # client that must not lose whitespace between pieces.
        split = message.get("split") or "24-char"

        def stream_text(text: str) -> None:
            if split == "leading-space":
                pieces = re.findall(r"\s*\S+|\s+$", text) or [""]
            elif split == "single-char":
                pieces = list(text) or [""]
            else:
                pieces = [text[i : i + 24] for i in range(0, max(len(text), 1), 24)]
            # One small run at a time so the client sees deltas.
            for piece in pieces:
                emit({"content": piece}, finish=None)
                self.wfile.flush()
                if self.chunk_delay:
                    time.sleep(self.chunk_delay)

        # A model thinks before it acts: the thinking streams, then its tool
        # calls, then the answer.
        stream_text(thinking_text)
        for tool_call in tool_calls:
            emit(
                {
                    "tool_calls": [
                        {
                            "index": tool_call.get("index", 0),
                            "id": tool_call.get("id", "call_stub"),
                            "type": "function",
                            "function": {
                                "name": tool_call.get("name") or tool_call.get("function", {}).get("name", ""),
                                "arguments": tool_call.get("arguments")
                                or tool_call.get("function", {}).get("arguments", "{}"),
                            },
                        }
                    ]
                },
                finish=None,
            )
        stream_text(answer_text)

        emit({}, finish="stop")
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    # Seconds between answer chunks: lets a test watch a stream arrive over time
    # from a provider that answers instantly in real life.
    chunk_delay = 0.0

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9099)
    parser.add_argument("--script", default=None, help="path to a JSON script file")
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="seconds to wait before answering, to imitate a slow local model",
    )
    args = parser.parse_args()

    if args.script:
        with open(args.script, encoding="utf-8") as fh:
            Handler.script = json.load(fh)

    Handler.delay = args.delay
    Handler.chunk_delay = float(os.environ.get("STUB_CHUNK_DELAY", "0") or 0)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"stub provider on http://127.0.0.1:{args.port}/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
