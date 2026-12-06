"""A saved model list per connection: stored beside the profile, served to the pickers without discovery,
kept by every save path, and never mirrored into top-level settings or session configs."""
from __future__ import annotations

import json

import pytest

from freehand import connections, session, ui
import test_connections as conn
import test_workbench as wb

client = wb.client


def models(client, cid, names):
    status, data = wb.post(client, "connection", operation="models", id=cid, models=names)
    assert status == 200, data
    return data


def saved(client, cid):
    return session.read_settings()["connections"][cid].get("models")


def test_models_operation_rejects_bad_lists_and_names_limit_and_count(client):
    cid = conn.add(client)
    for bad, message in [("not-a-list", "list of model IDs"), (["ok", 42], "list of model IDs")]:
        status, data = wb.post(client, "connection", operation="models", id=cid, models=bad)
        assert status == 400 and message in data["error"], data
    status, data = wb.post(client, "connection", operation="models", id=cid, models=["m" * 1001])
    assert status == 400 and data["error"] == "Each model ID is 1-1000 characters (got 1001).", data
    status, data = wb.post(client, "connection", operation="models", id=cid, models=["a\nb"])
    assert status == 400 and data["error"] == "Each model ID must be a single line without control characters.", data
    too_many = [f"m{i:04d}" for i in range(1001)]
    status, data = wb.post(client, "connection", operation="models", id=cid, models=too_many)
    assert status == 400 and "1000" in data["error"] and "1001" in data["error"], data
    huge = [f"m{i:03d}." + "x" * 96 for i in range(1000)]
    status, data = wb.post(client, "connection", operation="models", id=cid, models=huge)
    assert status == 400 and "100000" in data["error"] and str(len(json.dumps(huge))) in data["error"], data
    assert "models" not in session.read_settings()["connections"][cid]


def test_models_operation_unknown_id_is_404_and_current_works_after_materializing(client):
    status, _ = wb.post(client, "connection", operation="models", id="missing", models=["x"])
    assert status == 404
    session.write_settings({"provider": "openai-chat", "auth": "none", "api_base": "http://localhost:9000/v1",
                            "model": "local"})
    status, data = wb.post(client, "connection", operation="models", id="current",
                           models=[" local ", "local", "", " local "])
    assert status == 200 and data == {"id": "current", "ok": True, "check_required": False}
    assert saved(client, "current") == ["local"]


def test_models_operation_cleans_dedups_removes_and_never_reaches_the_top_level(client):
    cid = conn.add(client, default=True)
    assert models(client, cid, [" a ", "b", "a", "", "c"])["check_required"] is False
    assert saved(client, cid) == ["a", "b", "c"]
    item = next(p for p in conn.state(client)["items"] if p["id"] == cid)
    assert item["models"] == ["a", "b", "c"]
    assert "models" not in session.read_settings()
    assert models(client, cid, [])["check_required"] is False
    assert "models" not in session.read_settings()["connections"][cid]
    item = next(p for p in conn.state(client)["items"] if p["id"] == cid)
    assert item["models"] is None


def test_the_list_survives_every_save_path_and_never_leaks_into_sessions(client):
    cid = conn.add(client, "Work", {"provider": "openai-chat", "api_base": "https://work.example/v1",
                                    "model": "m1"}, default=True)
    models(client, cid, ["m1", "m2"])
    # the simple card's save (rename, model change), and an effort-only save
    for config in [{"provider": "openai-chat", "api_base": "https://work.example/v1", "model": "m2"},
                   {"provider": "openai-chat", "api_base": "https://work.example/v1", "model": "m2",
                    "reasoning_effort": "low"}]:
        assert conn.post(client, id=cid, name="Work 2", config=config)[0] == 200
        assert saved(client, cid) == ["m1", "m2"]
    # the Advanced editor rebuilds config from its fields only
    assert wb.post(client, "advanced", values={"reasoning_effort": "high"})[0] == 200
    assert saved(client, cid) == ["m1", "m2"]
    # activate another connection and back, then a plain setting write
    other = conn.add(client, "Other", {"provider": "openai-chat", "auth": "none", "model": "o"})
    assert conn.post(client, operation="activate", id=other)[0] == 200
    assert conn.post(client, operation="activate", id=cid)[0] == 200
    assert saved(client, cid) == ["m1", "m2"]
    assert "models" not in session.read_settings()
    session.save_setting("web_theme", "dark")
    assert saved(client, cid) == ["m1", "m2"]
    sid = wb.create(client)
    session.save_session_setting(client.hub.controller(sid).agent.cfg, "model", "m2")
    assert saved(client, cid) == ["m1", "m2"]
    # sessions never carry the list; new configs never carry it either
    stored = json.loads((session.sessions_dir() / sid / "config.json").read_text())
    assert "models" not in stored and stored["connection_id"] == cid
    assert "models" not in session.new_config(client.hub.cwd, interactive=True)


