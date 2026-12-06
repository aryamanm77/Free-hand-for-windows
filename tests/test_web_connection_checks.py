"""Connection checks do not lock editors, overwrite drafts or carry results across connections."""
from __future__ import annotations

import pytest

from freehand import session, ui
import test_connections as conn
import test_web_model_settings as settings
import test_workbench as wb

client = wb.client
chrome_page = settings.chrome_page
STATUS = "document.querySelector('.connection-check-status')?.textContent"


@pytest.fixture
def editor(client, chrome_page, monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: [])
    sid = wb.create(client)
    settings.start(chrome_page, client, sid)
    chrome_page.wait_for("!view.modelsLoading")
    settings.open_models(chrome_page)
    chrome_page.eval("window.checks = []; window.originalApi = api; api = (path, body) => "
                     "path === '/api/workbench/connection-models' ? new Promise((resolve, reject) => "
                     "checks.push({body, resolve, reject})) : originalApi(path, body)")
    yield chrome_page
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0
    assert not chrome_page.exceptions


def save_address(page, address="http://localhost:9001/v1"):
    settings.edit(page, "Endpoint", address)
    settings.save(page)
    settings.loaded(page)


def test_check_runs_once_after_save_without_locking_and_can_be_retried(client, editor):
    save_address(editor)
    editor.wait_for("checks.length === 1")
    editor.wait_for(STATUS + ".includes('Checking connection')")
    assert session.read_settings()["api_base"] == "http://localhost:9001/v1"
    assert not editor.eval("document.querySelector('[aria-label=Endpoint]').disabled")
    assert not editor.eval("document.querySelector('[aria-label=\"Default model\"]').disabled")
    editor.eval("checks[0].resolve({models:['fixture-one', 'fixture-two']})")
    editor.wait_for(STATUS + ".includes('2 models found')")
    settings.click(editor, "Load models")
    editor.wait_for("document.querySelector('[aria-label=\"Available models\"]')?.options.length === 3")
    assert editor.eval("checks.length") == 1
    for label, value in [("Connection name", "Renamed"), ("Default model", "custom-model"),
                         ("Reasoning effort", "low")]:
        settings.edit(editor, label, value)
    settings.save(editor)
    settings.loaded(editor)
    assert editor.eval("checks.length") == 1
    editor.wait_for(STATUS + ".includes('2 models found')")
    settings.click(editor, "Check again")
    editor.wait_for("checks.length === 2")
    editor.eval("checks[1].resolve({models:[]})")
    editor.wait_for(STATUS + ".includes('No models listed')")
    assert session.read_settings()["model"] == "custom-model"


def test_late_check_cannot_replace_new_check_or_unsaved_draft(editor):
    save_address(editor)
    editor.wait_for("checks.length === 1")
    settings.edit(editor, "Endpoint", "http://localhost:9002/v1")
    assert editor.eval("document.querySelector('.connection-check').hidden")
    settings.save(editor)
    settings.loaded(editor)
    editor.wait_for("checks.length === 2")
    editor.eval("checks[1].resolve({models:['new-model']})")
    editor.wait_for(STATUS + ".includes('1 models found')")
    editor.eval("checks[0].resolve({models:['old-one','old-two']})")
    settings.click(editor, "Load models")
    editor.wait_for("document.querySelector('[aria-label=\"Available models\"]')?.options.length === 2")
    assert editor.eval("[...document.querySelector('[aria-label=\"Available models\"]').options].map(o=>o.value)") \
        == ["", "new-model"]
    settings.click(editor, "Check again")
    editor.wait_for("checks.length === 3")
    settings.edit(editor, "Endpoint", "http://localhost:9003/v1")
    settings.edit(editor, "Default model", "unsaved-model")
    editor.eval("checks[2].resolve({models:['must-not-fill']})")
    assert editor.eval("document.querySelector('.connection-check').hidden")
    assert editor.eval("document.querySelector('[aria-label=\"Default model\"]').value") == "unsaved-model"
    assert not editor.eval("Boolean(document.querySelector('[aria-label=\"Available models\"]'))")


def test_result_is_scoped_to_its_connection_and_survives_reopening(client, editor):
    other = conn.add(client, name="Other")
    save_address(editor)
    editor.wait_for("checks.length === 1")
    settings.pick(editor, other)
    settings.wait_editor(editor, "Other")
    editor.eval("checks[0].resolve({models:['one','two']})")
    assert "models found" not in editor.eval(STATUS)
    settings.pick(editor, "current")
    editor.wait_for(STATUS + ".includes('2 models found')")
    assert editor.eval("checks.length") == 1


