"""GET /api/models?connection= answers a saved connection's list and the scope a new session there would get."""
from __future__ import annotations

from freehand import session, ui
import test_connections as connections
import test_workbench as wb

client = wb.client
A_BASE = "https://a.example/v1"
B_BASE = "https://b.example/v1"


def two_connections(client):
    a = connections.add(client, "A", {"provider": "anthropic", "api_base": A_BASE, "model": "claude"},
                        default=True)
    b = connections.add(client, "B", {"provider": "openai-chat", "api_base": B_BASE, "model": "deepseek",
                                      "auth": "none"})
    return a, b


def test_models_for_a_saved_connection_equal_a_new_session_after_activation(client, monkeypatch):
    a, b = two_connections(client)
    seen = []
    monkeypatch.setattr(ui, "models_now", lambda cfg: seen.append(cfg.copy()) or
                        (["claude", "shared"] if cfg["api_base"] == A_BASE else ["deepseek", "shared"]))
    status, got = client.request(f"/api/models?connection={b}")
    assert status == 200, got
    assert got["models"] == ["deepseek", "shared"] and got["current"] == "deepseek"
    # the config answered with is exactly what a new session on that connection gets
    cfg = seen[-1]
    assert cfg["connection_id"] == b and cfg["gateway"] is None
    assert got["models_scope"] == ui.models_scope(cfg)
    assert connections.post(client, operation="activate", id=b)[0] == 200
    sid = wb.create(client)
    live = client.hub.controller(sid).agent.cfg
    assert live["connection_id"] == b and live["model"] == "deepseek"
    assert client.request(f"/api/sessions/{sid}")[1]["state"]["models_scope"] == got["models_scope"]
    # the active connection's own answer is unchanged by the parameter, and switching back is clean
    assert connections.post(client, operation="activate", id=a)[0] == 200
    status, got = client.request(f"/api/models?connection={a}")
    assert status == 200 and got["models"] == ["claude", "shared"] and got["current"] == "claude"


def test_unknown_connection_id_is_a_404(client):
    two_connections(client)
    status, got = client.request("/api/models?connection=no-such")
    assert status == 404
    assert got["error"] == "Connection not found."


def test_the_active_connections_gateway_and_defaults_do_not_leak(client, monkeypatch):
    # the active (legacy "current") connection carries a gateway and model overrides
    session.save_setting("gateway", {"api_base": "https://gateway.example/v1", "api_key_env": "GW_KEY"})
    session.save_setting("model_options", {"x": {"context_window": 999}})
    cid = connections.add(client, "Local", {"provider": "openai-chat", "api_base": "http://localhost:9000/v1",
                                            "auth": "none", "model": "local"})
    seen = []
    monkeypatch.setattr(ui, "models_now", lambda cfg: seen.append(cfg) or ["local", "other"])
    status, got = client.request(f"/api/models?connection={cid}")
    assert status == 200 and got["models"] == ["local", "other"]
    cfg = seen[-1]
    assert cfg["gateway"] is None and cfg["connection_id"] == cid
    assert cfg["api_base"] == "http://localhost:9000/v1" and cfg["auth"] == "none"
    assert "accounts" not in cfg and "model_defaults" not in cfg and "model_options" not in cfg
    assert cfg["api_key_env"] != "GW_KEY"


def test_without_connection_the_route_is_unchanged(client, monkeypatch):
    a, b = two_connections(client)
    monkeypatch.setattr(ui, "models_now", lambda cfg: ["claude", "shared"] if cfg["api_base"] == A_BASE else
                        ["deepseek", "shared"])
    cfg = session.new_config(client.hub.cwd, interactive=True)
    got = client.request("/api/models")[1]
    assert got["models"] == ["claude", "shared"] and got == ui.models_reply(cfg)
    # asking for the active connection by id answers exactly the same
    assert client.request(f"/api/models?connection={a}")[1] == client.request("/api/models")[1]


