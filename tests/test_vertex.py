"""Google Vertex AI: no key, but an access token from the person's Google Cloud sign-in (Application Default
Credentials), read and refreshed by Google's own library (the optional freehand-ai[vertex]), which these tests stand
in for. Gemini is reached through Vertex's Chat Completions, Claude through the Anthropic SDK's Vertex client."""
from __future__ import annotations

import io
import json
import sys
import types

import pytest

from fake_providers import FakeAnthropic, FakeChat, text
from fakes import load_runtime, make_session, meta
from freehand import cli, connections, server, session, ui
from freehand.runtime import auth, providers
from freehand.workbench import WorkbenchError

ROOT = "/v1/projects/my-project/locations/global"


@pytest.fixture(autouse=True)
def google_home(tmp_path, monkeypatch):
    """No Google sign-in or project unless a test makes one; the library counts as installed."""
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path / "gcloud"))
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT", "GCLOUD_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(auth, "google_installed", lambda: True)
    monkeypatch.setattr(auth, "_google", {})
    return tmp_path / "gcloud"


def sign_in(google_home):
    google_home.mkdir(parents=True, exist_ok=True)
    (google_home / "application_default_credentials.json").write_text("{}")


class Creds:
    def __init__(self):
        self.token, self.valid, self.refreshed = None, False, 0

    def refresh(self, request):
        assert request == "a transport"
        self.refreshed += 1
        self.token, self.valid = f"token-{self.refreshed}", True


def fake_google(monkeypatch, default=None):
    """Google's library as far as Freehand uses it: google.auth.default, the credentials' refresh, its errors."""
    exceptions = types.SimpleNamespace(**{n: type(n, (Exception,), {}) for n in (
        "DefaultCredentialsError", "RefreshError", "TransportError")})
    creds, asked = Creds(), []

    def found(scopes):
        asked.append(scopes)
        if default:
            raise default(exceptions)
        return creds, "my-project"

    modules = {"google": types.ModuleType("google"), "google.auth": types.ModuleType("google.auth"),
               "google.auth.exceptions": exceptions, "google.auth.transport": types.ModuleType("google.auth.transport"),
               "google.auth.transport.requests": types.SimpleNamespace(Request=lambda: "a transport")}
    modules["google"].auth = modules["google.auth"]
    modules["google.auth"].default, modules["google.auth"].exceptions = found, exceptions
    modules["google.auth"].transport = modules["google.auth.transport"]
    modules["google.auth.transport"].requests = modules["google.auth.transport.requests"]
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return creds, exceptions, asked


def test_a_token_is_read_once_and_refreshed_when_it_has_expired_or_was_refused(monkeypatch):
    creds, _, asked = fake_google(monkeypatch)
    assert auth.google_token() == "token-1" and auth.google_token() == "token-1"
    assert asked == [["https://www.googleapis.com/auth/cloud-platform"]]
    creds.valid = False                                          # an hour later
    assert auth.google_token() == "token-2"
    assert auth.google_token(force_refresh=True) == "token-3" and len(asked) == 1


def test_no_sign_in_or_a_revoked_one_asks_for_gcloud_and_an_unreachable_google_is_worth_retrying(monkeypatch):
    fake_google(monkeypatch, default=lambda e: e.DefaultCredentialsError("none"))
    with pytest.raises(auth.NeedLogin, match="gcloud auth application-default login"):
        auth.google_token()
    creds, exceptions, _ = fake_google(monkeypatch)
    creds.refresh = lambda request: (_ for _ in ()).throw(exceptions.TransportError("offline"))
    with pytest.raises(auth.AuthError) as raised:
        auth.google_token()
    assert not isinstance(raised.value, auth.NeedLogin)
    creds.refresh = lambda request: (_ for _ in ()).throw(exceptions.RefreshError("revoked"))
    with pytest.raises(auth.NeedLogin, match="revoked"):
        auth.google_token()
    assert auth._google == {}                                    # read again once it is renewed
    monkeypatch.setitem(sys.modules, "google", None)
    with pytest.raises(auth.NeedLogin, match=r"freehand-ai\[vertex\]"):
        auth.google_token()


def test_the_sign_in_is_looked_for_where_gcloud_keeps_it(google_home, monkeypatch, tmp_path):
    assert auth.google_problem() == auth.GOOGLE_LOGIN
    sign_in(google_home)
    assert auth.google_problem() is None
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "missing.json"))
    assert "does not exist" in auth.google_problem()
    monkeypatch.setattr(auth, "google_installed", lambda: False)
    assert auth.google_problem() == auth.GOOGLE_INSTALL


def login(*args):
    return cli.main(["login", *args])


def new_config(tmp_path):
    return json.loads((session.create(tmp_path, interactive=True) / "config.json").read_text())


def test_login_vertex_names_the_project_and_saves_no_key(tmp_path, google_home, monkeypatch, capsys):
    sign_in(google_home)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert login("vertex", "--project", "my-project") == 0
    assert "New sessions use Google Vertex AI in the project my-project." in capsys.readouterr().out
    cfg = new_config(tmp_path)
    assert cfg["provider"] == providers.CHAT and cfg["auth"] == "google" and cfg["model"] == "google/gemini-4-neon"
    assert cfg["api_base"] == f"https://aiplatform.googleapis.com{ROOT}/endpoints/openapi"
    assert session.credentials_problem(cfg) is None and auth.Store().api_keys() == {}


