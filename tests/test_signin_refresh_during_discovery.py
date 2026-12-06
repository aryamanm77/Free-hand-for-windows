"""Model discovery never shortens the ChatGPT token refresh: a refresh cut short signs the person out.

The token endpoint rotates the refresh token when it accepts a refresh, and the rotated one arrives only in the
answer. Bound to the discovery's 5 s, a slow refresh can time out after the server has retired the old refresh
token; the next refresh (with the normal 60 s) then fails with refresh_token_reused and clears the sign-in.
"""
from __future__ import annotations

import argparse

import pytest

from fakes import FakeAuth, signed_in_store
from freehand import cli
from freehand.runtime import auth
import test_connections as conn
import test_workbench as wb

client = wb.client


@pytest.fixture
def slow_auth(monkeypatch, isolated_home):
    srv = FakeAuth(rotate_refresh_tokens=True, refresh_delay=5.5)
    monkeypatch.setenv("FREEHAND_AUTH_BASE", srv.url)
    signed_in_store(isolated_home, expires_in=10)       # inside REFRESH_MARGIN_S: the next use refreshes
    yield srv
    srv.close()


def assert_sign_in_survived(srv):
    try:
        assert auth.Store().access_token() == "access-1"     # the rotated token: the refresh completed
        signed_in = True
    except auth.NeedLogin:
        signed_in = False
    assert signed_in, "a discovery-shortened refresh retired the rotated refresh token: signed out"
    assert srv.issued == 1, f"the token endpoint refreshed {srv.issued} times"


def test_settings_check_does_not_sign_the_person_out_on_a_slow_token_endpoint(client, slow_auth, monkeypatch):
    monkeypatch.setattr(auth, "get_json", lambda url, token=None, timeout=60: {"models": []})
    cid = conn.add(client, config={"provider": "openai-responses", "auth": "chatgpt"})
    status, result = wb.post(client, "connection-models", id=cid)
    print("check:", status, result.get("code") or result.get("models"))
    assert_sign_in_survived(slow_auth)


def test_new_session_picker_does_not_sign_the_person_out_on_a_slow_token_endpoint(client, slow_auth, monkeypatch):
    monkeypatch.setattr(auth, "get_json", lambda url, token=None, timeout=60: {"models": []})
    conn.add(client, config={"provider": "openai-responses", "auth": "chatgpt"}, default=True)
    status, result = client.request("/api/models")
    print("picker:", status, result.get("code") or result.get("models"))
    assert_sign_in_survived(slow_auth)


def test_freehand_models_does_not_sign_the_person_out_on_a_slow_token_endpoint(slow_auth, monkeypatch):
    monkeypatch.setattr(auth, "get_json", lambda url, token=None, timeout=60: {"models": []})
    rc = cli.cmd_models(argparse.Namespace(provider=None, sync=False))
    print("freehand models exit:", rc, "refreshes the server issued:", slow_auth.issued)
    assert rc == 0
    assert_sign_in_survived(slow_auth)