def test_activate_with_a_model_sets_only_the_model(client):
    # the picker's save-and-activate path for a connection without a default model: an edit made in another
    # window (name, address, processing tier) after the panel opened must survive the pick
    a, b = two_connections(client)
    cid = connections.add(client, "D", {"provider": "openai-chat", "api_base": "https://d.example/v1",
                                       "auth": "none"})
    assert connections.post(client, operation="activate", id=cid)[0] == 400      # no default model yet
    edited = {"provider": "openai-chat", "api_base": "https://d2.example/v1", "auth": "none",
              "service_tier": "flex"}
    assert connections.post(client, id=cid, name="D moved", config=edited)[0] == 200
    assert connections.post(client, operation="activate", id=cid, model="d-two")[0] == 200
    state = connections.state(client)
    row = next(i for i in state["items"] if i["id"] == cid)
    assert state["active"] == cid and row["name"] == "D moved"
    assert row["config"]["api_base"] == "https://d2.example/v1" and row["config"]["service_tier"] == "flex"
    assert row["config"]["model"] == "d-two"
    assert session.new_config(client.hub.cwd, interactive=True)["model"] == "d-two"
    # activation without a model still answers exactly as before
    assert connections.post(client, operation="activate", id=a)[0] == 200
    assert connections.post(client, operation="activate", id=cid, model="  ")[0] == 400
    assert connections.post(client, operation="activate", id="no-such", model="x")[0] == 404


def test_activating_the_active_connection_with_a_model_keeps_the_model(client):
    # another window can activate the same connection between the picker opening and the click; the model must
    # land in the stored profile AND in the flat settings, and nothing else may change
    a, b = two_connections(client)
    cid = connections.add(client, "D", {"provider": "openai-chat", "api_base": "https://d.example/v1",
                                       "auth": "none"})
    assert connections.post(client, operation="activate", id=cid, model="d-two")[0] == 200
    before = next(i for i in connections.state(client)["items"] if i["id"] == cid)["config"]
    assert connections.post(client, operation="activate", id=cid, model="d-three")[0] == 200
    row = next(i for i in connections.state(client)["items"] if i["id"] == cid)
    assert row["config"] == {**before, "model": "d-three"}
    assert session.new_config(client.hub.cwd, interactive=True)["model"] == "d-three"


def test_current_is_the_providers_default_model_when_the_profile_has_none(client, monkeypatch):
    # a session on such a connection uses the provider's default model; the route's current must say the same
    a, b = two_connections(client)
    monkeypatch.setattr(ui, "models_now", lambda cfg: [])
    for config in ({"provider": "copilot"},
                   {"provider": "openai-responses", "auth": "chatgpt"},
                   {"provider": "anthropic", "api_base": "https://api.anthropic.com"}):
        cid = connections.add(client, "P", config)
        status, got = client.request(f"/api/models?connection={cid}")
        assert status == 200, got
        assert connections.post(client, operation="activate", id=cid)[0] == 200
        live = client.hub.controller(wb.create(client)).agent.cfg["model"]
        assert got["current"] == live, config
        assert connections.post(client, operation="activate", id=a)[0] == 200


def test_a_keyless_openai_chat_connection_lists_but_is_not_ready(client, monkeypatch):
    # the "Custom compatible service" preset saves auth "api_key"; without a key the connection still lists and
    # runs (credentials_problem returns None for openai-chat), so the picker must not gate it as not set up —
    # while the overview keeps reporting it as not ready, exactly as Settings shows on main
    a, b = two_connections(client)
    cid = connections.add(client, "Local vLLM", {"provider": "openai-chat", "api_base": "http://localhost:8000/v1",
                                                  "auth": "api_key", "model": "qwen-local"})
    monkeypatch.setattr(ui, "models_now", lambda cfg: ["qwen-local", "qwen-big"]
                        if cfg["api_base"] == "http://localhost:8000/v1" else [])
    item = next(i for i in connections.state(client)["items"] if i["id"] == cid)
    assert item["credential"]["ready"] is False
    status, got = client.request(f"/api/models?connection={cid}")
    assert status == 200 and got["models"] == ["qwen-local", "qwen-big"] and got["current"] == "qwen-local"
