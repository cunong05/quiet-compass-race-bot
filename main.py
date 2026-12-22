"""Sandbox entrypoint: copy PREDICTED.json to /output/PREDICTED.json.

The grading sandbox has no network and no secrets. Live trading runs on
the entrant's own machine via bot.py; this file only delivers the bind
receipt exactly as committed.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    source = bot_dir / "PREDICTED.json"
    target = output_dir / "PREDICTED.json"
    if not source.is_file():
        print(f"PREDICTED.json missing in {bot_dir}", file=sys.stderr)
        return 1
    try:
        shutil.copyfile(source, target)
    except OSError as exc:
        print(f"could not copy PREDICTED.json: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
