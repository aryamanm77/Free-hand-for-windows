"""A live MCP process can close stdout before exiting; report it as a transport error."""
from __future__ import annotations

import sys

import pytest

from freehand import mcp


def test_a_server_that_closes_stdout_without_exiting_reports_an_mcp_error():
    transport = mcp.Stdio({"command": sys.executable, "args": ["-c", "import os,time; os.close(1); time.sleep(15)"]})
    try:
        with pytest.raises(mcp.McpError, match="closed.*output"):
            transport.receive(1)
        assert transport.proc.poll() is None
    finally:
        transport.proc.terminate()
        transport.close()
