"""Run the stack under steady load and record memory. See PLAN.md sections 7 and 8.

uv run --group memory-test python spikes/memory_test/run.py
"""

import argparse
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).parent
RESULTS = HERE.parents[1] / "docs" / "m0" / "memory-test"
COMPOSE = ["docker", "compose", "-f", str(HERE / "compose.yaml")]
PORTS = {"postgres": 55432, "collector": 4318, "orders": 8001, "payments": 8002}
GIB = 1024**3
EVERY = 30  # Seconds between samples.
RATE = 10  # Checkouts a second. PLAN.md needs at least 100 in 30 seconds.
MAX_GROWTH_MB = 100
SPANS = 4  # Per checkout: three in orders, one in payments.
MAX_LOST = 0.01  # Share of requests that may be missing, dropped or failed.


def output(*command):
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def parse_swap(text):
    found = re.search(r"used = ([\d.]+)M", text)
    if not found:
        raise ValueError(f"cannot read swap from {text!r}")
    return float(found[1])


def parse_docker_swap(text):
    """Swap used inside Docker's own machine. The Mac's swap figure leaves it out."""
    sizes = dict(re.findall(r"(SwapTotal|SwapFree):\s+(\d+) kB", text))
    if len(sizes) != 2:
        return None
    return round((int(sizes["SwapTotal"]) - int(sizes["SwapFree"])) / 1024, 1)


def not_ready(
    docker_memory,
    docker_cpus,
    chrome_running,
    hours_since_restart,
    k6_installed,
    busy_ports,
):
    """Return what must be fixed before the test means anything."""
    problems = []
    if not docker_memory:
        problems.append("Docker is not running")
    elif not 1.7 * GIB <= docker_memory <= 2.1 * GIB:
        problems.append(f"Docker has {docker_memory / GIB:.1f} GB, set it to 2 GB")
    if docker_cpus != 4 and docker_memory:
        problems.append(f"Docker has {docker_cpus} CPUs, set it to 4")
    if chrome_running:
        problems.append("Chrome is running, close it")
    if hours_since_restart > 3:
        problems.append(
            f"last restart was {hours_since_restart:.0f} hours ago, restart"
        )
    if not k6_installed:
        problems.append("k6 is not installed")
    if busy_ports:
        problems.append(f"ports already in use: {busy_ports}")
    return problems


def judge(
    samples,
    seconds,
    containers,
    killed_in_logs,
    load,
    expected_requests,
    spans,
    swap_before=None,
):
    """Return (result, reasons). A test that did not really load the Mac cannot pass."""
    failures, doubts = [], []
    if samples:
        start = samples[0]["swap_mb"] if swap_before is None else swap_before
        growth = samples[-1]["swap_mb"] - start
        if growth > MAX_GROWTH_MB:
            failures.append(f"swap grew by {growth:.0f} MB")
    times = [sample["second"] for sample in samples]
    gaps = [later - earlier for earlier, later in pairwise(times)]
    if not times or times[-1] < seconds or max(gaps, default=0) > EVERY * 1.5:
        doubts.append("swap samples are missing")

    for name, state in containers.items():
        if state["oom_killed"] or not state["running"] or state["restarts"]:
            failures.append(f"{name} was killed or restarted")
    if killed_in_logs:
        failures.append("a database process was killed")
    if set(containers) != {"postgres", "collector"}:
        doubts.append("container states are missing")

    allowed = expected_requests * MAX_LOST
    if load is None:
        doubts.append("k6 gave no result")
    elif (
        expected_requests - load["finished"] > allowed
        or load["dropped"] > allowed
        or load["failed"] > allowed
    ):
        doubts.append(f"load was not steady: {load}")
    if spans < expected_requests * SPANS * (1 - MAX_LOST):
        doubts.append(f"the collector saved only {spans} spans")
    if failures:
        return "fail", failures + doubts
    return ("inconclusive", doubts) if doubts else ("pass", [])


def new_folder(parent):
    """Every run is kept, so a bad one cannot be replaced quietly."""
    number = 1
    while (parent / f"run-{number}").exists():
        number += 1
    folder = parent / f"run-{number}"
    folder.mkdir(parents=True)
    return folder


def mac_state():
    docker = json.loads(output("docker", "info", "--format", "{{json .}}") or "{}")
    boot = int(re.search(r"sec = (\d+)", output("sysctl", "-n", "kern.boottime"))[1])
    busy = []
    for port in PORTS.values():
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                busy.append(port)
    return {
        "docker_memory": docker.get("MemTotal", 0),
        "docker_cpus": docker.get("NCPU", 0),
        "chrome_running": bool(output("pgrep", "-x", "Google Chrome")),
        "hours_since_restart": round((time.time() - boot) / 3600, 1),
        "k6_installed": shutil.which("k6") is not None,
        "busy_ports": busy,
    }


def swap_mb():
    return parse_swap(output("sysctl", "-n", "vm.swapusage"))