def test_delete_removes_the_list_with_the_profile(client):
    cid = conn.add(client, "Gone", {"provider": "openai-chat", "auth": "none", "model": "g"})
    models(client, cid, ["g", "gone-2"])
    assert conn.post(client, operation="delete", id=cid, confirm=True)[0] == 200
    assert cid not in session.read_settings()["connections"]


def test_picker_routes_serve_the_saved_list_without_touching_discovery(client, monkeypatch):
    def fail(cfg):
        raise AssertionError("discovery must not run with a saved list")
    monkeypatch.setattr(ui, "list_models", fail)
    monkeypatch.setattr(ui, "_fetch_models", fail)
    monkeypatch.setattr(ui, "models_now", fail)
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "one",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    models(client, cid, ["one", "two"])
    status, data = client.request("/api/models")
    assert status == 200 and data["models"] == ["one", "two"] and data["current"] == "one"
    sid = wb.create(client)
    status, data = client.request(f"/api/sessions/{sid}/models")
    assert status == 200 and data["models"] == ["one", "two"]


def test_picker_routes_discover_as_before_without_a_saved_list(client, monkeypatch):
    calls = []
    monkeypatch.setattr(ui, "models_now", lambda cfg: calls.append(cfg.get("connection_id")) or ["live-a"])
    monkeypatch.setattr(ui, "list_models", ui.models_now)
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "live-a",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    status, data = client.request("/api/models")
    assert status == 200 and data["models"] == ["live-a"] and calls == [cid]
    sid = wb.create(client)
    status, data = client.request(f"/api/sessions/{sid}/models")
    assert status == 200 and data["models"] == ["live-a"] and calls == [cid, cid]


def test_an_old_session_after_an_endpoint_edit_keeps_discovering(client, monkeypatch):
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "old",
                                   "api_base": "http://localhost:9001/v1"}, default=True)
    models(client, cid, ["old", "kept"])
    sid = wb.create(client)
    # the profile's endpoint is edited: the list stays with the profile, the old session must not use it
    assert conn.post(client, id=cid, name="Work", config={"provider": "openai-chat", "auth": "none",
                                                          "api_base": "http://localhost:9002/v1",
                                                          "model": "old"})[0] == 200
    assert saved(client, cid) == ["old", "kept"]
    calls = []
    monkeypatch.setattr(ui, "models_now", lambda cfg: calls.append(cfg.get("connection_id")) or ["live-b"])
    monkeypatch.setattr(ui, "list_models", ui.models_now)
    status, data = client.request(f"/api/sessions/{sid}/models")
    assert status == 200 and data["models"] == ["live-b"] and calls == [cid]
    # a new conversation gets the profile's saved list, still without discovery
    monkeypatch.setattr(ui, "models_now", lambda cfg: pytest.fail("new conversations use the saved list"))
    assert client.request("/api/models")[1]["models"] == ["old", "kept"]


def test_a_gateway_session_gets_the_gateway_profiles_list(client, monkeypatch):
    def fail(cfg):
        raise AssertionError("discovery must not run with a saved list")
    monkeypatch.setattr(ui, "list_models", fail)
    monkeypatch.setattr(ui, "_fetch_models", fail)
    monkeypatch.setattr(ui, "models_now", fail)
    cid = conn.add(client, config={"provider": "openai-responses", "model": "claude-opus-5-5",
                                   "gateway": {"api_base": "https://gw.example/v1", "api_key_env": "GW_KEY"}},
                   default=True)
    models(client, cid, ["claude-opus-5-5", "gpt-gw"])
    sid = wb.create(client)
    status, data = client.request(f"/api/sessions/{sid}/models")
    assert status == 200 and data["models"] == ["claude-opus-5-5", "gpt-gw"]


