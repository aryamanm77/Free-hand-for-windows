"""A browser compare link must keep the whole Git ref out of URL fragments and queries."""
from __future__ import annotations

from urllib.parse import unquote, urlsplit

import pytest

from freehand import gitflow


@pytest.mark.parametrize("branch", ["fix/#123", "feature/100%done", "feature/a&b", "feature/中文"])
def test_browser_pr_links_encode_both_refs(tmp_path, monkeypatch, branch):
    base = "release/#stable"
    monkeypatch.setattr(gitflow, "summary", lambda *args, **kwargs: {
        "branch": branch, "default": base, "upstream": "origin/" + branch, "ahead": 0,
        "gh": False, "web": "https://github.com/example/project",
    })
    result = gitflow.create_pr(tmp_path)
    parsed = urlsplit(result["url"])
    assert not result["created"]
    assert parsed.fragment == ""
    assert parsed.query == "expand=1"
    assert unquote(parsed.path) == f"/example/project/compare/{base}...{branch}"
