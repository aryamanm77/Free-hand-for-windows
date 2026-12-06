"""A connection's saved model list: Settings → Models edits it without discovery, and the composer pickers
offer exactly the saved list. Real Chrome; no model APIs are called."""
from __future__ import annotations

import json

import pytest

from freehand import session, ui
import test_connections as conn
import test_web_e2e as e2e
import test_workbench as wb
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page
ROWS = "[...document.querySelectorAll('.pop.models .model-list button')].map(b => b.title)"


@pytest.fixture(autouse=True)
def no_page_exceptions(chrome_page):
    yield chrome_page
    assert not chrome_page.exceptions, chrome_page.exceptions


@pytest.fixture(autouse=True)
def offline_discovery(monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: [])


def save_list(client, cid, names):
    status, data = wb.post(client, "connection", operation="models", id=cid, models=names)
    assert status == 200, data
    return data


def open_models(page):
    page.eval("void openSettings('account')")
    page.wait_for("Boolean(document.querySelector('[data-section=models] .model-conn'))")


def open_connection(page, cid):
    page.eval(f"document.querySelector('[data-connection={json.dumps(cid)}]').click()")
    page.wait_for(f"document.querySelector('.model-conn[data-connection={json.dumps(cid)}]')?.classList"
                  ".contains('open') && Boolean(document.querySelector('.model-checklist'))")


def rows(page):
    return page.eval("[...document.querySelectorAll('.model-checklist-row')].map(r => "
                     "[r.querySelector('.model-checklist-name').textContent, r.querySelector('input').checked])")


def click_tool(page, text):
    page.wait_for("[...document.querySelectorAll('.model-list-tools button')]"
                  f".some(b => b.textContent === {json.dumps(text)} && !b.disabled)")
    page.eval("[...document.querySelectorAll('.model-list-tools button')]"
              f".find(b => b.textContent === {json.dumps(text)}).click()")


def test_typed_and_discovered_names_are_saved_together(client, chrome_page, monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: ["svc-a", "svc-b"])
    cid = conn.add(client, name="Hand", config={"provider": "openai-chat", "auth": "none", "model": "hand-typed",
                                                "api_base": "http://localhost:9000/v1"}, default=True)
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.wait_for("!view.modelsLoading")
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    # the automatic check found the names: unticked, while the default stays ticked
    chrome_page.wait_for("document.querySelector('.connection-check-status')?.textContent.includes('2 models found')")
    assert rows(chrome_page) == [["hand-typed", True], ["svc-a", False], ["svc-b", False]]
    # tick a discovered name and add a hand-typed one: both survive the save
    chrome_page.eval("[...document.querySelectorAll('.model-checklist-row')]"
                     ".find(r => r.querySelector('.model-checklist-name').textContent === 'svc-a')"
                     ".querySelector('input').click()")
    chrome_page.eval("(() => { const box = document.querySelector('[aria-label=\"Add model ID\"]'); "
                     "box.value = 'hand-new'; box.dispatchEvent(new Event('input', {bubbles:true})); })()")
    click_tool(chrome_page, "Add")
    chrome_page.wait_for("[...document.querySelectorAll('.model-checklist-name')]"
                         ".some(n => n.textContent === 'hand-new')")
    # with nothing saved, removing the saved list is not on offer
    assert chrome_page.eval("[...document.querySelectorAll('.model-list-tools button')]"
                            ".find(b => b.textContent === \"Use the service's list\").disabled")
    click_tool(chrome_page, "Save list")
    chrome_page.wait_for("[...document.querySelectorAll('.toast')]"
                         ".some(n => n.textContent.includes('Model list saved'))")
    assert session.read_settings()["connections"][cid]["models"] == ["hand-typed", "svc-a", "hand-new"]
    # with a list saved, removing it is on offer again
    assert not chrome_page.eval("[...document.querySelectorAll('.model-list-tools button')]"
                                ".find(b => b.textContent === \"Use the service's list\").disabled")
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0


