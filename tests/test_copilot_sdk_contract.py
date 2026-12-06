"""Opt-in native SDK contract test. Requires a pre-downloaded runtime; all inference stays on loopback."""
from __future__ import annotations

import asyncio
import os

import pytest

from fake_providers import FakeChat
from freehand import copilot_bridge


def test_native_sdk_preserves_prompt_tools_history_and_one_call_per_turn(tmp_path, monkeypatch):
    runtime = os.environ.get("FREEHAND_TEST_COPILOT_RUNTIME")
    if not runtime:
        pytest.skip("Set FREEHAND_TEST_COPILOT_RUNTIME to a pre-downloaded Copilot runtime bundle")
    for key in list(os.environ):
        if key.startswith(("COPILOT_", "GITHUB_", "GH_", "OPENAI_", "ANTHROPIC_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("COPILOT_CLI_EXTRACT_DIR", runtime)
    sdk_module = pytest.importorskip("copilot")
    from copilot import rpc
    from copilot._cli_download import get_cached_cli_path
    assert get_cached_cli_path(), "Download the pinned SDK runtime before running this offline test"
    srv = FakeChat([{"content": "Searching.", "tool_calls": [("bash", {"command": "pwd"})]}, {"content": "done"}])
    original_options = copilot_bridge.options
    def options():
        params = original_options()
        params["github"] = {"capi": {"enabled": False}, "fetch_managed_settings": False}
        params["inference"] = {"default_provider": "offline", "providers": [
            {"name": "offline", "type": "openai", "base_url": srv.url + "/v1", "wire_api": "completions"}]}
        params["working_directory"] = str(tmp_path)
        return params
    monkeypatch.setattr(copilot_bridge, "options", options)
    async def run():
        client = sdk_module.CopilotClient(mode="empty", github={"use_logged_in_user": False},
            runtime=sdk_module.RuntimeConnection.for_inprocess(base_directory=str(tmp_path / "runtime")))
        try:
            params = original_options()
            params.update(github={"fetch_managed_settings": False}, tools={"available_tools": []})
            params["execution"]["max_tool_turns"] = 0
            signin = await asyncio.wait_for(client.create_session(**params), 15)
            assert callable(signin.rpc.accounts.login.begin)
            await client.delete_session(signin.session_id)
            request = {"model": "offline-model", "prompt": "Exact Freehand prompt.",
                       "items": [{"role": "user", "content": "Please inspect."}],
                       "tools": [{"name": "bash", "description": "Exact tool description.",
                                  "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                                                 "required": ["command"]}}]}
            output = await asyncio.wait_for(copilot_bridge.call(client, rpc, request, lambda m: None), 30)
            assert len(srv.requests) == 1
            assert srv.requests[0]["messages"] == [
                {"role": "system", "content": request["prompt"]}, *request["items"]]
            assert srv.requests[0]["tools"] == [{"type": "function", "function": request["tools"][0]}]
            request["items"].extend([output["output"], {"role": "tool", "tool_call_id": "call_0_0",
                                                       "content": "Edited tool result from Freehand"}])
            output = await asyncio.wait_for(copilot_bridge.call(client, rpc, request, lambda m: None), 30)
            assert len(srv.requests) == 2
            assert output["output"] == {"role": "assistant", "content": "done"}
            assert srv.requests[1]["messages"][-1] == request["items"][-1]
            assert output["usage"]["input_tokens_details"]["cached_tokens"] == 800
        finally:
            await client.stop()
    try:
        asyncio.run(run())
    finally:
        srv.close()
