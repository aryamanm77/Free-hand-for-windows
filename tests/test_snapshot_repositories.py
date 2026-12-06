"""A gitlink is not a backup of an embedded repository or its uncommitted work."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from freehand.snapshots import SnapshotError, Snapshots


def git(cwd: Path, *args: str) -> str:
    # Background maintenance can remove a transient lock between the before/after byte comparisons.
    return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@localhost",
                           "-c", "commit.gpgsign=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
                          cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def repository(path: Path, git_dir: Path | None = None) -> None:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", *([f"--separate-git-dir={git_dir}"] if git_dir else []))
    (path / "tracked.txt").write_text("original\n")
    git(path, "add", "tracked.txt")
    git(path, "commit", "-qm", "initial")


def advance(path: Path) -> None:
    (path / "tracked.txt").write_text("local commit\n")
    git(path, "add", "tracked.txt")
    git(path, "commit", "-qm", "local-only commit")
    (path / "tracked.txt").write_text("uncommitted edit\n")
    (path / "draft.txt").write_text("untracked draft\n")


def finish(snaps: Snapshots, commit: str) -> None:
    snaps.finish(commit, snaps.diff(commit, max_chars=0)["to"])


def contents(path: Path) -> dict[str, bytes]:
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}


@pytest.fixture
def workspace(tmp_path):
    work, session = tmp_path / "work", tmp_path / "session"
    work.mkdir()
    session.mkdir()
    (work / "a.txt").write_text("before\n")
    return Snapshots(session, work)


@pytest.mark.parametrize("outer_git", [False, True])
@pytest.mark.parametrize("change", ["advanced", "added"])
def test_undo_checks_the_whole_plan_before_touching_any_files(workspace, outer_git, change):
    snaps, work = workspace, workspace.workdir
    if outer_git:
        git(work, "init", "-q")
    inner = work / "inner"
    if change != "added":
        repository(inner)
    commit = snaps.checkpoint("edit the project and inner repository")
    assert commit
    (work / "a.txt").write_text("changed\n")
    (work / "added.txt").write_text("new outer file\n")
    if change == "added":
        repository(inner)
    advance(inner)
    finish(snaps, commit)
    assert snaps._git("ls-tree", snaps.entries()[-1]["end"], "--", "inner").startswith("160000 commit ")
    before, entries, head = contents(work), snaps.entries(), git(inner, "rev-parse", "HEAD")
    with pytest.raises(SnapshotError, match="nested Git repository.*inner"):
        snaps.undo(require_end=True)
    assert contents(work) == before
    assert git(inner, "rev-parse", "HEAD") == head
    assert snaps.entries() == entries


@pytest.mark.parametrize("operation", ["restore", "restore_paths", "restore_to", "preview_restore_to"])
def test_every_restore_entry_point_protects_the_repository(workspace, operation):
    snaps, work = workspace, workspace.workdir
    repository(work / "inner")
    commit = snaps.checkpoint("change both")
    (work / "a.txt").write_text("changed\n")
    advance(work / "inner")
    finish(snaps, commit)
    before, entries = contents(work), snaps.entries()
    args = (commit, ["a.txt", "inner"]) if operation == "restore_paths" else (commit,)
    with pytest.raises(SnapshotError, match="nested Git repository.*inner"):
        getattr(snaps, operation)(*args)
    assert contents(work) == before and snaps.entries() == entries


@pytest.mark.parametrize("selective", [False, True])
def test_ordinary_file_restore_does_not_block_an_unaffected_repository(workspace, selective):
    snaps, work = workspace, workspace.workdir
    git(work, "init", "-q")
    inner = work / "inner"
    repository(inner)
    commit = snaps.checkpoint("change ordinary files")
    (work / "a.txt").write_text("changed\n")
    if selective:
        advance(inner)
    else:
        (inner / "tracked.txt").write_text("uncommitted edit\n")
        (inner / "draft.txt").write_text("untracked draft\n")
    finish(snaps, commit)
    before, entries = contents(inner), snaps.entries()
    if selective:
        assert snaps.restore_paths(commit, ["a.txt"]) == [("M", "a.txt")]
        assert snaps.entries() == entries
    else:
        assert snaps.undo(require_end=True)[1] == [("M", "a.txt")]
        assert snaps.entries() == []
    assert (work / "a.txt").read_text() == "before\n" and contents(inner) == before


@pytest.mark.parametrize("kind", ["gitfile", "worktree", "submodule"])
def test_git_files_and_linked_worktrees_are_also_protected(workspace, tmp_path, kind):
    snaps, inner = workspace, workspace.workdir / "inner"
    storage = tmp_path / "git-storage"
    if kind == "gitfile":
        repository(inner, storage)
    else:
        repository(storage)
        if kind == "worktree":
            git(storage, "worktree", "add", "-qb", "inner-work", str(inner))
        else:
            git(snaps.workdir, "init", "-q")
            git(snaps.workdir, "-c", "protocol.file.allow=always",
                "submodule", "add", "-q", str(storage), "inner")
    assert (inner / ".git").is_file()
    commit = snaps.checkpoint("edit inner")
    advance(inner)
    finish(snaps, commit)
    before, stored, entries = contents(inner), contents(storage), snaps.entries()
    with pytest.raises(SnapshotError, match="nested Git repository.*inner"):
        snaps.undo(require_end=True)
    assert contents(inner) == before and contents(storage) == stored and snaps.entries() == entries


def test_restoring_a_file_does_not_delete_a_directory_containing_a_repository(workspace):
    snaps, work = workspace, workspace.workdir
    (work / "container").write_text("was a file\n")
    commit = snaps.checkpoint("replace a file with a directory")
    (work / "container").unlink()
    repository(work / "container" / "deep" / "inner")
    before, entries = contents(work), snaps.entries()
    with pytest.raises(SnapshotError, match="nested Git repository.*container/deep/inner"):
        snaps.restore_paths(commit, ["container"])
    assert contents(work) == before and snaps.entries() == entries


def test_restoring_old_child_paths_does_not_write_into_a_new_repository(workspace):
    snaps, work = workspace, workspace.workdir
    inner = work / "inner"
    inner.mkdir()
    (inner / "old.txt").write_text("old content\n")
    commit = snaps.checkpoint("replace a directory with a repository")
    (inner / "old.txt").unlink()
    repository(inner)
    before = contents(work)
    with pytest.raises(SnapshotError, match="nested Git repository.*inner"):
        snaps.restore_paths(commit, ["inner/old.txt"])
    assert contents(work) == before


@pytest.mark.skipif(os.name == "nt", reason="symlinks require privileges on Windows")
def test_removing_a_symlink_to_a_repository_leaves_the_repository_alone(workspace, tmp_path):
    snaps, work = workspace, workspace.workdir
    outside = tmp_path / "outside"
    repository(outside)
    commit = snaps.checkpoint("add symlinks")
    (work / "link").symlink_to(outside, target_is_directory=True)
    (work / "container").mkdir()
    (work / "container" / "link").symlink_to(outside, target_is_directory=True)
    finish(snaps, commit)
    before = contents(outside)
    snaps.undo(require_end=True)
    assert not (work / "link").is_symlink() and not (work / "container").exists()
    assert contents(outside) == before


def test_an_unreadable_directory_aborts_the_plan_before_any_changes(workspace, monkeypatch):
    snaps, work = workspace, workspace.workdir
    (work / "container").write_text("was a file\n")
    commit = snaps.checkpoint("replace a file with a directory")
    (work / "container").unlink()
    (work / "container").mkdir()
    (work / "container" / "keep.txt").write_text("keep this\n")
    (work / "added.txt").write_text("also keep this\n")
    before, entries = contents(work), snaps.entries()

    def unreadable(top, *, onerror, followlinks):
        onerror(PermissionError("cannot read container"))

    monkeypatch.setattr("freehand.snapshots.os.walk", unreadable)
    with pytest.raises(SnapshotError, match="Cannot check restore paths"):
        snaps.restore_paths(commit, ["added.txt", "container"])
    assert contents(work) == before and snaps.entries() == entries


def test_repository_marker_uses_the_filesystems_case_rules(workspace):
    snaps, inner = workspace, workspace.workdir / "inner"
    repository(inner)
    (inner / ".git").rename(inner / ".GIT")
    if not (inner / ".git").exists():
        pytest.skip("case-sensitive filesystem: .GIT is not a Git repository marker")
    commit = snaps.checkpoint("edit inner with a case-insensitive marker")
    advance(inner)
    finish(snaps, commit)
    before, entries = contents(inner), snaps.entries()
    with pytest.raises(SnapshotError, match="nested Git repository.*inner"):
        snaps.undo(require_end=True)
    assert contents(inner) == before and snaps.entries() == entries
