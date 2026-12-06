"""Update the bundled models.dev snapshot; never run as part of a build.

    uv run python scripts/model-metadata.py
    uv run python scripts/model-metadata.py --source /path/to/api.json

The same input produces the same output. Licensing: THIRD_PARTY_NOTICES.md, section 1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from freehand import modelmetadata  # noqa: E402

URL = "https://models.dev/api.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Use a downloaded catalog instead of the network")
    parser.add_argument("--output", type=Path, default=ROOT / "src/freehand/model-metadata.json")
    args = parser.parse_args()
    if args.source:
        raw = args.source.read_bytes()
    else:
        request = urllib.request.Request(URL, headers={"User-Agent": "freehand-model-metadata"})
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
    catalog = json.loads(raw)
    if not isinstance(catalog, dict) or not (models := modelmetadata.build(catalog)):
        raise SystemExit("No model metadata found; the bundled snapshot was not changed.")
    output = {"source": URL, "sha256": hashlib.sha256(raw).hexdigest(), "models": models,
              "efforts": modelmetadata.build_efforts(catalog)}
    args.output.write_text(json.dumps(output, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"{args.output}: {len(models)} models, {args.output.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
