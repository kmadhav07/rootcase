"""M1-12: the same memory test with the real shop. The limits are those of M0-09."""

from memory_test import real, run


def capture_facts(**changes):
    load = {
        "finished": 8995,
        "open_at_cutoff": 5,
        "dropped": 0,
        "not_sent": 0,
        "statuses": {"201": 8635, "402": 360},
    }
    return {"load": load | changes}


def test_the_load_is_read_from_the_capture():
    assert real.load_of(capture_facts()) == {
        "finished": 9000,
        "dropped": 0,
        "failed": 0,
    }


def test_checkouts_that_were_not_sent_or_failed_are_not_hidden():
    statuses = {"201": 8000, "402": 360, "504": 600, "0": 35}

    load = real.load_of(capture_facts(dropped=100, not_sent=50, statuses=statuses))

    assert load == {"finished": 9000, "dropped": 150, "failed": 635}


def test_one_bad_moment_of_a_container_is_remembered():
    good = {"running": True, "oom_killed": False, "restarts": 0}
    seen = [
        {"postgres": good, "collector": good},
        {"postgres": good | {"restarts": 1}, "collector": good},
        {"postgres": good, "collector": good | {"oom_killed": True}},
        {"postgres": good, "collector": good},
    ]

    worst = real.worst_states(seen)

    assert worst["postgres"] == good | {"restarts": 1}
    assert worst["collector"] == good | {"oom_killed": True}


def test_a_container_that_was_missing_once_was_not_running():
    good = {"running": True, "oom_killed": False, "restarts": 0}

    worst = real.worst_states(
        [{"postgres": good, "collector": good}, {"postgres": good}]
    )

    assert worst["collector"]["running"] is False


def test_the_limits_are_the_ones_from_m0():
    assert (run.MAX_GROWTH_MB, run.MAX_LOST, run.RATE, run.EVERY) == (100, 0.01, 10, 30)
