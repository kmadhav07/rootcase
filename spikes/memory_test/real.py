"""The memory test of M0-09 again, with the real shop: a capture of 15 minutes.

PYTHONPATH=spikes uv run python -m memory_test.real --check
PYTHONPATH=spikes uv run python -m memory_test.real

The limits and the judge are the ones of M0, in run.py.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from memory_test import run
from rootcase.seal import Rejected, seal
from rootcase.telemetry import read_records

ROOT = Path(__file__).parents[2]
RESULTS = ROOT / "docs" / "m1" / "memory-test"


def load_of(facts: dict) -> dict:
    """What run.judge wants to know, from a capture.json."""
    load = facts["load"]
    return {
        "finished": load["finished"] + load["open_at_cutoff"],
        "dropped": load["dropped"] + load["not_sent"],
        "failed": sum(
            count
            for status, count in load["statuses"].items()
            if status not in ("201", "402")  # Paid, or declined by the card.
        ),
    }


def worst_states(seen: list[dict]) -> dict:
    """The capture removes its containers, so look all the time, not only at the end."""
    return {
        name: {
            "running": all(name in now and now[name]["running"] for now in seen),
            "oom_killed": any(now[name]["oom_killed"] for now in seen if name in now),
            "restarts": max(now[name]["restarts"] for now in seen if name in now),
        }
        for name in sorted({name for now in seen for name in now})
    }


def measure(folder: Path, seconds: int) -> dict:
    before, samples, states, killed = run.swap_mb(), [], [], False
    command = [sys.executable, "-u", "-m", "shop.capture", "--seconds", str(seconds)]
    command += ["--at", str(seconds / 2)]  # For the harmless deployments.
    capture = subprocess.Popen(
        [*command, "--folder", str(ROOT / "captures")],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        first = capture.stdout.readline()
        if not first.startswith("starting "):
            raise RuntimeError("the capture did not start")
        shop = first.split()[-1]
        run.COMPOSE = [
            "docker",
            "compose",
            "-f",
            str(ROOT / "compose.yaml"),
            "-p",
            shop,
        ]
        if not capture.stdout.readline().startswith("sending"):
            raise RuntimeError("the shop did not start")
        started = time.monotonic()
        with (folder / "samples.jsonl").open("w") as file:
            for second in range(0, seconds + 1, run.EVERY):
                time.sleep(max(0.0, started + second - time.monotonic()))
                now = time.monotonic() - started
                if second < seconds:
                    samples.append(run.sample(now, {}))
                    states.append(run.container_states())
                    logs = run.output(*run.COMPOSE, "logs", "--no-color", "postgres")
                    killed = killed or "terminated by signal 9" in logs
                else:  # The capture may be removing its containers by now.
                    samples.append({"second": round(now, 1), "swap_mb": run.swap_mb()})
                file.write(json.dumps(samples[-1]) + "\n")
                file.flush()
                print(f"{samples[-1]['second']:>6} s  swap {samples[-1]['swap_mb']} MB")
        last = capture.stdout.read().strip().splitlines()
        if capture.wait(timeout=120) or not last:
            raise RuntimeError("the capture failed")
    finally:
        if capture.poll() is None:
            capture.terminate()  # It removes its own containers.
            capture.wait(timeout=120)

    captured = Path(last[-1].removeprefix("captured "))
    facts = json.loads((captured / "capture.json").read_text())
    records = read_records((captured / "telemetry.jsonl").read_bytes())
    with tempfile.TemporaryDirectory() as cases:
        try:
            seal(captured, Path(cases))
            rejected = None
        except Rejected as error:
            rejected = str(error)
    return {
        "judged": {
            "samples": samples,
            "seconds": seconds,
            "containers": worst_states(states),
            "killed_in_logs": killed,
            "load": load_of(facts),
            "expected_requests": seconds * run.RATE,
            "spans": sum(record.kind == "span" for record in records),
            "swap_before": before,
        },
        "capture": captured.name,
        "rejected": rejected,
        "highest_memory_mb": facts["highest_memory_mb"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="only check the Mac")
    parser.add_argument("--rehearsal", type=Path, help="one minute, saved here instead")
    options = parser.parse_args()

    state = run.mac_state()
    problems = run.not_ready(**state)
    print("\n".join(f"not ready: {problem}" for problem in problems) or "Mac is ready")
    if options.check or (problems and not options.rehearsal):
        return int(bool(problems))

    folder = run.new_folder(options.rehearsal or RESULTS)
    awake = subprocess.Popen(["caffeinate", "-i"])  # The Mac must not sleep.
    try:
        facts = measure(folder, 60 if options.rehearsal else 900)
    finally:
        awake.terminate()
    judged = facts.pop("judged")
    result, reasons = run.judge(**judged)
    if facts["rejected"]:
        result = "fail" if result == "fail" else "inconclusive"
        reasons = [*reasons, f"the capture was rejected: {facts['rejected']}"]
    samples = judged.pop("samples")
    report = {
        "date": datetime.now(UTC).date().isoformat(),
        "result": result,
        "reasons": reasons,
        "swap_first_mb": samples[0]["swap_mb"],
        "swap_last_mb": samples[-1]["swap_mb"],
        "swap_highest_mb": max(item["swap_mb"] for item in samples),
        "mac": state,
        **judged,
        **facts,
    }
    (folder / "result.json").write_text(json.dumps(report, indent=1) + "\n")
    print(f"{result}: {reasons or 'all limits kept'}. Saved in {folder}")
    return int(result != "pass")


if __name__ == "__main__":
    sys.exit(main())