def sample(second, processes):
    record = {"second": round(second, 1), "swap_mb": swap_mb()}
    free = re.search(r"(\d+)%", output("memory_pressure", "-Q"))
    record["free_percent"] = int(free[1]) if free else None
    # 1 is normal, 2 is warning, 4 is critical.
    level = output("sysctl", "-n", "kern.memorystatus_vm_pressure_level")
    record["pressure_level"] = int(level) if level else None
    record["processes"] = {}
    for name, process in processes.items():
        rss, cpu = (
            output("ps", "-o", "rss=,%cpu=", "-p", str(process.pid)) or "0 0"
        ).split()
        record["processes"][name] = {
            "memory_mb": round(int(rss) / 1024, 1),
            "cpu_percent": float(cpu),
        }
    docker = [
        int(line.split(None, 1)[0])
        for line in output("ps", "-axo", "rss=,command=").splitlines()
        if "Docker.app" in line or "com.apple.Virtualization.VirtualMachine" in line
    ]
    record["docker_on_mac_mb"] = round(sum(docker) / 1024, 1)
    record["docker_swap_mb"] = parse_docker_swap(
        output(*COMPOSE, "exec", "-T", "postgres", "cat", "/proc/meminfo")
    )
    record["containers"] = {
        item["Name"]: {"memory": item["MemUsage"], "cpu": item["CPUPerc"]}
        for item in map(
            json.loads,
            output(
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{json .}}",
                *container_ids().values(),
            ).splitlines(),
        )
    }
    return record


def container_ids():
    found = {
        name: output(*COMPOSE, "ps", "-aq", name) for name in ("postgres", "collector")
    }
    return {name: identity for name, identity in found.items() if identity}


def container_states():
    states = {}
    for name, identity in container_ids().items():
        details = json.loads(output("docker", "inspect", identity))[0]
        states[name] = {
            "running": details["State"]["Running"],
            "oom_killed": details["State"]["OOMKilled"],
            "restarts": details["RestartCount"],
        }
    return states


def saved_spans(folder):
    """Count the spans the collector wrote, to prove that it really worked."""
    copy = folder / "traces.tmp"
    output(*COMPOSE, "cp", "collector:/capture/traces.jsonl", str(copy))
    if not copy.exists():
        return 0
    with copy.open(encoding="utf-8") as file:
        count = sum(line.count('"spanId"') for line in file)
    copy.unlink()
    return count


def wait_for(url, seconds=60):
    for _ in range(seconds * 2):
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"{url} did not start")


def start_service(name, folder):
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        f"services:{name}",
        "--app-dir",
        str(HERE),
    ]
    command += ["--port", str(PORTS[name]), "--no-access-log"]
    with (folder / f"{name}.log").open("w") as log:
        return subprocess.Popen(command, stdout=log, stderr=log)


def start_load(folder, seconds):
    command = ["k6", "run", "--quiet", "--no-usage-report"]
    for name, value in (
        ("RATE", RATE),
        ("SECONDS", seconds),
        ("SUMMARY", folder / "load.json"),
    ):
        command += ["-e", f"{name}={value}"]
    with (folder / "k6.log").open("w") as log:
        return subprocess.Popen(
            [*command, str(HERE / "load.js")], stdout=log, stderr=log
        )


def measure(folder, seconds):
    """Start everything, sample until the end, and always clean up."""
    processes, samples = {}, []
    started = time.monotonic()
    before = swap_mb()
    try:
        subprocess.run([*COMPOSE, "up", "-d", "--wait"], check=True)
        processes["payments"] = start_service("payments", folder)
        processes["orders"] = start_service("orders", folder)
        for name in ("payments", "orders"):
            wait_for(f"http://127.0.0.1:{PORTS[name]}/health")
        started = time.monotonic()
        processes["k6"] = start_load(folder, seconds)
        with (folder / "samples.jsonl").open("w") as file:
            for number in range(seconds // EVERY + 1):
                time.sleep(max(0.0, started + number * EVERY - time.monotonic()))
                samples.append(sample(time.monotonic() - started, processes))
                file.write(json.dumps(samples[-1]) + "\n")
                file.flush()
                print(f"{samples[-1]['second']:>6} s  swap {samples[-1]['swap_mb']} MB")
        processes["k6"].wait(timeout=60)
        time.sleep(6)  # The services send their last spans within five seconds.
        spans = saved_spans(folder)
        containers = container_states()
        logs = output(*COMPOSE, "logs", "--no-color", "postgres")
    finally:
        for process in processes.values():
            process.terminate()
        # Removes only this project's containers and its own volume.
        subprocess.run([*COMPOSE, "down", "-v"], check=False)
    summary = folder / "load.json"
    load = json.loads(summary.read_text()) if summary.exists() else None
    return {
        "samples": samples,
        "seconds": seconds,
        "containers": containers,
        "killed_in_logs": "terminated by signal 9" in logs,
        "load": load,
        "expected_requests": seconds * RATE,
        "spans": spans,
        "swap_before": before,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="only check the Mac")
    parser.add_argument("--rehearsal", type=Path, help="one minute, saved here instead")
    arguments = parser.parse_args()

    state = mac_state()
    problems = not_ready(**state)
    print("\n".join(f"not ready: {problem}" for problem in problems) or "Mac is ready")
    if arguments.check or (problems and not arguments.rehearsal):
        return int(bool(problems))

    folder = new_folder(arguments.rehearsal or RESULTS)
    awake = subprocess.Popen(["caffeinate", "-i"])  # The Mac must not sleep.
    try:
        facts = measure(folder, 60 if arguments.rehearsal else 900)
    finally:
        awake.terminate()
    result, reasons = judge(**facts)
    samples = facts.pop("samples")
    report = {
        "date": datetime.now(UTC).date().isoformat(),
        "result": result,
        "reasons": reasons,
        "swap_first_mb": samples[0]["swap_mb"],
        "swap_last_mb": samples[-1]["swap_mb"],
        "swap_highest_mb": max(item["swap_mb"] for item in samples),
        "mac": state,
        **facts,
    }
    (folder / "result.json").write_text(json.dumps(report, indent=1) + "\n")
    print(f"{result}: {reasons or 'all limits kept'}. Saved in {folder}")
    return int(result != "pass")


if __name__ == "__main__":
    sys.exit(main())
