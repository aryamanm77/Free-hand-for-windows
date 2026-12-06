"""The real browser shows a Copilot device code without asking for an API key."""
from __future__ import annotations

import threading

from freehand.runtime import copilot
import test_web_e2e as e2e
import test_workbench as wb
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page


def test_copilot_device_login_adds_connection_in_browser(client, chrome_page, monkeypatch):
    finish = threading.Event()
    monkeypatch.setattr(copilot, "available", lambda: True)
    def invoke(operation, *, notify=None, timeout=300):
        status = {"authenticated": True, "login": "octocat"}
        if operation == "login":
            notify({"login": {"url": "https://github.com/login/device", "code": "TEST-CODE"}})
            assert finish.wait(15)
            copilot.remember(status)
            return status
        return {"status": status, "models": [{"slug": "test-model", "name": "Test"}]}
    monkeypatch.setattr(copilot, "invoke", invoke)
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("window.open = () => null; void openSettings('account', 'copilot')")
    page.wait_for("Boolean(document.querySelector('.models-simple'))")
    page.wait_for("[...document.querySelectorAll('button')].some(b => b.textContent.includes('Sign in with GitHub'))")
    assert not page.eval("Boolean(document.querySelector('.models-simple input[type=password]'))")
    page.eval("[...document.querySelectorAll('button')]"
              ".find(b => b.textContent.includes('Sign in with GitHub')).click()")
    try:
        page.wait_for("document.querySelector('.models-simple [role=status]')?.textContent.includes('TEST-CODE')")
        href = page.eval("document.querySelector('.models-simple [role=status] a').href")
        assert href == "https://github.com/login/device"
    finally:
        finish.set()
    page.wait_for("[...document.querySelectorAll('.model-conn')].some(e => e.textContent.includes('GitHub Copilot'))")
    assert client.hub.settings(None)["provider"] == "copilot"
    page.eval("[...document.querySelectorAll('button')].find(b => b.textContent === 'Add connection').click()")
    page.wait_for("Boolean(document.querySelector('.service-tile[data-service=chatgpt]'))")
    page.eval("document.querySelector('.service-tile[data-service=chatgpt]').click()")
    page.wait_for("[...document.querySelectorAll('button')].some(b => b.textContent === 'Sign in with ChatGPT')")
    assert not page.exceptions
