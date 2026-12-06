"""Provider HTTP headers on the wire, including the standalone runtime copied into containers."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from fake_providers import FakeChat, _Server
from fakes import FakeResponses, make_session, meta, say, send_json
from freehand import __version__
from freehand.runtime import agent as runtime, providers


@pytest.mark.parametrize("provider", ["openai-chat", "openai-responses"])
@pytest.mark.parametrize("stream", [False, True], ids=["json", "sse"])
@pytest.mark.parametrize("standalone", [False, True], ids=["package", "standalone"])
def test_provider_http_user_agent_passes_gateway_check(tmp_path, monkeypatch, provider, stream, standalone):
    if provider == "openai-chat":
        entry = {"content": "ok"}
        srv = FakeChat([entry if stream else ("json", entry)])
    else:
        srv = FakeResponses([[say("ok")]])
    handler_class = srv.httpd.RequestHandlerClass
    original_post = handler_class.do_POST

    def check_user_agent(handler):
        # Simulate the reported gateway rule without contacting Cloudflare or a real model API.
        if handler.headers.get("User-Agent", "").startswith("Python-urllib/"):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.send_response(403)
            handler.end_headers()
            handler.wfile.write(b"error code: 1010")
        else:
            original_post(handler)

    monkeypatch.setattr(handler_class, "do_POST", check_user_agent)
    try:
        h = make_session(tmp_path, srv.url + "/v1", provider=provider, stream=stream)
        if standalone:
            result = subprocess.run([sys.executable, "-I", str(h / "src" / "agent.py")],
                                    env={**os.environ, "FREEHAND_SESSION": str(h)},
                                    capture_output=True, text=True, timeout=20)
            assert result.returncode == 0, result.stderr
        else:
            assert runtime.Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "ok"
    assert len(srv.headers) == 1
    headers = {k.lower(): v for k, v in srv.headers[0].items()}
    assert headers["user-agent"] == f"freehand/{__version__}"
    assert headers["content-type"] == "application/json"
    path = "/chat/completions" if provider == "openai-chat" else "/responses"
    assert srv.paths == ["/v1" + path]


@pytest.mark.parametrize("header_name", [None, "User-Agent", "user-agent", "USER-AGENT", "uSeR-aGeNt"])
def test_post_user_agent_preserves_explicit_headers_and_uses_running_version(tmp_path, header_name):
    received = []

    def respond(handler, index, body):
        received.append(handler.headers.get_all("User-Agent"))
        send_json(handler, 200, {"ok": True})

    srv = _Server(respond)
    headers = {"Content-Type": "application/json", "X-Test-Header": "unchanged"}
    expected = f"freehand/{runtime.VERSION}"
    if header_name:
        headers[header_name] = expected = "custom-client/1.0"
    original_headers = dict(headers)
    agent = runtime.Agent(tmp_path / "session")
    # Resuming a session from an older release must not misidentify the running client.
    agent.meta["version"] = "0.0.0"
    body = {"model": "fake", "stream": False}
    try:
        assert providers._post(agent, srv.url, headers, body, None) == {"ok": True}
    finally:
        srv.close()
    assert received == [[expected]]
    assert headers == original_headers
    assert srv.headers[0]["x-test-header"] == "unchanged"
    assert srv.headers[0]["content-type"] == "application/json"
    assert srv.requests == [body]


def test_post_user_agent_does_not_hide_unrelated_forbidden_errors(tmp_path):
    def respond(handler, index, body):
        send_json(handler, 403, {"error": {"message": "permission denied"}})

    srv = _Server(respond)
    try:
        with pytest.raises(providers.HTTPStatusError) as error:
            providers._post(runtime.Agent(tmp_path / "session"), srv.url, {}, {}, None)
    finally:
        srv.close()
    assert error.value.status == 403 and "permission denied" in error.value.body
    assert len(srv.requests) == 1
    assert srv.headers[0]["user-agent"] == f"freehand/{__version__}"
