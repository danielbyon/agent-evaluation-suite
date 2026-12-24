"""Single-use guest fixture for the public Codex 0.180.0 ping.

Run only in the disposable task guest. The parent supplies the public attempt
ID and reads a ready port followed by a response ID on successful delivery.
No request data is logged. The guest supervisor owns the process deadline.
"""

from http.server import BaseHTTPRequestHandler
import json
import re
from socketserver import TCPServer
import sys


_MAX_BODY = 1024 * 1024
_FIELDS = {
    "model", "input", "stream", "store", "tools", "tool_choice", "parallel_tool_calls",
    "reasoning", "include", "prompt_cache_key", "prompt_cache_options", "text",
    "client_metadata", "service_tier", "stream_options",
}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def _message(item, role):
    return (
        type(item) is dict and item.keys() <= {"type", "role", "id", "content"}
        and item.get("type") == "message" and item.get("role") == role
        and type(item.get("content")) is list and bool(item["content"])
        and all(type(span) is dict and span.keys() == {"type", "text"}
                and span["type"] == "input_text" and type(span["text"]) is str
                for span in item["content"])
    )


def _reply(attempt, raw):
    """Accept one fixed user message. Tool declarations never trigger actions."""
    body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if type(body) is not dict or not body.keys() <= _FIELDS:
        raise ValueError("unexpected ping fields")
    items = body.get("input")
    tools = body.get("tools", [])
    if (
        body.get("model") != "aes-synthetic" or body.get("stream") is not True
        or body.get("store") is not False or body.get("tool_choice") != "auto"
        or type(body.get("parallel_tool_calls")) is not bool
        or type(body.get("reasoning")) is not dict or type(body.get("include")) is not list
        or type(tools) is not list or any(type(tool) is not dict for tool in tools)
        or type(items) is not list or not items
        or not all(_message(item, "developer") for item in items[:-1])
        or not _message(items[-1], "user")
        or items[-1]["content"] != [{"type": "input_text", "text": f"AES ping {attempt}"}]
    ):
        raise ValueError("unexpected ping request")

    # Keep this standalone guest file byte-compatible with the offline fixture.
    response_id = f"resp_{attempt}"
    events = (
        {"type": "response.created", "response": {"id": response_id}},
        {"type": "response.output_item.done", "item": {
            "type": "message", "role": "assistant", "id": f"msg_{attempt}",
            "content": [{"type": "output_text", "text": f"AES OK {attempt}"}],
        }},
        {"type": "response.completed", "response": {
            "id": response_id,
            "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        }},
    )
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"
        for event in events
    ).encode("ascii")


class _PingHandler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        self.send_response_only(code)
        self.end_headers()

    def do_POST(self):
        self.close_connection = True
        headers = self.headers
        sizes = headers.get_all("Content-Length", [])
        if (
            self.path != "/v1/responses"
            or headers.get_all("Host") != [f"127.0.0.1:{self.server.server_address[1]}"]
            or headers.get_all("Content-Type") != ["application/json"]
            or headers.get_all("Accept") != ["text/event-stream"]
            or any(name in headers for name in (
                "Transfer-Encoding", "Content-Encoding", "Authorization",
                "Proxy-Authorization", "Cookie", "X-Api-Key",
            ))
            or len(sizes) != 1 or not re.fullmatch(r"[1-9][0-9]{0,6}", sizes[0])
            or int(sizes[0]) > _MAX_BODY
        ):
            self.send_error(400)
            return
        size = int(sizes[0])
        raw = self.rfile.read(size)
        try:
            if len(raw) != size:
                raise ValueError("short body")
            reply = _reply(self.server.attempt, raw)
        except (ValueError, RecursionError):
            self.send_error(400)
            return
        self.send_response_only(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(reply)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(reply)
        self.wfile.flush()
        self.server.delivered = True


class _PingServer(TCPServer):
    timeout = 30
    delivered = False

    def handle_error(self, request, client_address):
        self.delivered = False


def serve_ping(attempt: str) -> None:
    """Handle one connection on a guest loopback port chosen by the OS."""
    if type(attempt) is not str or not re.fullmatch(r"[0-9a-f]{32}", attempt):
        raise ValueError("invalid ping attempt")
    with _PingServer(("127.0.0.1", 0), _PingHandler) as server:
        server.attempt = attempt
        print(f"ready {server.server_address[1]}", flush=True)
        server.handle_request()
        if not server.delivered:
            raise RuntimeError("ping incomplete")
    print(f"sent resp_{attempt}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("expected one public attempt ID")
    serve_ping(sys.argv[1])