def test_timeout_is_nonblocking_and_late_success_does_not_clear_it(client, editor):
    save_address(editor)
    editor.wait_for("checks.length === 1")
    editor.wait_for(STATUS + ".includes('timed out')", timeout=8)
    assert session.read_settings()["api_base"] == "http://localhost:9001/v1"
    assert not editor.eval("document.querySelector('[aria-label=Endpoint]').disabled")
    editor.eval("checks[0].resolve({models:['late']})")
    editor.eval("new Promise(resolve => setTimeout(resolve, 50))")
    assert "timed out" in editor.eval(STATUS)
    settings.click(editor, "Check again")
    editor.wait_for("checks.length === 2")
    editor.eval("checks[1].resolve({models:['recovered']})")
    editor.wait_for(STATUS + ".includes('1 models found')")


def test_failed_check_is_inline_translated_and_does_not_undo_save(client, editor):
    editor.eval("document.documentElement.lang = 'zh-CN'")
    settings.edit(editor, "Endpoint", "http://localhost:9001/v1")
    settings.save(editor)
    editor.wait_for("checks.length === 1")
    editor.eval("checks[0].reject(Object.assign(new Error('Authentication failed (HTTP 401).'), "
                "{code:'discovery_unauthorized'}))")
    editor.wait_for(STATUS + ".includes('认证失败')")
    assert "已保存" in editor.eval(STATUS)
    assert session.read_settings()["api_base"] == "http://localhost:9001/v1"


def test_simple_add_and_key_replacement_share_checks_without_duplicate_discovery(editor):
    editor.eval("void openSettings('account', 'deepseek')")
    editor.wait_for("Boolean(document.querySelector('#dialog input[type=password]'))")
    editor.eval("document.querySelector('#dialog input[type=password]').value = 'fixture-only-key'")
    settings.click(editor, "Add connection")
    editor.wait_for("checks.length === 1 && Boolean(document.querySelector('.model-conn.open'))")
    editor.wait_for(STATUS + ".includes('Checking connection')")
    editor.eval("checks[0].resolve({models:['deepseek-fixture']})")
    editor.wait_for(STATUS + ".includes('1 models found')")
    editor.wait_for("[...document.querySelectorAll('.conn-sub select option')]"
                    ".some(o => o.value === 'deepseek-fixture')")
    settings.click(editor, "Replace")
    editor.eval("const key = document.querySelector('#dialog input[type=password]'); "
                "key.value = 'fixture-only-replacement'; key.dispatchEvent(new Event('input',{bubbles:true}))")
    assert editor.eval("document.querySelector('.connection-check').hidden")
    settings.click(editor, "Save key")
    editor.wait_for("checks.length === 2")
    editor.eval("checks[1].reject(Object.assign(new Error('Authentication failed (HTTP 401).'), "
                "{code:'discovery_unauthorized'}))")
    editor.wait_for(STATUS + ".includes('Authentication failed')")
    assert editor.eval("checks.length") == 2


def test_first_model_does_not_replace_a_custom_model_draft(client, editor):
    editor.eval("void openSettings('account', 'ollama')")
    editor.wait_for("Boolean(document.querySelector('#dialog input[type=url]'))")
    settings.click(editor, "Add connection")
    editor.wait_for("checks.length === 1 && Boolean(document.querySelector('.model-conn.open'))")
    cid = editor.eval("document.querySelector('.model-conn.open').dataset.connection")
    editor.eval("const picker = document.querySelector('.conn-sub select'); "
                "picker.value = picker.options[picker.options.length - 1].value; "
                "picker.dispatchEvent(new Event('change', {bubbles:true})); "
                "const custom = document.querySelector('[aria-label=\"Model ID\"]'); "
                "custom.value = 'unsaved-model'; custom.dispatchEvent(new Event('input',{bubbles:true}))")
    editor.eval("checks[0].resolve({models:['server-default']})")
    editor.wait_for(STATUS + ".includes('1 models found')")
    assert editor.eval("document.querySelector('[aria-label=\"Model ID\"]').value") == "unsaved-model"
    assert not editor.eval("document.querySelector('[aria-label=\"Model ID\"]').hidden")
    assert not session.read_settings()["connections"][cid]["config"].get("model")
