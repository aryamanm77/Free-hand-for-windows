## Linked issue

<!-- Fixes #<number>, or note briefly why this small fix does not need a prior issue. -->

## What changed (Before / After)

<!-- Describe in a few short sentences of your own words:
- Before: what happens today?
- After: what changes for the user? -->

## Visual proof (UI / TUI / Web / Desktop / export changes)

<!-- Attach a before/after screenshot, terminal snippet, or short recording. Write "N/A" for backend-only changes. -->

## How you verified it

<!-- Tests you added or ran, plus any manual verification you performed. -->

## AI disclosure & checklist

- [ ] AI disclosure: <!-- write "No AI used" or "AI-assisted (personally tested and verified)" -->
- [ ] `uv run pyflakes src tests .github/scripts` prints nothing and relevant tests pass locally (full suite runs in CI)
- [ ] Left `CHANGELOG.md` untouched (maintainers update it at release time)
- [ ] No change to what the model sees (prompt, tool descriptions, status line, notes), or benchmark evidence attached
- [ ] `src/freehand/runtime/` still uses only the standard library and imports on Python 3.9
