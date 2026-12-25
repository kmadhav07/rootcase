"""The M0-09 memory test must not pass by accident."""

import pytest
from memory_test import run

GIB = 1024**3


def samples(swap, step=30):
    return [{"second": n * step, "swap_mb": value} for n, value in enumerate(swap)]


def facts(**changes):
    good = {
        "samples": samples([500.0] * 31),
        "seconds": 900,
        "containers": {
            "postgres": {"running": True, "oom_killed": False, "restarts": 0},
            "collector": {"running": True, "oom_killed": False, "restarts": 0},
        },
        "killed_in_logs": False,
        "load": {"finished": 9000, "dropped": 0, "failed": 0},
        "expected_requests": 9000,
        "spans": 36000,
    }
    return good | changes


def ready(**changes):
    good = {
        "docker_memory": 2 * GIB,
        "docker_cpus": 4,
        "chrome_running": False,
        "hours_since_restart": 0.5,
        "k6_installed": True,
        "busy_ports": [],
    }
    return good | changes


def test_swap_is_read_in_megabytes():
    text = "total = 13312.00M  used = 12097.44M  free = 1214.56M  (encrypted)"

    assert run.parse_swap(text) == 12097.44


def test_unexpected_swap_text_is_an_error_not_zero():
    with pytest.raises(ValueError, match="swap"):
        run.parse_swap("something else")


def test_docker_swap_is_read_or_reported_as_unknown():
    text = "SwapCached: 0 kB\nSwapTotal:  2097152 kB\nSwapFree:  1994752 kB\n"

    assert run.parse_docker_swap(text) == 100.0
    assert run.parse_docker_swap("") is None


def test_steady_swap_passes():
    assert run.judge(**facts()) == ("pass", [])


@pytest.mark.parametrize(
    ("last", "result"), [(600.0, "pass"), (600.1, "fail"), (100.0, "pass")]
)
def test_swap_may_grow_by_at_most_100_mb(last, result):
    swap = [500.0] * 30 + [last]

    assert run.judge(**facts(samples=samples(swap)))[0] == result


@pytest.mark.parametrize(
    "change",
    [
        {"running": False},
        {"oom_killed": True},
        {"restarts": 1},
    ],
)
def test_a_killed_container_fails(change):
    containers = facts()["containers"]
    containers["postgres"] |= change

    assert run.judge(**facts(containers=containers))[0] == "fail"


def test_a_killed_database_process_fails():
    # PostgreSQL can restart itself, so the container still looks healthy.
    assert run.judge(**facts(killed_in_logs=True))[0] == "fail"


@pytest.mark.parametrize(
    "change",
    [
        {"samples": samples([500.0] * 20)},
        {"samples": samples([500.0] * 16, step=60)},
        {"samples": []},
        {"containers": {}},
        {"load": None},
        {"spans": 0},
        {"spans": 30000},
        {"load": {"finished": 8000, "dropped": 0, "failed": 0}},
        {"load": {"finished": 9000, "dropped": 200, "failed": 0}},
        {"load": {"finished": 9000, "dropped": 0, "failed": 200}},
    ],
    ids=[
        "short",
        "gaps",
        "none",
        "no-stack",
        "no-k6",
        "no-traces",
        "lost-traces",
        "too-few",
        "dropped",
        "failed",
    ],
)
def test_a_weak_test_is_inconclusive_not_a_pass(change):
    result, reasons = run.judge(**facts(**change))

    assert result == "inconclusive"
    assert reasons


def test_failure_is_reported_even_if_the_load_was_weak():
    grown = samples([500.0] * 30 + [900.0])

    assert run.judge(**facts(samples=grown, load=None))[0] == "fail"


def test_prepared_mac_is_accepted():
    assert run.not_ready(**ready()) == []


@pytest.mark.parametrize(
    "change",
    [
        {"docker_memory": 8 * GIB},
        {"docker_memory": 0},
        {"docker_cpus": 8},
        {"chrome_running": True},
        {"hours_since_restart": 900.0},
        {"k6_installed": False},
        {"busy_ports": [8001]},
    ],
)
def test_unprepared_mac_is_refused(change):
    assert len(run.not_ready(**ready(**change))) == 1


def test_docker_reports_slightly_less_than_its_setting():
    assert run.not_ready(**ready(docker_memory=int(1.9 * GIB))) == []


def test_each_run_gets_its_own_folder(tmp_path):
    first = run.new_folder(tmp_path)
    second = run.new_folder(tmp_path)

    assert (first.name, second.name) == ("run-1", "run-2")


def test_swap_used_while_the_stack_starts_counts_too():
    assert run.judge(**facts(), swap_before=300.0)[0] == "fail"
