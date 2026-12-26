"""Capture an incident whose cause is a bug in the code of Orders, not a setting.

uv run python -m evals.incident fresh_payment_id

The bug is a patch in evals/bugs. It is applied to a copy, which replaces Orders in a
running shop. The normal shop never contains it.
"""

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from shop.capture import Step, run

BUGS = Path(__file__).with_name("bugs")
SOURCE = Path(__file__).parents[1]


def patched_shop(bug: str, folder: Path, source: Path = SOURCE) -> Path:
    """Copy the shop into this folder, apply the patch and return the folder."""
    ignored = shutil.ignore_patterns("__pycache__")
    shutil.copytree(source / "shop", folder / "shop", ignore=ignored)
    # Strict: a patch that no longer fits the code is an error, not a guess.
    subprocess.run(
        ["git", "apply", str(BUGS / bug / "change.patch")],
        cwd=folder,
        check=True,
        capture_output=True,
    )
    return folder


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.incident")
    parser.add_argument("bug", choices=sorted(path.name for path in BUGS.iterdir()))
    parser.add_argument("--seconds", type=int, default=120, help="from start to cutoff")
    parser.add_argument("--rate", type=int, default=10, help="checkouts a second")
    parser.add_argument("--release-at", type=float, default=35, help="seconds")
    parser.add_argument("--slow-at", type=float, default=65, help="seconds")
    parser.add_argument("--folder", type=Path, default=Path("captures"))
    options = parser.parse_args()
    if not 0 < options.release_at < options.slow_at < options.seconds:
        parser.error("first the release, then slow payments, then the end")

    with tempfile.TemporaryDirectory() as folder:
        code = patched_shop(options.bug, Path(folder))
        steps = [
            Step(options.release_at / 3, "orders", "ord-r2"),
            Step(options.release_at * 2 / 3, "payments", "pay-r2"),
            Step(options.release_at, "orders", "ord-r6", code),
            Step(options.slow_at, "payments", "pay-r3"),
        ]
        return run(options.folder, options.seconds, options.rate, steps)


if __name__ == "__main__":
    sys.exit(main())
