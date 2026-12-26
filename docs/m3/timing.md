# The shop's timing failures on the Mac

27 December 2026. Five tests have failed now and then in full runs on the Mac, always because something took too long: `test_receipts_hold_all_connections_while_the_database_is_fast`, `test_the_normal_revision_gives_no_504`, and three in `test_development_cases.py` that share one recording.

**Answer: no regression of the shop. The Mac sometimes stands still for about a second. What makes it do so is not proven.**

## Why it is not the code

| Check | Result |
|---|---|
| The shop's code, `compose.yaml` and `collector.yaml` | Not changed since `81e1918`, 26 December |
| Finished GitHub runs since then, each with all these tests | 19 of 19 passed |
| An older commit that had passed everything, run on the busy Mac | Failed in the same way, 1 of 2 |
| The commit that failed, run again without a change | Passed |
| One failed recording, looked at closely | Orders and Payments stood still at the same two moments, and only in steps that use the database |

## What was tried as the cause

A probe without any shop code measured a sleep, a disk write, a read and two kinds of commit, every 25 ms, beside the tests.

| Suspect | Experiment | Result |
|---|---|---|
| The load of our own tests | The same four groups as in the failed run | Not enough: all 167 tests passed, longest commit 115 ms |
| Another program that uses the processor | The same, with three extra busy processes, load 9.5 | Not enough: all 167 passed, longest commit 71 ms |
| PostgreSQL writing everything to disk | Its log at the two moments | No: one checkpoint of 0.02 s, and none |
| Heat | macOS warnings | None recorded |
| Low Power Mode | It is on, also while the tests passed | May make it worse, cannot be the only cause |
| Too little memory | 4.6 of 5.1 GB swap was in use during the failures | **Open.** Not tried on purpose, because it could make the Mac unusable |

Earlier notes said that a busy processor was the likely cause. The second experiment speaks against that.

## Seen by the probe, later the same day

In the next full run, `test_new_customers_arrive_at_a_constant_rate_however_many_try_again` failed: new customers did not arrive evenly. It passed when its file ran alone. This time the probe ran beside the suite:

| 144 seconds after the start | Time lost |
|---|---:|
| A plain `sleep`, without shop, database or Docker | 512 ms |
| A write to the Mac's own disk | 330 ms |
| A read from PostgreSQL | 433 ms |

**So the Mac itself does stand still.** This happened while the group with the failed test was running. That it hit the very second that was uneven is likely and not proven, because the recording had been overwritten. From now on, the recordings, the log and the probe of a failed group are moved to `captures/failed-tests/` on the Mac. They are not committed, and GitHub does not keep them: a raw recording says which fault was used. Why the Mac stands still is still open; 4.9 GB of swap was in use after the run.

At 14 seconds the database alone was slow, up to 909 ms, and no test failed.

The full run after that, at `6f78109`, passed completely: 1,285 of 1,285. The probe saw nothing above 224 ms. One such pair of runs fits the explanation and does not prove it.

## What follows

- **No limit is changed.** They hold on GitHub and, in quiet, on the Mac.
- GitHub decides whether a commit may be merged. A failure there is never explained with this page.
- If such a test fails on the Mac, run its file alone and write down both results. The probe runs beside the full suite now. If it stalls at the same moment, it was the Mac. If it does not, look at the shop.
