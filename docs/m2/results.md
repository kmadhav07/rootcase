# M2-13: the whole milestone, checked

26 December 2026. MacBook Air M1, 8 GB.

**If you still want to investigate cases yourself: this page names no answer beside a case ID, but `labels/` and the `scores.txt` files do.**

**Result: every acceptance criterion of M2 is met on this Mac.** Six orders near a limit stay unresolved, the token figures are provisional, and one recording test fails when the Mac is busy (see "The timing failure"). GitHub Actions runs every test again on the pull request.

## The label leak, and the second set of cases

An independent reviewer found that the first 20 development cases gave their answers away without any evidence. The generator put the fault on top of the usual number of changes, and only cases with a known fault got a fourth release.

| Sign, without reading a log, trace or metric | Version 1 | Version 2 |
|---|---|---|
| "Four releases, or one with five changes" means a known fault | right in 20 of 20 | does not occur |
| The release with five changes is the faulty one | 10 of 10 | does not occur |
| Best sign found by `evals.leaks` for "is it a known fault?" | separates 1.00 of 1; chance does as well in 0.3% of shuffles | 0.62; chance does as well in 75% |
| Best sign for "which release is to blame?" | 0.83; chance 0.1% | 0.42; chance 88% |

What was done:

1. The new generator draws the number, the time and the size of the releases first, in the same way for every kind of case. Then one release gets the fault or a harmless value.
2. `evals.leaks` looks at numbers, sizes, times, revision and build numbers and the harmless settings. It tries every range of each and compares the best one with 1,000 shuffles of the answers. It asks for the three verdicts, the four faults and the release to blame. Tests make sure that it finds the leak of version 1 and three planted ones.
3. It runs on the plan, on 2,000 plans from other seeds, and on the finished cases. Its first run on 2,000 plans found a mistake in the new generator: healthy cases always had two releases and unclear ones three. That was fixed before anything was recorded.
4. Seed 2 was refused: by accident, the length of its cases told something (chance 1%). Seed 3 is the first that passes. The plan was committed (`a8b9264`) before the first recording.

Version 1 is kept with its cases, labels, investigations and answers in folders that end in `-v1`. Results of the two versions are never added up.

## Harmed orders

| | Version 1 | Version 2 |
|---|---:|---:|
| Recordings made / rejected | 21 / 1 | 20 / 0 |
| Orders compared with the ledger and k6 | 29,542 | 29,167 |
| Differences | 0 | 0 |
| **Orders on the harmed lists** | **4,225** | **4,421** |
| Confirmed by the ledger and k6 | 4,152 | 4,334 |
| On the list, but within 0.5 s of a limit | 73 | 87 |
| Not on the list, but within 0.5 s of a limit | 145 | 150 |

M2-10 reported "4,152 orders in all" and did not mention the other 73. That was incomplete.

**Orders near a limit.** k6, the services and the database each write down their own time, so nobody can say for certain on which side of a limit something happened that is within 0.5 s of the cutoff or the 30-second deadline. The check does not count these orders as compared. It only makes sure that the list fits one of the two sides, with the right amount and currency. All 237 of version 2 are in [boundary-orders.csv](boundary-orders.csv). The clocks were at most 4 ms apart, so this can be looked at more closely:

| Not counted as compared if closer than | Orders | Of these on a list | Differences |
|---|---:|---:|---:|
| 500 ms, the rule of the tests | 237 | 87 | 0 |
| 100 ms | 78 | 21 | 0 |
| 10 ms | 6 | 2 | 0 |
| every order is compared exactly | 0 | 0 | 0 |

**What is verified and what is not, in version 2:**

| Orders | Status |
|---:|---|
| 29,167 | **Verified** under the rule of the tests: compared one by one with the ledger and k6, no difference |
| 207 | **Only partly verified by the tests:** the list fits one side of the limit. Compared exactly with a limit of 10 ms, there is no difference. The clocks support this, but it is not part of the acceptance check |
| 6 | **Not verified.** Two are on a harmed list and four are not |
| 24 | Saved after the cutoff when nothing is left out, so at the cutoff they were no orders yet |

**The six unresolved orders.** The two events are so close that the clocks cannot say which came first. A negative number means that the first event came before the limit.

| Case | Order | On the list as | Which two events | Apart |
|---|---|---|---|---:|
| `171345-c950e8` | `d4ed6805-ac6a-4c2c-a3bf-c0673177a425` | not listed | answer, cutoff | 0 ms |
| `172759-3b09bb` | `3e9147c9-abce-4d80-883a-4244cbb5cfc8` | not listed | answer, cutoff | 1 ms |
| `172847-2a9e0b` | `0cba1127-f867-47e6-a164-fdd28e834f19` | charged_but_unconfirmed | deadline, cutoff | -7 ms |
| `173656-8cad6a` | `f93f805c-6dbf-4ef3-80c9-5177b11f642e` | in_progress | charge, cutoff | 5 ms |
| `173656-8cad6a` | `f79fa1a4-4fc0-4a7f-bcce-a3cdf1531fec` | not listed | charge, cutoff | 3 ms |
| `173656-8cad6a` | `e5c543fc-d595-40c8-9a40-a02cc8310379` | not listed | order saved, cutoff | -8 ms |