def test_connection_models_stays_live_with_a_saved_list(client, monkeypatch):
    cid = conn.add(client)
    models(client, cid, ["saved-only"])
    calls = []
    monkeypatch.setattr(ui, "list_models", lambda cfg: calls.append(cfg.copy()) or ["live-one"])
    status, data = wb.post(client, "connection-models", id=cid)
    assert status == 200 and data["models"] == ["live-one"] and len(calls) == 1


def test_models_scope_is_the_connection_identity_not_the_list(client, monkeypatch):
    monkeypatch.setattr(ui, "models_now", lambda cfg: ["m"])
    monkeypatch.setattr(ui, "list_models", ui.models_now)
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "m",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    before = client.request("/api/models")[1]["models_scope"]
    models(client, cid, ["m", "extra"])
    assert client.request("/api/models")[1]["models_scope"] == before
    models(client, cid, ["m", "extra", "more"])
    assert client.request("/api/models")[1]["models_scope"] == before


def test_a_malformed_saved_list_falls_back_to_discovery(client, monkeypatch):
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "live",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    data = session.read_settings()
    data["connections"][cid]["models"] = "not-a-list"
    session.write_settings(data)
    monkeypatch.setattr(ui, "models_now", lambda cfg: ["live"])
    monkeypatch.setattr(ui, "list_models", ui.models_now)
    assert client.request("/api/models")[1]["models"] == ["live"]


def test_a_malformed_saved_list_is_not_reported_by_the_overview(client):
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "live",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    data = session.read_settings()
    data["connections"][cid]["models"] = "abc"
    session.write_settings(data)
    item = next(p for p in connections.overview()["items"] if p["id"] == cid)
    assert item["models"] is None
    assert item["name"] == "Work"
    assert item["config"]["provider"] == "openai-chat" and item["config"]["auth"] == "none"
    assert item["config"]["model"] == "live" and item["config"]["api_base"] == "http://localhost:9000/v1"
    assert item["credential"]["variable"] == item["config"]["api_key_env"] and item["default_model"] is None


def test_a_rename_drops_a_hand_edited_string_instead_of_splitting_it(client):
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "live",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    data = session.read_settings()
    data["connections"][cid]["models"] = "abc"
    session.write_settings(data)
    status, body = conn.post(client, id=cid, name="Renamed", config={"provider": "openai-chat", "auth": "none",
                                                                     "model": "live",
                                                                     "api_base": "http://localhost:9000/v1"})
    assert status == 200, body
    profile = session.read_settings()["connections"][cid]
    assert profile["name"] == "Renamed" and "models" not in profile      # not split into ["a", "b", "c"]
    item = next(p for p in connections.overview()["items"] if p["id"] == cid)
    assert item["models"] is None


def test_a_model_save_drops_a_hand_edited_number_instead_of_failing(client):
    cid = conn.add(client, config={"provider": "openai-chat", "auth": "none", "model": "live",
                                   "api_base": "http://localhost:9000/v1"}, default=True)
    data = session.read_settings()
    data["connections"][cid]["models"] = 5
    session.write_settings(data)
    status, body = conn.post(client, id=cid, name="Work", config={"provider": "openai-chat", "auth": "none",
                                                                  "model": "other",
                                                                  "api_base": "http://localhost:9000/v1"})
    assert status == 200, body
    profile = session.read_settings()["connections"][cid]
    assert profile["config"]["model"] == "other" and "models" not in profile


def test_the_terminal_model_command_uses_the_saved_list_without_fetching(tmp_path, monkeypatch):
    from repl_driver import Driver
    calls = []

    def boom(cfg):
        calls.append(cfg)
        raise AssertionError("must not discover with a saved list")
    monkeypatch.setattr(ui, "_fetch_models", boom)
    session.write_settings({"provider": "openai-chat", "auth": "none", "api_base": "http://localhost:9000/v1",
                            "model": "local",
                            "connections": {"current": {"name": "Current", "models": ["local", "other"],
                                                        "config": {"provider": "openai-chat", "auth": "none",
                                                                   "api_base": "http://localhost:9000/v1",
                                                                   "model": "local"}}}})
    drv = Driver(session.create(tmp_path, interactive=True), tmp_path)
    try:
        assert drv.app.models() == ["local", "other"]
        assert "Listing the models" not in drv.out
        assert calls == []
        # a Settings edit shows in the running terminal: the list is read fresh, not from the per-process cache
        connections.mutate({"operation": "models", "id": "current", "models": ["local", "third"]})
        assert drv.app.models() == ["local", "third"]
        assert calls == []
    finally:
        drv.quit()
