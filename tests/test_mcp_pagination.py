"""Incomplete or cyclic tool lists must not be presented as complete results."""
from __future__ import annotations

import pytest

from freehand import mcp


def client_with_pages(pages):
    client = mcp.Client.__new__(mcp.Client)
    client.request = lambda *args, **kwargs: next(pages)
    return client


def test_a_repeated_tool_cursor_reports_an_error_instead_of_duplicate_tools():
    page = {"tools": [{"name": "echo"}], "nextCursor": "same"}
    client = client_with_pages(iter([page] * 50))
    with pytest.raises(mcp.McpError, match="cursor"):
        client.tools()


def test_the_page_limit_reports_an_incomplete_list_instead_of_silent_truncation():
    client = client_with_pages(iter({"tools": [{"name": f"tool-{n}"}], "nextCursor": str(n)} for n in range(50)))
    with pytest.raises(mcp.McpError, match="page"):
        client.tools()


def test_the_final_allowed_page_can_complete_normally():
    pages = [{"tools": [{"name": f"tool-{n}"}], "nextCursor": str(n)} for n in range(49)]
    pages.append({"tools": [{"name": "last"}]})
    assert len(client_with_pages(iter(pages)).tools()) == 50