def test_saving_follows_the_checklists_display_order(client, chrome_page, monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: ["d-a", "d-b", "d-c"])
    cid = conn.add(client, name="Order", config={"provider": "openai-chat", "auth": "none", "model": "def",
                                                 "api_base": "http://localhost:9000/v1"}, default=True)
    start(chrome_page, client, wb.create(client))
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    chrome_page.wait_for("document.querySelector('.connection-check-status')?.textContent"
                         ".includes('3 models found')")
    for name in ("d-c", "d-a"):                          # ticked in the reverse of their display order
        chrome_page.eval(f"[...document.querySelectorAll('.model-checklist-row')]"
                         f".find(r => r.querySelector('.model-checklist-name').textContent === {json.dumps(name)})"
                         ".querySelector('input').click()")
    click_tool(chrome_page, "Save list")
    chrome_page.wait_for("[...document.querySelectorAll('.toast')]"
                         ".some(n => n.textContent.includes('Model list saved'))")
    assert session.read_settings()["connections"][cid]["models"] == ["def", "d-a", "d-c"]


def test_a_big_discovery_is_not_preticked_and_save_explains_the_limit(client, chrome_page, monkeypatch):
    names = [f"svc-{i:04d}" for i in range(1200)]
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: names)
    cid = conn.add(client, name="Big", config={"provider": "openai-chat", "auth": "none"})
    start(chrome_page, client, wb.create(client))
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    chrome_page.wait_for("document.querySelector('.connection-check-status')?.textContent"
                         ".includes('1200 models found')")
    assert chrome_page.eval("document.querySelectorAll('.model-checklist-row').length") == 1200
    assert chrome_page.eval("document.querySelectorAll('.model-checklist input:checked').length") == 0
    assert chrome_page.eval("[...document.querySelectorAll('.model-list-tools button')]"
                            ".find(b => b.textContent === 'Save list').disabled")
    assert "1000" in chrome_page.eval("[...document.querySelectorAll('.model-list-tools button')]"
                                      ".find(b => b.textContent === 'Save list').title")


def test_ticking_keeps_focus_and_scroll(client, chrome_page, monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: [f"svc-{i:02d}" for i in range(30)])
    cid = conn.add(client, name="Scroll", config={"provider": "openai-chat", "auth": "none", "model": "svc-00"},
                   default=True)
    start(chrome_page, client, wb.create(client))
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    chrome_page.wait_for("document.querySelector('.connection-check-status')?.textContent.includes('30 models found')")
    before = chrome_page.eval("document.querySelector('.model-checklist').scrollTop")
    chrome_page.eval("(() => { const box = [...document.querySelectorAll('.model-checklist-row')]"
                     ".find(r => r.querySelector('.model-checklist-name').textContent === 'svc-05')"
                     ".querySelector('input'); box.focus(); box.click(); })()")
    assert chrome_page.eval("document.activeElement?.type === 'checkbox' && "
                            "document.activeElement?.closest('.model-checklist-row')"
                            "?.querySelector('.model-checklist-name')?.textContent === 'svc-05'")
    assert chrome_page.eval("document.querySelector('.model-checklist').scrollTop") == before
    # a check that finishes while a box is focused must not drop the person's place; the re-check is held open
    # so the pending state is observable
    chrome_page.eval("window.finishRecheck = null; (() => { const original = api; api = (path, body) => { "
                     "if (path === '/api/workbench/connection-models') return new Promise((resolve) => { "
                     "window.finishRecheck = () => resolve(original(path, body)); }); "
                     "return original(path, body); }; })()")
    chrome_page.eval("[...document.querySelectorAll('.connection-check button')]"
                     ".find(b => b.textContent === 'Check again').click()")
    chrome_page.wait_for("typeof window.finishRecheck === 'function'")
    chrome_page.wait_for("document.querySelector('.connection-check-status')?.textContent"
                         ".includes('Checking connection')")
    assert chrome_page.eval("document.activeElement?.type === 'checkbox' && "
                            "document.activeElement?.closest('.model-checklist-row')"
                            "?.querySelector('.model-checklist-name')?.textContent === 'svc-05'")
    chrome_page.eval("window.finishRecheck()")
    chrome_page.wait_for("document.querySelector('.connection-check-status')?.textContent"
                         ".includes('30 models found')")
    assert chrome_page.eval("document.activeElement?.type === 'checkbox' && "
                            "document.activeElement?.closest('.model-checklist-row')"
                            "?.querySelector('.model-checklist-name')?.textContent === 'svc-05'")


