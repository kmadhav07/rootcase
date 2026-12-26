"""What the README tells a stranger to type must work."""

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

from shop_tools import ROOT

from shop.orders import Checkout


def test_the_example_checkout_is_accepted():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    [command] = re.findall(r"^curl .*$", readme, re.MULTILINE)
    words = shlex.split(command)

    checkout = Checkout.model_validate(json.loads(words[words.index("-d") + 1]))

    assert checkout.card == "test_ok"
    assert words[1].endswith("/checkout")


def test_every_command_that_scores_or_replays_works():
    """They need no key, no Docker and no network, and every path in them exists."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    commands = [
        shlex.split(line)
        for line in readme.splitlines()
        if line.startswith("uv run --no-default-groups")
    ]
    assert len(commands) == 3

    for command in commands:
        program = Path(sys.executable).with_name(command[3])
        done = subprocess.run(
            [program, *command[4:]],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            env={},
        )
        assert done.returncode == 0, done.stderr
        assert done.stdout


def test_the_folders_that_it_names_exist():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    named = re.findall(
        r"`((?:cases|labels|answers|src|docs|tests|spikes)[\w/-]*)`", readme
    )

    assert len(named) > 8
    assert [name for name in named if not (ROOT / name).exists()] == []
