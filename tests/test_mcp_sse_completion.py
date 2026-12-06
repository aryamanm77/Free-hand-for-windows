"""A complete MCP reply need not wait for the event stream to close."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freehand import mcp


@pytest.mark.parametrize("failed", [False, True])
def test_http_returns_the_matching_reply_before_a_long_lived_stream_closes(failed):
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            reply = {"error": {"code": -32603, "message": "tool failed"}} if failed else {"result": {"ok": True}}
            events = [{"jsonrpc": "2.0", "method": "notifications/progress"},
                      {"jsonrpc": "2.0", "id": 999, "result": {"wrong": True}},
                      {"jsonrpc": "2.0", "id": message["id"], **reply}]
            for event in events:
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.flush()
            release.wait(3)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = mcp.Client("stream", {"url": f"http://127.0.0.1:{server.server_port}/mcp"}, timeout=0.25)
        if failed:
            with pytest.raises(mcp.McpError, match="^tool failed$"):
                client.request("tools/call")
        else:
            assert client.request("tools/call") == {"ok": True}
        assert not release.is_set()
    finally:
        release.set()
        server.shutdown()
        server.server_close()