def test_opening_the_models_card_adds_no_connection_models_request(client, chrome_page):
    cid = conn.add(client, name="Quiet", config={"provider": "openai-chat", "auth": "api_key"})
    save_list(client, cid, ["saved-a", "saved-b"])
    # a ready connection keeps the page on its rows; Quiet stays without a key, so opening its card checks nothing
    conn.add(client, name="Ready", config={"provider": "openai-chat", "auth": "none", "model": "r"}, default=True)
    start(chrome_page, client, wb.create(client))
    open_models(chrome_page)
    chrome_page.eval("window.modelChecks = 0; (() => { const original = api; api = (path, body) => { "
                     "if (path === '/api/workbench/connection-models') { modelChecks++; "
                     "return Promise.reject(new Error('unexpected')); } return original(path, body); }; })()")
    open_connection(chrome_page, cid)
    assert chrome_page.eval("modelChecks") == 0
    # the saved list renders from the overview alone
    assert rows(chrome_page) == [["saved-a", True], ["saved-b", True]]
    assert chrome_page.eval("document.querySelector('.model-list-status')?.textContent"
                            ".includes('Saved list: 2 models')")


def test_the_conversation_picker_offers_the_saved_list_and_the_edit(client, chrome_page, monkeypatch):
    def unavailable(cfg):
        raise RuntimeError("discovery must not run")
    monkeypatch.setattr(ui, "_fetch_models", unavailable)
    cid = conn.add(client, name="Saved", config={"provider": "openai-chat", "auth": "none", "model": "one",
                                                 "api_base": "http://localhost:9000/v1"}, default=True)
    save_list(client, cid, ["one", "two"])
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.wait_for("!view.modelsLoading")
    chrome_page.eval("pickModelAndEffort()")
    chrome_page.wait_for("document.querySelectorAll('.pop.models .model-list button').length === 2")
    assert chrome_page.eval(ROWS) == ["one", "two"]
    chrome_page.eval("closeMenus()")
    # edit the list in Settings → Models: add a typed name and save; the picker's next open starts from it
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    chrome_page.wait_for("Boolean(document.querySelector('.model-checklist'))")
    chrome_page.eval("(() => { const box = document.querySelector('[aria-label=\"Add model ID\"]'); "
                     "box.value = 'three'; box.dispatchEvent(new Event('input', {bubbles:true})); })()")
    click_tool(chrome_page, "Add")
    chrome_page.wait_for("[...document.querySelectorAll('.model-checklist-name')]"
                         ".some(n => n.textContent === 'three')")
    click_tool(chrome_page, "Save list")
    chrome_page.wait_for("[...document.querySelectorAll('.toast')]"
                         ".some(n => n.textContent.includes('Model list saved'))")
    assert session.read_settings()["connections"][cid]["models"] == ["one", "two", "three"]
    chrome_page.eval("document.querySelector('[aria-label=\"Close settings\"]').click()")
    chrome_page.wait_for("!document.querySelector('dialog[open]')")
    chrome_page.eval("pickModelAndEffort()")
    chrome_page.wait_for("document.querySelectorAll('.pop.models .model-list button').length === 3")
    assert chrome_page.eval(ROWS) == ["one", "two", "three"]
    assert client.hub.controller(sid).agent.meta["model_calls"] == 0


def test_the_new_session_page_offers_the_saved_list(client, chrome_page, monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: pytest.fail("discovery must not run"))
    cid = conn.add(client, name="Saved", config={"provider": "openai-chat", "auth": "none", "model": "one",
                                                 "api_base": "http://localhost:9000/v1"}, default=True)
    save_list(client, cid, ["one", "two"])
    start(chrome_page, client, wb.create(client))
    chrome_page.wait_for("!view.modelsLoading")
    chrome_page.eval("closeMenus(); newConversation()")
    chrome_page.wait_for("!view.session && Boolean(view.overview) && !view.modelsLoading")
    chrome_page.eval("pickModelAndEffort()")
    chrome_page.wait_for("document.querySelectorAll('.pop.models .model-list button').length === 2")
    assert chrome_page.eval(ROWS) == ["one", "two"]


