"""JSON diagnostic values on stdout are not JSON-RPC messages or an EOF marker."""
from __future__ import annotations

import json
import sys

import pytest

from freehand import mcp


@pytest.mark.parametrize("diagnostic", [None, [], "starting", 42, True])
def test_json_diagnostics_do_not_break_a_later_valid_reply(diagnostic):
    script = (
        "import json, sys\n"
        f"print({json.dumps(diagnostic)!r}, flush=True)\n"
        "for line in sys.stdin:\n"
        "    request = json.loads(line)\n"
        "    if 'id' in request:\n"
        "        print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':{'ok':True}}), flush=True)\n"
    )
    with mcp.Client("diagnostics", {"command": sys.executable, "args": ["-c", script]}, timeout=1) as client:
        assert client.request("tools/list") == {"ok": True}