With their times as written, the counter and the ledger agree on these six too. That is no proof. In version 1, leaving nothing out gives 4,225 of 4,225 orders; one case then counts one request without an order that k6 places after the cutoff.

| Case of version 2 | On the list | Confirmed | Near a limit, on the list | Near a limit, not on it | Unresolved |
|---|---:|---:|---:|---:|---:|
| `171345-c950e8` | 0 | 0 | 0 | 5 | 1 |
| `171345-fee057` | 707 | 685 | 22 | 15 | 0 |
| `171644-ca7a64` | 581 | 567 | 14 | 12 | 0 |
| `171654-d1d266` | 204 | 203 | 1 | 0 | 0 |
| `172000-2433fc` | 0 | 0 | 0 | 17 | 0 |
| `172000-75aecc` | 365 | 354 | 11 | 12 | 0 |
| `172218-e71644` | 0 | 0 | 0 | 5 | 0 |
| `172303-46571b` | 335 | 326 | 9 | 12 | 0 |
| `172452-a88cfe` | 0 | 0 | 0 | 5 | 0 |
| `172527-a8ea32` | 0 | 0 | 0 | 4 | 0 |
| `172759-3b09bb` | 0 | 0 | 0 | 5 | 1 |
| `172847-2a9e0b` | 131 | 125 | 6 | 0 | 1 |
| `173042-49c682` | 0 | 0 | 0 | 4 | 0 |
| `173130-34caf6` | 0 | 0 | 0 | 5 | 0 |
| `173354-46507d` | 145 | 143 | 2 | 1 | 0 |
| `173459-3a4270` | 151 | 149 | 2 | 3 | 0 |
| `173656-8cad6a` | 389 | 382 | 7 | 16 | 3 |
| `173833-85d2e4` | 0 | 0 | 0 | 4 | 0 |
| `173929-c46037` | 692 | 687 | 5 | 10 | 0 |
| `174105-97e233` | 721 | 713 | 8 | 15 | 0 |
| **All** | **4,421** | **4,334** | **87** | **150** | **6** |

A list with 0 orders does not mean that nothing was wrong. Customers who were refused before an order was saved are counted as requests, not as orders.

**The demo incident.** `tests/test_demo_incident.py` makes it anew each time: the orders that were really charged twice are exactly those listed as `needs_reconciliation`, and the check finds no difference.

## Deliberate counting mistakes

Planted one at a time in a throwaway copy of the counter, then two recordings were counted again.

| Mistake | Differences found | |
|---|---:|---|
| None | 0 and 0 | |
| Only the last attempt of an order counts | 301 and 239 | Caught |
| In progress called stuck | 15 and 82 | Caught |
| Charged but unconfirmed called completed | 0 and 80 | Caught |
| Declined called failed | 54 and 49 | Caught |
| The last harmed order is lost | 0 and 0 | Not caught there: this order was within 0.5 s of the cutoff. Of orders further away, 33 of 33 losses were noticed |
| The 30-second deadline is ignored | 0 and 0 | Not caught there: every harmed customer in the recordings also saw an error. Two unit tests catch it |

## What the reviews found

Two reviewers with fresh context and no edit tools, one for each version of the cases. Both were AI agents, not persons. A third one checked the fix for later knowledge, below.

**First reviewer, version 1.** The harmed lists held: its own count from the raw files matched all 20. Two claims broke.

| Finding | What was done |
|---|---|
| The releases gave the labels away | New generator, new cases, a leak check |
| The check accepted "completed" without a confirmation, a confirmation without a charge, a declined card that was charged, another amount in the ledger, and a charge for an unknown order | Fixed. 8 tests failed before |
| 4,152 was reported where the lists have 4,225 | Explained above |

**Second reviewer, version 2.** The cases held: in 105 features of a case, 59 of a release and 17,907 pairs, nothing was better than chance (lowest p: 0.149). Its own count matched all harmed lists. Three things broke, all in the tools and texts around the cases.

| Finding | What was done |
|---|---|
| The check never looked at listed orders near a limit, so invented amounts and states were accepted | Fixed. Both sides of the limit are accepted, nothing else is. Now 87 of 87 invented entries and 150 of 150 added ones are noticed |
| A declined order could be called something else in 84 of 256 tries | Fixed with the events of Payments: 0 of 320 now |
| `evals.leaks` missed three planted leaks | Fixed, and all three are tests. The third needs more than 20 cases to be found |
| README and other pages still described version 1 | Corrected |

