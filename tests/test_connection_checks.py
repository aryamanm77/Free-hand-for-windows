"""Saving is local; discovery is bounded and returns only safe error categories."""
from __future__ import annotations

from types import SimpleNamespace
import urllib.error

import pytest

from freehand import session, ui
from freehand.runtime import auth, providers
import test_connections as conn
import test_workbench as wb

client = wb.client


def test_save_requests_a_check_only_when_connection_details_change(client, monkeypatch):
    monkeypatch.setattr(ui, "list_models", lambda cfg: pytest.fail("saving must not contact the service"))
    config = {"provider": "openai-chat", "api_base": "https://work.example/v1", "auth": "api_key",
              "api_key_env": "FIXTURE_CHECK_KEY", "model": "custom"}
    status, made = conn.post(client, name="Work", config=config)
    assert status == 200 and made["check_required"] is True
    cid = made["id"]
    for change in ({}, {"model": "other"}, {"reasoning_effort": "low"}, {"max_output_tokens": 500},
                   {"api_base": "https://work.example/v1/"}):
        config.update(change)
        status, saved = conn.post(client, id=cid, name="Renamed", config=config)
        assert status == 200 and saved["check_required"] is False
    for change in ({"api_base": "https://other.example/v1"}, {"auth": "none"},
                   {"api_key_env": "FIXTURE_OTHER_KEY"}, {"provider": "openai-responses"},
                   {"gateway": {"api_base": "https://gateway.example/v1", "api_key_env": "FIXTURE_GATEWAY_KEY"}}):
        config.update(change)
        assert conn.post(client, id=cid, name="Work", config=config)[1]["check_required"] is True
    for extra in ({"key": "fixture-only"}, {"remove_key": True}):
        assert conn.post(client, id=cid, name="Work", config=config, **extra)[1]["check_required"] is True
    assert conn.post(client, id=cid, operation="activate")[1]["check_required"] is False
    assert conn.post(client, id="current", operation="activate")[1]["check_required"] is False
    assert conn.post(client, id=cid, operation="delete", confirm=True)[1]["check_required"] is False


@pytest.mark.parametrize("error,code,detail", [
    (urllib.error.HTTPError("https://fixture.invalid", 401, "fixture-private", {}, None), "unauthorized", "401"),
    (urllib.error.HTTPError("https://fixture.invalid", 403, "fixture-private", {}, None), "forbidden", "403"),
    (urllib.error.HTTPError("https://fixture.invalid", 404, "fixture-private", {}, None), "unsupported", "manually"),
    (urllib.error.HTTPError("https://fixture.invalid", 405, "fixture-private", {}, None), "unsupported", "manually"),
    (urllib.error.HTTPError("https://fixture.invalid", 429, "fixture-private", {}, None), "http", "429"),
    (urllib.error.HTTPError("https://fixture.invalid", 503, "fixture-private", {}, None), "http", "503"),
    (TimeoutError("fixture-private"), "timeout", "timed out"),
    (urllib.error.URLError(TimeoutError("fixture-private")), "timeout", "timed out"),
    (urllib.error.URLError("fixture-private"), "network", "network"),
    (auth.NeedLogin("fixture-private"), "credentials", "sign in"),
    (auth.AuthError("fixture-private"), "signin", "refresh"),
    (RuntimeError("fixture-private"), "unknown", "manually"),
])
def test_check_failure_keeps_saved_config_and_never_echoes_third_party_text(client, monkeypatch, error, code, detail):
    cid = conn.add(client, key="fixture-only-key")
    before = session.settings_path().read_bytes()

    def fail(cfg):
        raise error

    monkeypatch.setattr(ui, "list_models", fail)
    status, result = wb.post(client, "connection-models", id=cid)
    assert status == 502 and result["code"] == "discovery_" + code
    assert detail in result["error"] and "fixture-private" not in str(result)
    assert session.settings_path().read_bytes() == before


def test_sdk_errors_use_only_status_or_exception_category(client, monkeypatch):
    import anthropic
    request = SimpleNamespace(method="GET", url="https://fixture.invalid")
    response = SimpleNamespace(status_code=401, request=request, headers={})
    cid = conn.add(client)
    for error, code in [
        (anthropic.AuthenticationError("fixture-private", response=response,
                                       body={"private": "fixture-private"}), "unauthorized"),
        (anthropic.APITimeoutError(request=request), "timeout"),
        (anthropic.APIConnectionError(request=request, message="fixture-private"), "network"),
    ]:
        def fail(cfg):
            raise error
        monkeypatch.setattr(ui, "list_models", fail)
        status, result = wb.post(client, "connection-models", id=cid)
        assert status == 502 and result["code"] == "discovery_" + code
        assert "fixture-private" not in str(result)


@pytest.mark.parametrize("mode", ["compatible", "gateway", "chatgpt"])
def test_discovery_fetches_once_with_a_short_timeout(client, monkeypatch, mode):
    calls = []

    def get_json(url, token=None, timeout=None):
        calls.append((url, timeout))
        return {"data": [{"id": "fixture-model"}]}

    monkeypatch.setattr(auth, "get_json", get_json)
    config = {"provider": providers.CHAT, "api_base": "https://fixture.example/v1", "auth": "none"}
    if mode == "gateway":
        config["gateway"] = {"api_base": "https://gateway.example/v1", "api_key_env": "FIXTURE_GATEWAY_KEY"}
    elif mode == "chatgpt":
        config = {"provider": providers.RESPONSES, "auth": "chatgpt"}
        monkeypatch.setattr(auth.Store, "has_login", lambda self: True)

        def access_token(self, timeout=None):
            assert timeout in (None, 60)   # the refresh keeps its normal timeout: shortening it can sign out
            return "fixture-only-token"

        monkeypatch.setattr(auth.Store, "access_token", access_token)
    cid = conn.add(client, config=config)
    status, result = wb.post(client, "connection-models", id=cid)
    assert status == 200 and result["models"] == ["fixture-model"]
    assert len(calls) == 1 and calls[0][1] == 5 and calls[0][0].endswith("/models")
    if mode == "gateway":
        assert calls[0][0] == "https://gateway.example/v1/models"


def test_anthropic_discovery_does_not_retry_or_follow_pages(client, monkeypatch):
    calls = []

    class SDK:
        def __enter__(self):
            self.models = self
            return self

        def __exit__(self, *args):
            calls.append("closed")

        def list(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(data=[SimpleNamespace(id="fixture-claude", display_name="Fixture",
                                                         max_input_tokens=1000)])

    def make_client(token, base, **kwargs):
        calls.append(kwargs)
        return SDK()

    monkeypatch.setattr(providers, "anthropic_client", make_client)
    cid = conn.add(client, config={"provider": providers.ANTHROPIC, "auth": "api_key"}, key="fixture-only")
    status, result = wb.post(client, "connection-models", id=cid)
    assert status == 200 and result["models"] == ["fixture-claude"]
    assert calls == [{"max_retries": 0, "timeout": 5}, {"limit": 1000}, "closed"]


def test_empty_model_list_is_not_an_authentication_failure(client, monkeypatch):
    monkeypatch.setattr(ui, "list_models", lambda cfg: [])
    cid = conn.add(client)
    assert wb.post(client, "connection-models", id=cid) == (200, {"models": [], "current": "custom", "metadata": {}})