def test_login_vertex_claude_takes_the_project_gcloud_is_set_to_and_says_when_the_sign_in_is_missing(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLOUDSDK_CORE_PROJECT", "my-project")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert login("vertex-claude") == 0
    assert auth.GOOGLE_LOGIN in capsys.readouterr().err
    cfg = new_config(tmp_path)
    assert cfg["provider"] == providers.ANTHROPIC and cfg["auth"] == "google" and cfg["model"] == "claude-opus-5-5"
    assert cfg["api_base"] == f"https://aiplatform.googleapis.com{ROOT}"
    assert session.credentials_problem(cfg) == auth.GOOGLE_LOGIN


def test_without_the_library_or_with_a_project_that_cannot_be_nothing_changes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(auth, "google_installed", lambda: False)
    assert login("vertex", "--project", "my-project") == 1
    assert "pip install 'freehand-ai[vertex]'" in capsys.readouterr().err
    monkeypatch.setattr(auth, "google_installed", lambda: True)
    for project in ("", "evil.com/x", "My_Project", "1project"):
        assert login("vertex", *([f"--project={project}"] if project else [])) == 1
        assert "Google Cloud project ID" in capsys.readouterr().err
    assert "api_base" not in session.load_settings()


def run_with_tokens(rt, monkeypatch, tokens):
    given = iter(tokens)
    asked = []

    def token(force_refresh=False):
        asked.append(force_refresh)
        return next(given)
    monkeypatch.setattr(rt._auth, "google_token", token)
    return asked


def test_gemini_on_vertex_gets_the_google_token_as_a_bearer_and_a_new_one_when_it_is_refused(tmp_path, monkeypatch):
    srv = FakeChat([("error", 401, {"error": {"message": "token expired"}}), {"content": "vertex ok"}])
    try:
        h = make_session(tmp_path, srv.url + ROOT + "/endpoints/openapi", provider=providers.CHAT, auth="google",
                         model="google/gemini-4-neon", pricing_per_token=None)
        rt = load_runtime(h)
        asked = run_with_tokens(rt, monkeypatch, ["stale-token", "fresh-token"])
        assert rt.Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "vertex ok" and asked == [False, True]
    assert srv.paths == [ROOT + "/endpoints/openapi/chat/completions"] * 2
    assert [h["authorization"] for h in srv.headers] == ["Bearer stale-token", "Bearer fresh-token"]
    assert srv.requests[1]["model"] == "google/gemini-4-neon"


def test_claude_on_vertex_goes_through_the_sdks_vertex_client_with_the_model_in_the_path(tmp_path, monkeypatch):
    srv = FakeAnthropic([[text("claude on vertex ok")]])
    try:
        h = make_session(tmp_path, srv.url + ROOT, provider=providers.ANTHROPIC, auth="google",
                         model="claude-opus-5-5", pricing_per_token=None)
        rt = load_runtime(h)
        run_with_tokens(rt, monkeypatch, ["google-token"])
        assert rt.Agent(h).run() == 0
    finally:
        srv.close()
    assert meta(h)["finish_summary"] == "claude on vertex ok"
    assert srv.paths[0].startswith(ROOT + "/publishers/anthropic/models/claude-opus-5-5:")
    assert srv.headers[0]["authorization"] == "Bearer google-token" and "x-api-key" not in srv.headers[0]
    assert srv.requests[0]["anthropic_version"] == "vertex-2023-10-16" and "model" not in srv.requests[0]


def test_the_page_offers_vertex_without_a_key_and_its_connections_are_named_for_it(google_home):
    presets = {p["id"]: p for p in connections.overview()["presets"]}
    vertex = presets["vertex"]
    assert vertex["config"]["auth"] == "google" and "api_key_env" not in vertex["config"]
    assert vertex["places"]["project"]["value"] == "" and vertex["signin"] == auth.GOOGLE_LOGIN
    with pytest.raises(WorkbenchError, match="project"):
        connections.validate(vertex["config"])
    sign_in(google_home)
    saved = connections.mutate({"name": "Google Vertex AI", "default": True, "config": {
        **vertex["config"], "api_base": vertex["address"].replace("{project}", "my-project")}})
    assert saved["ok"] and auth.Store().api_keys() == {}
    settings = session.load_settings()
    assert settings["auth"] == "google" and server.Hub.current_service(settings) == "vertex"
    assert connections.label(settings) == "Google Vertex AI" and connections.credential(settings)["ready"]
    rows = {r["id"]: r for r in server.Hub.credentials(server.Hub.__new__(server.Hub))}
    assert rows["vertex"]["present"] and rows["vertex"]["source"] == "sign-in" and "vertex" not in server.KEYS
    with pytest.raises(WorkbenchError, match="Vertex AI"):
        connections.validate({"provider": providers.ANTHROPIC, "auth": "google",
                              "api_base": "https://api.anthropic.com"})


def test_the_models_of_a_vertex_connection_are_typed_in_and_a_missing_sign_in_is_named(google_home):
    cfg = {"provider": providers.ANTHROPIC, "auth": "google", "api_base": "https://aiplatform.googleapis.com" + ROOT}
    with pytest.raises(connections.DiscoveryGuidance, match="gcloud auth application-default login"):
        ui._fetch_models(cfg)
    sign_in(google_home)
    with pytest.raises(connections.DiscoveryGuidance, match="enter a model ID"):
        ui._fetch_models({**cfg, "provider": providers.CHAT})
