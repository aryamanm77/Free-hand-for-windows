"""Offline tests for the non-blocking PR hygiene reminder script and workflow."""
from pathlib import Path
import runpy
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
hygiene = SimpleNamespace(**runpy.run_path(str(ROOT / ".github/scripts/pr_hygiene.py")))


def test_visual_change_without_proof_triggers_reminder():
    notes = hygiene.evaluate_pr(["src/freehand/web/app.js"], "Updated button spacing.", "fix/spacing")
    assert len(notes) == 1
    assert "Visual proof" in notes[0]


def test_visual_change_with_screenshot_or_code_snippet_passes():
    assert hygiene.evaluate_pr(
        ["src/freehand/tui.py"],
        "![after](https://github.com/user-attachments/assets/abc)",
        "fix/tui",
    ) == []
    assert hygiene.evaluate_pr(
        ["src/freehand/ui.py"],
        "Terminal output:\n```\n$ freehand --version\n```",
        "fix/ui",
    ) == []


def test_desktop_docs_and_package_json_do_not_require_visual_proof():
    assert hygiene.evaluate_pr(["desktop/README.md", "desktop/package.json"], "Updated docs.", "docs/desktop") == []


def test_changelog_edit_reminded_except_on_release_branches():
    notes = hygiene.evaluate_pr(["CHANGELOG.md", "src/freehand/cli.py"], "Small fix.", "fix/cli")
    assert any("CHANGELOG.md" in note for note in notes)
    assert hygiene.evaluate_pr(["CHANGELOG.md"], "Prepare v0.1.3", "release/0.1.3") == []


def test_core_files_trigger_benchmark_and_runtime_reminder():
    notes = hygiene.evaluate_pr(["src/freehand/runtime/providers.py"], "Add timeout.", "fix/timeout")
    assert len(notes) == 1
    assert "Model-facing / runtime core" in notes[0]


def test_pr_hygiene_workflow_checks_out_only_trusted_default_branch():
    workflow = (ROOT / ".github/workflows/pr-hygiene.yml").read_text()
    assert "pull_request_target:" in workflow
    assert "ref: ${{ github.event.repository.default_branch }}" in workflow
    assert "pull_request.head" not in workflow
