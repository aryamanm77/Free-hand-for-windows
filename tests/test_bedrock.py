"""Amazon Bedrock: a regional service reached with one API key in two APIs (Anthropic Messages, Chat Completions)."""
from __future__ import annotations

import io
import json
import sys

import pytest

from fake_providers import FakeAnthropic, FakeChat, text
from fakes import load_runtime, make_session, meta
from freehand import cli, connections, server, session
from freehand.runtime import auth, providers
from freehand.workbench import WorkbenchError

KEY = "bedrock-key-never-shown"


@pytest.fixture(autouse=True)
def no_aws_region(monkeypatch):
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.delenv(name, raising=False)


def login(monkeypatch, *args):
    monkeypatch.setattr(sys, "stdin", io.StringIO(KEY + "\n"))
    return cli.main(["login", *args])


def new_config(tmp_path):
    return json.loads((session.create(tmp_path, interactive=True) / "config.json").read_text())


def test_login_bedrock_saves_the_key_and_reaches_claude_in_the_region_named(tmp_path, monkeypatch, capsys):
    assert login(monkeypatch, "bedrock", "--region", "eu-west-1") == 0
    out = capsys.readouterr().out
    assert "New sessions use Amazon Bedrock" in out and KEY not in out
    assert auth.Store().api_keys()["AWS_BEARER_TOKEN_BEDROCK"] == KEY
    cfg = new_config(tmp_path)
    assert cfg["provider"] == "anthropic" and cfg["api_key_env"] == "AWS_BEARER_TOKEN_BEDROCK"
    assert cfg["api_base"] == "https://bedrock-runtime.eu-west-1.amazonaws.com/anthropic"
    assert cfg["model"] == "global.anthropic.claude-opus-5-5" and cfg["context_window"] == 1000000


def test_the_region_comes_from_the_aws_tools_setting_and_a_wrong_one_saves_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AWS_REGION", "ap-southeast-2")
    assert login(monkeypatch, "bedrock-openai") == 0
    cfg = new_config(tmp_path)
    assert cfg["provider"] == "openai-chat" and cfg["model"] == "openai.gpt-oss-120b-1:0"
    assert cfg["api_base"] == "https://bedrock-runtime.ap-southeast-2.amazonaws.com/openai/v1"
    monkeypatch.setenv("AWS_REGION", "not a region")           # ignored: the preset's own region is used
    assert session.service_settings("bedrock")["api_base"] == "https://bedrock-runtime.us-east-1.amazonaws.com/anthropic"

    auth.Store().set_api_key("AWS_BEARER_TOKEN_BEDROCK", None)
    assert login(monkeypatch, "bedrock", "--region", "evil.com/x") == 1
    assert "not a region name" in capsys.readouterr().err
    assert "AWS_BEARER_TOKEN_BEDROCK" not in auth.Store().api_keys()
    with pytest.raises(ValueError):
        session.service_settings("bedrock", {"region": "us-east-1.evil.com"})


def test_a_bedrock_connection_is_named_for_its_service_in_any_region_and_only_on_amazons_host():
    bedrock = {"provider": "anthropic", "api_key_env": "AWS_BEARER_TOKEN_BEDROCK",
               "api_base": "https://bedrock-runtime.eu-central-1.amazonaws.com/anthropic"}
    assert connections.label(bedrock) == "Amazon Bedrock"
    assert server.Hub.current_service(bedrock) == "bedrock"
    chat = {**bedrock, "provider": "openai-chat", "api_base": "https://bedrock-runtime.us-west-2.amazonaws.com/openai/v1"}
    assert server.Hub.current_service(chat) == "bedrock-openai"
    for base in ("https://bedrock-runtime.eu-central-1.amazonaws.com.evil.com/anthropic",
                 "https://evil.com/bedrock-runtime.us-east-1.amazonaws.com/anthropic"):
        assert session.service_of("anthropic", base) is None and connections.label({**bedrock, "api_base": base}) \
            == "Current connection"
    assert session.service_of("anthropic", "https://api.anthropic.com") == "anthropic"
    assert session.service_of("openai-chat", "https://api.deepseek.com/v1") == "deepseek"


def test_the_page_offers_bedrock_with_a_region_and_refuses_an_address_left_unfilled():
    presets = {p["id"]: p for p in connections.overview()["presets"]}
    bedrock = presets["bedrock"]
    assert bedrock["places"]["region"]["value"] == "us-east-1" and bedrock["address"].count("{region}") == 1
    assert bedrock["config"]["api_base"] == "https://bedrock-runtime.us-east-1.amazonaws.com/anthropic"
    assert "region" not in bedrock["config"] and connections.validate(bedrock["config"])
    assert "places" not in presets["deepseek"] and "deployment" not in bedrock
    with pytest.raises(WorkbenchError, match="region"):
        connections.validate({**bedrock["config"], "api_base": bedrock["address"]})
    saved = connections.mutate({"name": "Amazon Bedrock", "key": KEY, "default": True, "config": {
        **bedrock["config"], "api_base": bedrock["address"].replace("{region}", "eu-north-1")}})
    assert saved["ok"] and auth.Store().api_keys()["AWS_BEARER_TOKEN_BEDROCK"] == KEY
    assert session.load_settings()["api_base"] == "https://bedrock-runtime.eu-north-1.amazonaws.com/anthropic"


def test_claude_on_bedrock_gets_the_key_as_the_anthropic_sdk_sends_it_and_the_model_id_verbatim(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", KEY)
    srv = FakeAnthropic([[text("bedrock ok")]])
    try:
        h = make_session(tmp_path, srv.url + "/anthropic", provider="anthropic", api_key_env="AWS_BEARER_TOKEN_BEDROCK",
                         model="global.anthropic.claude-opus-5-5", pricing_per_token=None)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "bedrock ok"
    assert srv.paths[0].startswith("/anthropic/v1/messages") and srv.headers[0]["x-api-key"] == KEY
    assert srv.requests[0]["model"] == "global.anthropic.claude-opus-5-5"


def test_gpt_oss_on_bedrock_gets_the_key_as_a_bearer_token_and_the_model_id_with_its_colon(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", KEY)
    srv = FakeChat([{"content": "chat ok"}])
    try:
        h = make_session(tmp_path, srv.url + "/openai/v1", provider=providers.CHAT,
                         api_key_env="AWS_BEARER_TOKEN_BEDROCK", model="openai.gpt-oss-120b-1:0",
                         pricing_per_token=None)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "chat ok"
    assert srv.paths[0] == "/openai/v1/chat/completions" and srv.headers[0]["authorization"] == f"Bearer {KEY}"
    assert srv.requests[0]["model"] == "openai.gpt-oss-120b-1:0"
