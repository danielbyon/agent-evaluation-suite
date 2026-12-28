"""Exercise the guest ping with byte buffers and a fake listener only."""

import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from aes_m1 import codex_ping as ping
from aes_m1.synthetic_inference import _events


ATTEMPT = "a" * 32
USER = {
    "type": "message", "role": "user",
    "content": [{"type": "input_text", "text": f"AES ping {ATTEMPT}"}],
}
BODY = {
    "model": "aes-synthetic", "input": [USER], "stream": True, "store": False,
    "tool_choice": "auto", "parallel_tool_calls": False, "tools": [],
    "reasoning": {}, "include": ["reasoning.encrypted_content"],
}


def exchange(raw, *, target="/v1/responses", extra="", length=None):
    """Feed the standard HTTP handler one in-memory request without a socket."""
    request = (
        f"POST {target} HTTP/1.1\r\nHost: 127.0.0.1:32123\r\n"
        "Accept: text/event-stream\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(raw) if length is None else length}\r\n{extra}\r\n"
    ).encode() + raw
    output = bytearray()
    stream = Mock()
    stream.makefile.return_value = io.BytesIO(request)
    stream.sendall.side_effect = output.extend
    server = SimpleNamespace(server_address=("127.0.0.1", 32123), attempt=ATTEMPT, delivered=False)
    ping._PingHandler(stream, ("127.0.0.1", 12345), server)
    headers, data = bytes(output).split(b"\r\n\r\n", 1)
    return server.delivered, headers, data


class CodexPingTests(unittest.TestCase):
    def test_fixed_reply_with_and_without_declared_metadata(self):
        developer = {
            "role": "developer", "type": "message", "id": "msg_example",
            "content": [{"type": "input_text", "text": "Public fixture context"}],
        }
        for body in (BODY, BODY | {
            "input": [developer, USER], "prompt_cache_key": "public-example",
            "parallel_tool_calls": True, "tools": [{"type": "function", "name": "unused"}],
        }):
            delivered, headers, data = exchange(json.dumps(body).encode())
            self.assertTrue(delivered)
            self.assertIn(b"200 OK", headers)
            self.assertIn(b"Content-Type: text/event-stream", headers)
            self.assertIn(f"Content-Length: {len(data)}".encode(), headers)
            self.assertEqual(data, _events(ATTEMPT))

    def test_reject_wrong_prompt_history_and_actions(self):
        for change in (
            {"input": [USER, USER]}, {"input": []}, {"model": "other"},
            {"input": [USER | {"content": [{"type": "input_text", "text": "other"}]}]},
            {"input": [{"type": "function_call"}, USER]}, {"input": [USER | {"role": "assistant"}]},
            {"stream": 1}, {"store": True}, {"tool_choice": "required"},
            {"parallel_tool_calls": 0}, {"previous_response_id": "unrelated"},
        ):
            with self.subTest(change=change):
                delivered, headers, data = exchange(json.dumps(BODY | change).encode())
                self.assertFalse(delivered)
                self.assertIn(b"400", headers)
                self.assertEqual(data, b"")

    def test_malformed_or_ambiguous_input(self):
        raw = json.dumps(BODY).encode()
        for body in (b"{", b"\xff", b"null", b'{"stream":true,' + raw[1:]):
            self.assertFalse(exchange(body)[0])
        for kwargs in (
            {"length": len(raw) + 1}, {"length": 1048577}, {"target": "/other"},
            {"extra": "Content-Length: 10\r\n"}, {"extra": "Transfer-Encoding: chunked\r\n"},
            {"extra": "Content-Encoding: other\r\n"}, {"extra": "Host: other\r\n"},
        ):
            self.assertFalse(exchange(raw, **kwargs)[0])

    def test_disallowed_headers_with_public_placeholders(self):
        raw = json.dumps(BODY).encode()
        for name in ("Authorization", "Proxy-Authorization", "Cookie", "X-Api-Key"):
            with self.subTest(name=name):
                delivered, headers, data = exchange(raw, extra=f"{name}: AES-ping-example\r\n")
                self.assertFalse(delivered)
                self.assertIn(b"400", headers)
                self.assertEqual(data, b"")

    def test_only_one_loopback_connection_and_no_false_delivery(self):
        with patch.object(ping, "_PingServer") as listener, patch("builtins.print") as report:
            with self.assertRaises(ValueError):
                ping.serve_ping("other")
            listener.assert_not_called()
            server = listener.return_value.__enter__.return_value
            server.server_address = ("127.0.0.1", 32123)
            server.delivered = False
            with self.assertRaises(RuntimeError):
                ping.serve_ping(ATTEMPT)
            listener.assert_called_once_with(("127.0.0.1", 0), ping._PingHandler)
            server.handle_request.assert_called_once_with()
            report.assert_called_once_with("ready 32123", flush=True)
            server.delivered = True
            ping.serve_ping(ATTEMPT)
            self.assertEqual(server.handle_request.call_count, 2)
            report.assert_called_with(f"sent resp_{ATTEMPT}", flush=True)