Still accepted by the check, because k6 and the ledger cannot decide it:

- An order near a limit that is left out of the list, if the other side of the limit allows that (37 of 87).
- Rejected requests called "not confirmed saved" (7 of 10 cases), and one request more or less near the cutoff.

## The user's four investigations

One case for each fault, picked by chance. Every answer was committed before its label was opened, and all four are the same as the label: verdict, cause and release. The user had help from ChatGPT in all four, so this does not show what a person finds alone. The answers and the comparisons are in `labels/development/investigated.md`.

These investigations found two things that no test had:

| Question of the user | What it showed |
|---|---|
| Why does the impact say 143 refusals and the metrics 142? | The impact uses all records, the metrics only those that had arrived by the cutoff. That is intended, but the report did not say it. Now it does |
| Can later data reach an AI method? | **Yes, it could.** See the next section |

## Later knowledge in the AI input

The evidence was always right: logs, traces and metrics come only from what had arrived by the cutoff, and the rules use nothing else. But both AI methods of M2-12 were also given the impact and two notes about gaps, which need records from after the cutoff.

| | Version 1 | Version 2 |
|---|---:|---:|
| Harmed orders, from all records | 4,225 | 4,421 |
| Harmed orders, from records that had arrived by the cutoff | 4,213 | 4,414 |
| Known only from later records | 12 | 7 |
| Cases where the number of requests without an order differs | 10 | 9 |

**Fixed.** `as_known_at_cutoff` in `src/rootcase/known.py` takes away the impact and every gap note that is not on a short list of allowed ones. Both AI programs use it. A test gives one capture two different futures: the reports differ, and what is sent to the model is the same. In all 40 cases, the evidence and the notes a model may see can be made again from the bytes before the cutoff alone.

**The saved AI runs had this input** and stay as they are. All single calls got the impact at once, and 5 of the 7 tool loops asked for it. No saved answer names a number from it, but **in 5 of the 14 finished runs the model's thoughts use it** as a sign of harm or of health:

| Run | What the thoughts say |
|---|---|
| `131608-2ef032`, single call | "The impact says "rejected":120. So customers were hurt". A count at the cutoff gives 119 |
| `131329-be53fc`, tool loop | Many orders in progress or charged but unconfirmed, so customers were hurt. 390 harmed orders; at the cutoff 389 |
| `131601-5d405f`, tool loop | No requests without an order |
| `133049-e0f5b2`, both methods | No requests without an order, or no impact at all, so it is likely healthy |

In these four cases, a count at the cutoff would have pointed the same way. So the accuracy of these runs was reached with help that an investigator will not have. It was not measured again without it. The program that made the runs refuses to add new ones to the same folder. The first message of the single call is now 363 to 510 characters shorter.

**A third reviewer** (an AI agent with fresh context and no edit tools) checked this fix. It built the evidence of all 40 cases again from the bytes before the cutoff, with its own reader, and every item matched. It found two serious problems and seven smaller ones, all corrected:

| Finding | What was done |
|---|---|
| One AI program was only safe when started as a command. Its function `investigate`, called directly, still sent the impact, and no test noticed | The function itself takes it away now, and the tests of what is sent run on both programs |
| This page said that only one run used the impact | Corrected above |
| Text could be added to an allowed note; a case without an impact kept the later notes; the checksum of the impact stayed; no test for a wrong "half written" note | Fixed, each with a test |
| Three sentences here and in the plan said too much | Narrowed |

## Rules on the new cases

`rules.py` has not changed since `011b6ca`, before these cases existed. The M1 rules came from the git history.

| | Version 1: rules built on it | Version 2: rules unchanged |
|---|---:|---:|
| M1 rules: verdict, cause | 11 of 20, 3 of 12 | 11 of 20, 3 of 12 |
| M2 rules: verdict | 20 of 20 | 20 of 20 |
| M2 rules: cause and release | 12 of 12 | 12 of 12 |
| M2 rules: false alarms on healthy cases | 0 of 4 | 0 of 4 |
| M2 rules: cause claimed without enough evidence | 0 of 4 | 0 of 4 |

This is better evidence than version 1, because the rules had never seen these cases. It is still weak: the same shop, the same four faults and the same author. M5 measures quality.

**AI methods** ran on 7 cases of version 1 only: 6 of 7 verdicts right for the single call and 5 of 7 for the tool loop, against 7 of 7 for the rules. The leak could have helped them. We found no sign of it: no saved reply mentions the number of releases or changes. **The token figures are provisional.** They were measured on 7 cases of version 1. The first message had the same size in version 2 (at most 11,043 characters, against 11,103; now 10,534 and 10,593 without later knowledge), so a similar cost is expected, but no tokens were counted on version 2. Nothing is known about their accuracy on version 2.

