"""One-turn adapter for the official Copilot SDK, isolated from the Python 3.9 agent runtime.

No tools execute here. Each request imports Freehand's current transcript into a fresh SDK session; the SDK's
pending tool calls are returned to Freehand, then the disposable session is aborted and deleted.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from typing import Any, Callable

from freehand.runtime import auth
from freehand.runtime.copilot import CopilotError, INSTALL


def history(items: list[dict]) -> list[dict]:
    events = []
    for index, item in enumerate(items):
        role, content = item.get("role"), item.get("content") or ""
        attachments = []
        if isinstance(content, list):
            text = []
            for part in content:
                if part.get("type") == "text":
                    text.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    if not url.startswith("data:") or ";base64," not in url:
                        raise CopilotError("Copilot image inputs must be inline data URLs, not remote URLs or paths.")
                    head, data = url.split(";base64,", 1)
                    attachments.append({"type": "blob", "mimeType": head[5:], "data": data,
                                        "displayName": "image"})
                else:
                    raise CopilotError("Unsupported Copilot message content; use text or inline images.")
            content = "".join(text)
        if role == "user":
            events.append({"type": "user.message", "data": {"content": content, "attachments": attachments}})
        elif role == "assistant":
            calls = [{"toolCallId": c["id"], "name": c["function"]["name"],
                      "arguments": json.loads(c["function"].get("arguments") or "{}")}
                     for c in item.get("tool_calls") or []]
            events.append({"type": "assistant.message", "data": {"messageId": f"freehand-{index}",
                           "content": content, "toolRequests": calls}})
            events.extend({"type": "tool.execution_start", "data": {"toolCallId": c["toolCallId"],
                           "toolName": c["name"], "arguments": c["arguments"]}} for c in calls)
        elif role == "tool":
            events.append({"type": "tool.execution_complete", "data": {"toolCallId": item["tool_call_id"],
                           "success": True, "result": {"content": content}}})
        else:
            raise CopilotError("Unsupported Copilot transcript role; expected user, assistant or tool.")
    return events


def check_policy(snapshot: Any) -> None:
    data = snapshot if isinstance(snapshot, dict) else snapshot.to_dict() if snapshot is not None else None
    if (not data or data.get("failClosed", True) or data.get("managedKeys")
            or data.get("bypassPermissionsDisabled") or data.get("policyHelperFailure")
            or data.get("sandboxEnabledByUndeterminedPolicy")):
        raise CopilotError("This Copilot connection has managed settings or unresolved policy. "
                           "Freehand's external tool loop cannot enforce those controls; use an approved "
                           "Copilot client instead.", 403)


class Turn:
    def __init__(self, emit: Callable[[dict], Any]):
        self.emit = emit
        self.done = asyncio.Event()
        self.messages: list[dict] = []
        self.usage: dict | None = None
        self.error: CopilotError | None = None
        self.finish = ""
        self.refusal = False
        self.reasoning = False
        self.active = False
        self.complete = False

    def event(self, event: Any) -> None:
        event = event if isinstance(event, dict) else event.to_dict()
        kind, data = event.get("type"), event.get("data") or {}
        if event.get("agentId") or data.get("agentId"):
            return
        if kind == "assistant.turn_start":
            self.active = True
        if kind == "session.managed_settings_resolved":
            try:
                check_policy(data)
            except CopilotError as exc:
                self.error = exc
                self.done.set()
        if not self.active and kind != "session.error":
            return
        if kind == "assistant.message_delta":
            self.emit({"event": "response.output_text.delta", "data": {"delta": data.get("deltaContent", "")}})
        elif kind == "assistant.reasoning_delta":
            if not self.reasoning:
                self.emit({"event": "response.reasoning_summary_part.added", "data": {}})
                self.reasoning = True
            self.emit({"event": "response.reasoning_summary_text.delta",
                       "data": {"delta": data.get("deltaContent", "")}})
        elif kind == "assistant.message":
            self.messages.append(data)
        elif kind == "assistant.usage":
            self.usage = {"input_tokens": data.get("inputTokens") or 0,
                          "output_tokens": data.get("outputTokens") or 0,
                          "input_tokens_details": {"cached_tokens": data.get("cacheReadTokens") or 0,
                                                   "cache_write_tokens": data.get("cacheWriteTokens") or 0}}
            self.finish = data.get("finishReason") or ""
            self.refusal = bool(data.get("contentFilterTriggered")) or self.finish == "content_filter"
        elif kind == "session.error":
            # The deliberate one-turn SDK limit is the handoff to Freehand, not a failed model response.
            if data.get("errorType") == "max_tool_turns" and self.complete:
                return
            status = data.get("statusCode") or 400
            # Service exceptions can contain headers, URLs or tokens. Only a fixed explanation crosses the pipe.
            self.error = CopilotError("Copilot could not complete the request. Check the selected model, "
                                      "subscription, organization policies and network.", status)
            self.done.set()
        elif kind == "session.idle":
            self.done.set()
        if self.messages and self.usage is not None:
            last = self.messages[-1]
            if (last.get("chunkIndex") or 0) + 1 >= (last.get("chunkCount") or 1):
                self.complete = True
                self.done.set()

    def result(self, model: str) -> dict:
        if self.error:
            raise self.error
        if self.refusal:
            return {"output": {}, "usage": self.usage or {}, "status": "completed", "model": model,
                    "refusal": {"type": "content_filter"}}
        if not self.messages:
            raise CopilotError("Copilot ended the request without an assistant response.")
        calls, seen = [], set()
        for message in self.messages:
            for call in message.get("toolRequests") or []:
                if call["toolCallId"] not in seen:
                    seen.add(call["toolCallId"])
                    calls.append({"id": call["toolCallId"], "type": "function", "function": {
                        "name": call["name"], "arguments": json.dumps(call.get("arguments") or {})}})
        output = {"role": "assistant", "content": "".join(m.get("content") or "" for m in self.messages)}
        if calls:
            output["tool_calls"] = calls
        if self.reasoning:
            self.emit({"event": "response.reasoning_summary_part.done", "data": {}})
        self.emit({"event": "response.output_item.done", "data": {}})
        self.emit({"event": "response.completed", "data": {}})
        return {"output": output, "usage": self.usage or {}, "model": model,
                "status": "incomplete" if self.finish in ("length", "max_tokens") else "completed",
                "incomplete_details": {"reason": "max_output_tokens"} if self.finish in ("length", "max_tokens")
                else None}


def options() -> dict:
    # Disable all ambient instruction/tool discovery: the existing Freehand prompt and tool schemas are authoritative.
    return {"enable_config_discovery": False, "instructions": {"skip_custom_instructions": True},
            "hooks": {"enable_repository_hooks": False, "enable_host_hooks": False},
            "state": {"infinite_sessions": {"enabled": False}, "memory": {"enabled": False},
                      "enable_cross_session_store": False, "skip_embedding_retrieval": True},
            "skills": {"enabled": False}, "execution": {"max_tool_turns": 1,
            "autopilot": {"continuation_enabled": False, "max_continues": 0}},
            "github": {"fetch_managed_settings": True}, "events": {"streaming": True}}


async def call(client: Any, sdk: Any, request: dict, emit: Callable[[dict], Any]) -> dict:
    from copilot.tools import Tool
    turn = Turn(emit)
    params = options()
    params.update(model=request["model"], system_message={"mode": "replace", "content": request["prompt"]},
                  tools={"definitions": [Tool(name=t["name"], description=t["description"],
                         parameters=t["parameters"], handler=None, defer="never", overrides_built_in_tool=True)
                         for t in request["tools"]],
                         "available_tools": [f"custom:{t['name']}" for t in request["tools"]]})
    if request.get("effort"):
        model = next((m for m in await client.list_models() if m.id == request["model"]), None)
        supports = model.capabilities.supports if model is not None else None
        if supports is not None and supports.reasoning_effort:
            params.setdefault("inference", {})["reasoning_effort"] = request["effort"]
    session = await client.create_session(**params)
    unsubscribe = session.on(turn.event)
    try:
        check_policy(await session.rpc.managed_settings.get())
        imported = sdk.SessionHistoryImportConversationRequest.from_dict({"events": history(request["items"])})
        await session.rpc.history.import_conversation(imported)
        await session.rpc.send_messages(sdk.SendMessagesRequest(messages=[], max_tool_turns=1))
        await turn.done.wait()
        check_policy(await session.rpc.managed_settings.get())
        return turn.result(request["model"])
    finally:
        unsubscribe()
        # A declaration-only tool has no handler. Abort it rather than submitting a made-up tool result.
        with contextlib.suppress(Exception):
            await asyncio.wait_for(session.abort(), 5)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.delete_session(session.session_id), 5)


async def status(client: Any) -> dict:
    info = await client.get_auth_status()
    return {"authenticated": info.is_authenticated, "login": info.login or ""}


async def login(client: Any, sdk: Any, emit: Callable[[dict], Any]) -> dict:
    params = options()
    params["execution"]["max_tool_turns"] = 0
    params["github"] = {"fetch_managed_settings": False}
    params["tools"] = {"available_tools": []}
    session = await client.create_session(**params)
    flow = None
    try:
        api = session.rpc.accounts.login
        flow = await api.begin(sdk.AuthLoginBeginRequest(kind=sdk.LoginProviderKind.GIT_HUB,
                                                        method=sdk.AuthLoginMethod.DEVICE_CODE))
        step = flow.step
        while True:
            data = step.to_dict()
            kind = data.get("kind")
            if kind == "completed" and (data.get("result") or {}).get("status") == "completed":
                return await status(client)
            if kind == "device-code":
                if str(data.get("verificationUri") or "").rstrip("/") != "https://github.com/login/device":
                    raise CopilotError("Copilot returned an unexpected GitHub verification address.")
                emit({"login": {"url": data["verificationUri"], "code": data["userCode"]}})
            elif kind != "awaiting":
                if kind == "error":
                    raise CopilotError("GitHub authorization failed or expired. Run `freehand login copilot` again.")
                raise CopilotError("Copilot login requires an account or secure-storage decision. "
                                   "Check your system keychain, or use a supported environment token; "
                                   "see docs/copilot.md.")
            step = await api.advance(sdk.AuthLoginAdvanceRequest(flow_id=flow.flow_id))
    finally:
        if flow:
            with contextlib.suppress(Exception):
                await session.rpc.accounts.login.cancel(sdk.AuthLoginCancelRequest(flow_id=flow.flow_id))
        with contextlib.suppress(Exception):
            await client.delete_session(session.session_id)


async def serve(emit: Callable[[dict], Any]) -> None:
    try:
        from copilot import CopilotClient, RuntimeConnection
        import copilot.rpc as sdk
    except (ImportError, SyntaxError):
        emit({"error": INSTALL})
        return
    client = CopilotClient(mode="empty", runtime=RuntimeConnection.for_inprocess(
        base_directory=str(auth.home() / "copilot-sdk")))
    try:
        while line := await asyncio.to_thread(sys.stdin.readline):
            try:
                request = json.loads(line)
                operation = request["operation"]
                if operation == "login":
                    result = await login(client, sdk, emit)
                elif operation == "logout":
                    await client.start()
                    await client.rpc.account.logout_current()
                    result = await status(client)
                elif operation == "status":
                    result = await status(client)
                else:
                    info = await status(client)
                    if not info["authenticated"]:
                        raise CopilotError("Not signed in with GitHub Copilot. Run `freehand login copilot`.", 401)
                    if operation == "models":
                        result = {"status": info, "models": [{"slug": m.id, "name": m.name}
                                                             for m in await client.list_models()]}
                    elif operation == "call":
                        result = await call(client, sdk, request, emit)
                    else:
                        raise CopilotError("Unknown Copilot adapter operation.")
                emit({"result": result})
            except CopilotError as exc:
                emit({"error": str(exc), "status": exc.status})
            except Exception:
                emit({"error": "The Copilot SDK could not complete this operation. Check its runtime installation, "
                      "sign-in, model access and network; see docs/copilot.md.", "status": 400})
    finally:
        await client.stop()


def main() -> None:
    output = sys.stdout
    # SDK diagnostics must not share the protocol stream, and may contain service-provided sensitive details.
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        def emit(message: dict) -> None:
            output.write(json.dumps(message) + "\n")
            output.flush()
        asyncio.run(serve(emit))


if __name__ == "__main__":
    main()
