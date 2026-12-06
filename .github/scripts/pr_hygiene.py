"""Non-blocking pull request hygiene reminders (runs on trusted default-branch code only)."""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import PurePosixPath

MARKER = "<!-- freehand-pr-hygiene -->"
VISUAL_FILES = {"src/freehand/tui.py", "src/freehand/ui.py", "src/freehand/export.py"}
VISUAL_PREFIXES = ("src/freehand/web/", "desktop/")
VISUAL_DOC_SUFFIXES = {".md", ".txt", ".json"}
CORE_FILES = {"src/freehand/prompt.md", "src/freehand/integrations/harbor.py"}
VISUAL_EVIDENCE_RE = re.compile(
    r"!\[|<img\b|user-attachments/assets/|\.(?:png|jpe?g|gif|webp|mp4|mov|webm)\b|```",
    re.IGNORECASE,
)


def is_visual_file(path: str) -> bool:
    if path in VISUAL_FILES:
        return True
    if any(path.startswith(prefix) for prefix in VISUAL_PREFIXES):
        return PurePosixPath(path).suffix.lower() not in VISUAL_DOC_SUFFIXES
    return False


def is_core_file(path: str) -> bool:
    return path in CORE_FILES or path.startswith("src/freehand/runtime/")


def has_visual_evidence(body: str) -> bool:
    return bool(VISUAL_EVIDENCE_RE.search(body or ""))


def evaluate_pr(changed_files: list[str], body: str, head_ref: str) -> list[str]:
    notes: list[str] = []
    visual = [path for path in changed_files if is_visual_file(path)]
    if visual and not has_visual_evidence(body):
        notes.append(
            "**Visual proof:** This PR changes UI/TUI/Web/Desktop or export files "
            f"(`{', '.join(visual[:4])}`{' ...' if len(visual) > 4 else ''}). "
            "Please add a brief before/after screenshot, terminal snippet, or short recording in the PR description."
        )
    if "CHANGELOG.md" in changed_files and not head_ref.startswith("release/"):
        notes.append(
            "**CHANGELOG.md:** Ordinary PRs should leave `CHANGELOG.md` untouched to avoid merge conflicts; "
            "maintainers update it at release time."
        )
    core = [path for path in changed_files if is_core_file(path)]
    if core:
        notes.append(
            "**Model-facing / runtime core:** This PR touches benchmark-sensitive or Python 3.9 stdlib runtime files "
            f"(`{', '.join(core[:4])}`{' ...' if len(core) > 4 else ''}). "
            "Please make sure Python 3.9 stdlib imports still pass and attach benchmark evidence if model-visible "
            "behaviour changed."
        )
    return notes


def render_comment(notes: list[str]) -> str:
    if not notes:
        return f"{MARKER}\nPR hygiene checks look good — thank you!\n"
    bullets = "\n".join(f"- {note}" for note in notes)
    return (
        f"{MARKER}\n"
        "Thanks for the pull request! A few friendly reminders based on the files changed:\n\n"
        f"{bullets}\n\n"
        "*(This comment updates automatically when you edit the PR description or push new commits.)*\n"
    )


def github_api(url: str, token: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "freehand-pr-hygiene",
            "X-GitHub-Api-Version": "2022-11-28",
            **({"Content-Type": "application/json"} if data is not None else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def list_paginated(url: str, token: str) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        sep = "&" if "?" in url else "?"
        batch = github_api(f"{url}{sep}per_page=100&page={page}", token)
        if not batch:
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items


def sync_comment(repo: str, pr_number: int, token: str, api_base: str = "https://api.github.com") -> str:
    pr = github_api(f"{api_base}/repos/{repo}/pulls/{pr_number}", token)
    files = [item["filename"] for item in list_paginated(f"{api_base}/repos/{repo}/pulls/{pr_number}/files", token)]
    notes = evaluate_pr(files, pr.get("body") or "", (pr.get("head") or {}).get("ref") or "")
    comments = list_paginated(f"{api_base}/repos/{repo}/issues/{pr_number}/comments", token)
    existing = next((c for c in comments if MARKER in (c.get("body") or "")), None)

    if not notes and existing is None:
        return "noop"
    body = render_comment(notes)
    if existing is not None:
        if (existing.get("body") or "").strip() == body.strip():
            return "unchanged"
        github_api(f"{api_base}/repos/{repo}/issues/comments/{existing['id']}", token, "PATCH", {"body": body})
        return "updated"
    github_api(f"{api_base}/repos/{repo}/issues/{pr_number}/comments", token, "POST", {"body": body})
    return "created"


def main() -> None:
    event_path = os.environ["GITHUB_EVENT_PATH"]
    with open(event_path, encoding="utf-8") as handle:
        event = json.load(handle)
    pr = event.get("pull_request")
    if not pr:
        return
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    api_base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    action = sync_comment(repo, int(pr["number"]), token, api_base)
    print(f"pr-hygiene: {action}")


if __name__ == "__main__":
    main()