def test_a_pending_pick_survives_a_list_edit(client, chrome_page, monkeypatch):
    lists = {"now": ["one", "two"]}
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: list(lists["now"]))
    conn.add(client, name="A", config={"provider": "openai-chat", "auth": "none", "model": "one",
                                       "api_base": "http://localhost:9000/v1"}, default=True)
    start(chrome_page, client, wb.create(client))
    chrome_page.wait_for("!view.modelsLoading")
    chrome_page.eval("closeMenus(); newConversation()")
    chrome_page.wait_for("!view.session && Boolean(view.overview) && !view.modelsLoading")
    chrome_page.eval("pickModelAndEffort()")
    chrome_page.wait_for("document.querySelectorAll('.pop.models .model-list button').length === 2")
    chrome_page.eval("closeMenus(); chooseNext('model', 'two')")
    chrome_page.wait_for("view.next?.model === 'two'")
    # the list is edited (as Settings does) and the overview reloaded: the pick must survive
    cid = session.read_settings()["active_connection"]
    save_list(client, cid, ["one", "two", "six"])
    chrome_page.eval("loadOverview()")
    chrome_page.wait_for("view.overview && !view.modelsLoading")
    assert chrome_page.eval("view.next?.model") == "two"
    assert chrome_page.eval("modelNow()") == "two"
    chrome_page.eval("pickModelAndEffort()")
    chrome_page.wait_for("document.querySelectorAll('.pop.models .model-list button').length === 3")
    assert chrome_page.eval(ROWS) == ["one", "two", "six"]


def test_use_the_services_list_goes_back_to_discovery(client, chrome_page, monkeypatch):
    monkeypatch.setattr(ui, "_fetch_models", lambda cfg: ["live-a", "live-b"])
    cid = conn.add(client, name="Reset", config={"provider": "openai-chat", "auth": "none", "model": "live-a",
                                                 "api_base": "http://localhost:9000/v1"}, default=True)
    save_list(client, cid, ["live-a", "saved-x"])
    sid = wb.create(client)
    start(chrome_page, client, sid)
    chrome_page.wait_for("!view.modelsLoading")
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    chrome_page.wait_for("document.querySelector('.model-list-status')?.textContent.includes('Saved list: 2 models')")
    click_tool(chrome_page, "Use the service's list")
    chrome_page.wait_for("[...document.querySelectorAll('.toast')]"
                         ".some(n => n.textContent.includes('pickers ask the service again'))")
    assert "models" not in session.read_settings()["connections"][cid]
    chrome_page.wait_for("document.querySelector('.model-list-status')?.textContent"
                         ".includes('No saved list')")
    chrome_page.eval("document.querySelector('[aria-label=\"Close settings\"]').click()")
    chrome_page.wait_for("!document.querySelector('dialog[open]')")
    chrome_page.eval("pickModelAndEffort()")
    chrome_page.wait_for("document.querySelectorAll('.pop.models .model-list button').length === 2")
    assert chrome_page.eval(ROWS) == ["live-a", "live-b"]


def test_the_models_card_speaks_chinese(client, chrome_page):
    cid = conn.add(client, name="中文", config={"provider": "openai-chat", "auth": "none", "model": "my-model",
                                                "api_base": "http://localhost:9000/v1"}, default=True)
    save_list(client, cid, ["my-model", "extra"])
    start(chrome_page, client, wb.create(client))
    chrome_page.eval("keep('freehand.appearance', {...recall('freehand.appearance',{}), language:'zh'})")
    start(chrome_page, client, wb.create(client))
    open_models(chrome_page)
    open_connection(chrome_page, cid)
    chrome_page.wait_for("document.querySelector('.model-list-status')?.textContent.includes('已保存列表')")
    assert chrome_page.eval("[...document.querySelectorAll('.model-list-tools button')]"
                            ".some(b => b.textContent === '保存列表')")
    assert chrome_page.eval("[...document.querySelectorAll('.model-list-tools button')]"
                            ".some(b => b.textContent === '使用服务列表')")
    assert chrome_page.eval("Boolean(document.querySelector('[aria-label=\"添加模型 ID\"]'))")
    assert chrome_page.eval("[...document.querySelectorAll('.model-checklist-mark')]"
                            ".some(m => m.textContent === '已保存')")
    assert chrome_page.eval("[...document.querySelectorAll('.model-checklist-row input')]"
                            ".filter(b => b.checked).length") == 2
