"""Azure: a resource the person names, models called by the names of their deployments, in two APIs (Responses for
Azure OpenAI, Anthropic Messages for Claude in Microsoft Foundry)."""
from __future__ import annotations

import io
import json
import sys

import pytest

from fake_providers import FakeAnthropic, text
from fakes import FakeResponses, load_runtime, make_session, meta, say
from freehand import cli, connections, server, session
from freehand.runtime import auth, providers
from freehand.workbench import WorkbenchError

KEY = "azure-key-never-shown"


@pytest.fixture(autouse=True)
def no_azure_keys(monkeypatch):
    for name in ("AZURE_OPENAI_API_KEY", "ANTHROPIC_FOUNDRY_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def login(monkeypatch, *args):
    monkeypatch.setattr(sys, "stdin", io.StringIO(KEY + "\n"))
    return cli.main(["login", *args])


def new_config(tmp_path):
    return json.loads((session.create(tmp_path, interactive=True) / "config.json").read_text())


def test_login_azure_names_the_resource_and_the_deployment_the_model_is_called_by(tmp_path, monkeypatch, capsys):
    assert login(monkeypatch, "azure", "--resource", "contoso-ai", "--deployment", "prod-gpt") == 0
    out = capsys.readouterr().out
    assert "New sessions use Azure OpenAI" in out and KEY not in out
    assert auth.Store().api_keys()["AZURE_OPENAI_API_KEY"] == KEY
    cfg = new_config(tmp_path)
    assert cfg["provider"] == providers.RESPONSES and cfg["api_key_env"] == "AZURE_OPENAI_API_KEY"
    assert cfg["api_base"] == "https://contoso-ai.openai.azure.com/openai/v1" and cfg["model"] == "prod-gpt"
    assert session.credentials_problem(cfg) is None


def test_claude_in_foundry_offers_a_deployment_named_for_the_model(tmp_path, monkeypatch):
    assert login(monkeypatch, "azure-claude", "--resource", "contoso-ai") == 0
    cfg = new_config(tmp_path)
    assert cfg["provider"] == providers.ANTHROPIC and cfg["api_key_env"] == "ANTHROPIC_FOUNDRY_API_KEY"
    assert cfg["api_base"] == "https://contoso-ai.services.ai.azure.com/anthropic"
    assert cfg["model"] == "claude-opus-5-5" and cfg["context_window"] == 1000000


@pytest.mark.parametrize("resource", ["", "evil.com/x", "contoso.evil", "-dash", "Contoso_AI"])
def test_no_key_is_saved_without_a_resource_name_that_stays_on_azures_host(monkeypatch, capsys, resource):
    assert login(monkeypatch, "azure", *([f"--resource={resource}"] if resource else [])) == 1
    err = capsys.readouterr().err
    assert "resource name like my-resource" in err and ("--resource" in err) == (not resource)
    assert "AZURE_OPENAI_API_KEY" not in auth.Store().api_keys()


def test_an_azure_connection_is_named_for_its_service_and_openais_own_address_is_still_openai():
    azure = {"provider": providers.RESPONSES, "api_key_env": "AZURE_OPENAI_API_KEY",
             "api_base": "https://contoso-ai.openai.azure.com/openai/v1", "model": "prod-gpt"}
    assert connections.label(azure) == "Azure OpenAI" and server.Hub.current_service(azure) == "azure"
    claude = {"provider": providers.ANTHROPIC, "api_key_env": "ANTHROPIC_FOUNDRY_API_KEY",
              "api_base": "https://contoso-ai.services.ai.azure.com/anthropic"}
    assert connections.label(claude) == "Azure Foundry Claude" and server.Hub.current_service(claude) == "azure-claude"
    assert server.Hub.current_service({"provider": providers.RESPONSES, "auth": "api_key"}) == "openai"
    assert session.service_of(providers.RESPONSES, "https://contoso-ai.openai.azure.com.evil.com/openai/v1") is None
    assert server.Hub.current_service({**azure, "api_base": "https://gateway.example/v1"}) is None


def test_the_page_asks_for_the_resource_and_the_deployment_and_refuses_an_address_left_open():
    presets = {p["id"]: p for p in connections.overview()["presets"]}
    azure = presets["azure"]
    assert azure["places"]["resource"]["value"] == "" and azure["deployment"] is True
    assert azure["config"]["api_base"] == azure["address"] == "https://{resource}.openai.azure.com/openai/v1"
    assert "deployment" not in azure["config"] and azure["config"]["model"] == session.DEFAULT_MODEL
    with pytest.raises(WorkbenchError, match="resource"):
        connections.validate(azure["config"])
    saved = connections.mutate({"name": "Azure OpenAI", "key": KEY, "default": True, "config": {
        **azure["config"], "api_base": azure["address"].replace("{resource}", "contoso-ai"), "model": "prod-gpt"}})
    assert saved["ok"] and auth.Store().api_keys()["AZURE_OPENAI_API_KEY"] == KEY
    settings = session.load_settings()
    assert settings["api_base"] == "https://contoso-ai.openai.azure.com/openai/v1" and settings["model"] == "prod-gpt"


def test_a_key_saved_for_azure_without_its_resource_is_refused_before_anything_is_written():
    with pytest.raises(server.ApiError, match="resource name"):
        server.Hub.preset("azure")


def test_azure_openai_gets_the_key_as_a_bearer_token_over_http_and_the_deployment_name(tmp_path, monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", KEY)
    srv = FakeResponses([[say("azure ok")]])
    try:
        h = make_session(tmp_path, srv.url + "/openai/v1", provider=providers.RESPONSES, auth="auto",
                         api_key_env="AZURE_OPENAI_API_KEY", model="prod-gpt", pricing_per_token=None)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "azure ok"
    assert srv.paths[0] == "/openai/v1/responses" and srv.headers[0]["Authorization"] == f"Bearer {KEY}"
    assert srv.requests[0]["model"] == "prod-gpt" and srv.requests[0]["store"] is False


def test_claude_in_foundry_gets_the_key_as_x_api_key_at_the_anthropic_path(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_API_KEY", KEY)
    srv = FakeAnthropic([[text("foundry ok")]])
    try:
        h = make_session(tmp_path, srv.url + "/anthropic", provider=providers.ANTHROPIC,
                         api_key_env="ANTHROPIC_FOUNDRY_API_KEY", model="claude-opus-5-5", pricing_per_token=None)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "foundry ok"
    assert srv.paths[0].startswith("/anthropic/v1/messages") and srv.headers[0]["x-api-key"] == KEY
