"""Restore failures keep files, checkpoints and conversation intact through the real HTTP API."""
import pytest

from test_rewind_preview import conversation, message
from test_server import project as project_fixture
from test_snapshot_repositories import advance, contents, repository

project = project_fixture


def nested_turn(client):
    c = conversation(client)
    (c.cwd / "homepage.html").write_text("<h1>Original homepage</h1>\n")
    repository(c.cwd / "tools" / "helper")
    commit = message(c, "Update the homepage and commit changes in tools/helper")
    (c.cwd / "homepage.html").write_text("<h1>Updated homepage</h1>\n")
    advance(c.cwd / "tools" / "helper")
    changes = c.snaps.diff(commit, max_chars=0)
    c.snaps.finish(commit, changes["to"])
    c.agent.journal("changes", files=changes["files"], commit=commit, to=changes["to"])
    c.mine()
    return c


@pytest.mark.parametrize("route,body", [
    ("undo", {}), ("rewind", {"n": 0, "what": "both"}),
    ("revert-files", {"paths": ["homepage.html", "tools/helper"]}),
])
def test_restore_api_reports_the_protected_path_without_partial_changes(project, route, body):
    c = nested_turn(project)
    before, entries, messages = contents(c.cwd), c.snaps.entries(), c.messages()
    transcript, notes = list(c.agent.items), list(c.agent.notes)
    status, data = project.request(f"/api/sessions/{c.dir.name}/{route}", body)
    assert status == 409 and "nested Git repository at tools/helper" in data["error"]
    assert "No files were changed; checkpoints were kept" in data["error"]
    assert "could not be read" not in data["error"]
    assert contents(c.cwd) == before and c.snaps.entries() == entries
    assert c.messages() == messages and c.agent.items == transcript and c.agent.notes == notes
    assert c.agent.meta["model_calls"] == 0


def test_rewind_preview_disables_file_restore_but_conversation_only_still_works(project):
    c = nested_turn(project)
    before, entries = contents(c.cwd), c.snaps.entries()
    status, data = project.request(f"/api/sessions/{c.dir.name}/rewind-preview?n=0")
    assert status == 200 and data["files"] == []
    assert "nested Git repository at tools/helper" in data["off"]
    assert contents(c.cwd) == before and c.snaps.entries() == entries
    status, data = project.request(f"/api/sessions/{c.dir.name}/rewind", {"n": 0, "what": "conversation"})
    assert status == 200 and data["conversation"] and data["files"] == 0
    assert contents(c.cwd) == before and c.snaps.entries() == entries


def test_selective_restore_still_works_after_a_blocked_undo(project):
    c = nested_turn(project)
    assert project.request(f"/api/sessions/{c.dir.name}/undo", {})[0] == 409
    before, entries = contents(c.cwd / "tools"), c.snaps.entries()
    status, data = project.request(f"/api/sessions/{c.dir.name}/revert-files", {"paths": ["homepage.html"]})
    assert status == 200 and data["files"] == [{"status": "M", "path": "homepage.html"}]
    assert (c.cwd / "homepage.html").read_text() == "<h1>Original homepage</h1>\n"
    assert contents(c.cwd / "tools") == before and c.snaps.entries() == entries