## The timing failure

`test_receipts_hold_all_connections_while_the_database_is_fast` failed once in a full run: one connection was kept 528 ms longer than the receipt took, and the limit is 500 ms.

| | Runs | Receipts | Middle | Highest | Over 500 ms |
|---|---:|---:|---:|---:|---:|
| Alone | 4 | 568 | 2.5 to 4.1 ms | 311 ms | 0 |
| With the three other groups of tests | 4 | 558 | 2.5 to 3.9 ms | 86 ms | 0 |

It could not be made to fail again, and other tests at the same time did not make it worse. A probe beside the last run shows the likely cause: at one moment a commit took 494 ms and a plain read 311 ms, while a sleep in Python was 37 ms late. So the database in Docker stops for a moment. In the failed run itself nothing was measured, so this is likely, not proven.

**A second one, on 27 December.** Three tests in `tests/test_development_cases.py` share a recording of a healthy shop. The program that makes it refused it, because some customers waited longer than a second. In the first of these recordings, both services stood still at the same two moments, only in steps that use the database.

| Commit | How it was run | Result |
|---|---|---|
| `4f4be3b` | Whole file, beside two other groups, twice | refused: 10 and 93 slow answers |
| `4f4be3b` | Whole file alone | refused: 33 slow answers |
| `4f4be3b` | Only these three tests, three times | passed, slowest answer 76 to 184 ms |
| `f8f7768`, older | Only these three tests, twice | passed once, refused once |

The older commit fails too, so the last change is not the cause. The Mac was busy: a load of 5 to 10, and 4.6 of 5.1 GB swap in use. Which program slows the database down is not proven. The limit of one second stays, because a healthy case must be healthy. The plan already says to make recordings with Chrome and the editor closed.

**The limit stays at 500 ms.** The test may fail again on a busy Mac. Then look at the number: a real fault would show in many receipts, not in one.

## Earlier evidence: what had to be repeated

| Item | Affected by the new cases? |
|---|---|
| M2-01 to M2-09 | No. They test the shop, the counter, the format and the scorer, and run in the full suite |
| M2-05 | The check got stricter. Repeated: 0 differences in both versions |
| M2-10 | Yes. Cases, labels, harmed lists and the search for hints were repeated. The user's four investigations were done again: four of four are the same as the label |
| M2-11 | Yes. Both versions of the rules were scored again, unchanged |
| M2-12 | Tokens: kept as provisional, not measured again. Choice of the provider: no. Accuracy of the AI methods: not measured on version 2. The saved runs had later knowledge in their input |

## In a clean clone

Commit `4f4be3b`, cloned into a new folder, without `.env` and without recordings. The commands ran with an empty environment and with the network blocked by macOS.

| Step | Result |
|---|---|
| `uv sync --locked` (with network) | Works |
| The three commands of the README that replay, report and score | Work |
| Replay and report of every case: 3 practice, 20 of version 2, 20 of version 1 | 43 of 43 |
| Saved answers of both rule versions scored again | Same bytes as the saved scores |
| `evals.leaks` on version 2 | 8 of 8 questions without a leak |
| Files changed by all this | 0 |

The shop itself was not started in the clone. The full suite starts it many times, in the normal folder.

**Full suite** at the same commit, on the Mac: 1,094 of 1,097 tests passed in one run. The other three share one recording, which was refused; they passed when run by themselves. The commit before the third review, `f8f7768`, passed all of its 1,090 tests in one run. Ruff is clean.

## Known limits

- **The harmful values are unique.** `before_charge`, `with_confirmation`, `by_earlier_orders` and `rules-5` appear only where they do harm. Who has learnt them from other cases can name the cause from the diff alone. This matters for M5.
- `evals.leaks` looks at one feature at a time and knows only the features it was given. It reads no evidence, so it cannot say if the choice of the sampled logs tells something. The second reviewer tried 17,907 pairs of features and found nothing.
- With 3 to 4 cases of a kind, even a perfect sign can be chance. Only the 2,000 plans can show a small habit of the generator.
- A fault of Payments needs a release of Payments. So the services in a case say a little about which fault is possible. That is evidence and cannot be avoided.
- The check of the harmed lists cannot see from k6 alone whether an order "in progress" was completed when its confirmation was on the way at the cutoff (35 of 392).
- It shares the definition of harm with the counter: 30 seconds, and which answers are errors.
- All faults are simulated, on one Mac, with one steady load.
- Not known: whether AWS credits cover `gpt-oss-120b`, and how it behaves on Bedrock. Nothing was called there and no money was spent.
