# Rules for all four faults (M2-11)

The rules are plain code: no LLM, no network. In M5 they are the method that every LLM has to beat.

**These scores are not a measure of quality.** The rules were built on version 1 of the development cases, by someone who knew the labels. The scores show that the rules do what they say. How good they are is measured in M5, on cases made after the rules are frozen.

## Every try, on version 1 of the cases

Version 1 was replaced, see [results.md](results.md). The rules never read what a release changed, so they could not use its leak.

| Try | Verdict right | Cause right | Trigger right | False alarms on healthy cases | Faults called healthy | Causes claimed without enough evidence |
|---|---:|---:|---:|---:|---:|---:|
| `rules-m1`: unchanged from M1, scored before anything was written | 11 of 20 | 3 of 12 | 3 of 12 | 0 of 4 | 2 of 12 | 0 of 4 |
| `rules-m2-try1`: three new rules, **dropped** | 20 of 20 | 11 of 12 | 11 of 12 | 0 of 4 | 0 of 12 | 0 of 4 |
| `rules-m2`: two mistakes fixed | 20 of 20 | 12 of 12 | 12 of 12 | 0 of 4 | 0 of 12 | 0 of 4 |

All answers and scores are in `answers/development-v1/`. The M1 answers to the practice cases stay as they were in `answers/practice/rules-m1`; the answers of the new rules are beside them, with the same verdicts.

## The same rules on version 2

Nothing was changed for these cases, and nothing after them.

| Rules | Verdict right | Cause right | Trigger right | False alarms on healthy cases | Faults called healthy | Causes claimed without enough evidence |
|---|---:|---:|---:|---:|---:|---:|
| `rules-m1` | 11 of 20 | 3 of 12 | 3 of 12 | 0 of 4 | 3 of 12 | 0 of 4 |
| `rules-m2` | 20 of 20 | 12 of 12 | 12 of 12 | 0 of 4 | 0 of 12 | 0 of 4 |

The answers and scores are in `answers/development/`.

## What each rule needs

Every fact below cites a record. Without one of them the rule does not fire, and the answer names what is missing.

| Rule | The records that show the fault itself |
|---|---|
| `provider_timeout` | A trace where Orders gave up on Payments, and Payments needed longer than Orders waited |
| `slow_query` | A trace where a statement took 500 ms or more **after** its wait for a connection |
| `pool_starvation` | A log that says every connection was taken, and a trace where a connection was kept for 500 ms or more during work that is not the database's |
| `validation_regression` | A log where a rule of Orders refused a checkout |

All four also need a deployment of the right service before the first sign, a window before it without trouble, and trouble within 30 seconds after it. This part is written once and shared.

A slow query and a kept connection both end in the same `PoolTimeout`. What tells them apart is where the time goes: into the statement, or into other work while the connection is held.

## What was wrong on the way

1. **Refused customers looked healthy.** M1's rules counted only statuses of 500 and above, so two of the three cases with refused checkouts were called healthy. Refusals now count as trouble. Declined cards still do not.
2. **A request was taken for work inside its own first step** (try 1). Both began in the same rounded millisecond, so a slow query was also called pool starvation. Work inside a step must now be shorter than the step.
3. **A step that never got a connection was said to have kept one** (try 1). Such steps no longer count.
4. **A check was removed:** one refused customer before the release blocked the right diagnosis.
5. **A release after the first failure counted as evidence against.** The cause cannot come later than its effect, so it no longer does.

## The one new number

`LONG_WORK_MS = 500` was chosen when the development cases were already known, so its result was not a surprise. In these cases healthy steps need at most 66 ms, and faulty ones at least 1,043 ms. With 100, 250 or 1,000 ms the scores are the same. With 1,100 ms three causes are lost. In version 2, healthy steps need at most 90 ms and faulty ones at least 1,026 ms.

## Limits

- The faults are simulated waits of one to two seconds. A real slow query of 300 ms would not be found.
- The rules know four causes and only deployments as triggers. Anything else becomes `insufficient_evidence`.
- They name the release, not which of its changed settings is to blame.
- On version 1, they cite 95 of the 144 records that the labels name as proof. Of the other 49, 45 are more logs or traces of a kind they look for, because they cite only the first one, and 4 are windows of request metrics.
- If two rules fire, both causes are listed in a fixed order, not by strength.
