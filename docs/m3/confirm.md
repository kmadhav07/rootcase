# Cited is not the same as supported (M3-06)

27 December 2026. `src/rootcase/confirm.py` reads the records behind each cause that a model claims, and gives it one of three marks. Plain code, no model, no label.

| Question | Who answers it |
|---|---|
| Does the cited record **exist**, and was it shown to the model? | The guardrails (M3-04). If not, the answer is refused |
| Do the records **support** the cause? | This step |

| Mark | When |
|---|---|
| `supported` | The rules find the same cause and the same release themselves, **and** the answer cites at least one record that shows the cause itself |
| `not confirmed` | A record contradicts the claim |
| `not checked` | Neither. That nothing was found is no contradiction |

The mark, its reason and the records that decided it are saved and shown beside the cause. **The words of the model are never changed,** and nobody may act on a cause that is not confirmed.

## What contradicts a claim

| | The records show |
|---|---|
| R5 | Trouble before that release: a window of the metrics, or one record that shows the fault |
| R6 | Checkouts that were still well 10 seconds or more after that release |
| R6 | Something else in its place: a slow statement and no connection kept during other work, or the reverse |
| | Payments answering in time, for a claimed late answer |
| | None failed, or none was refused, in metrics that cover every checkout |
| | No trouble in the whole window, or a "release" that is no release |

Why 10 seconds: a release works at once in this shop, which gets about ten checkouts a second. So a release that breaks it cannot leave a hundred checkouts well. One window of the metrics can overlap a release. In the 40 development cases this gives right releases at most 3 such seconds, and the wrong one of R6 has 16.

## The saved answers of M2

| Claim | Mark | Because of |
|---|---|---|
| `181688`, single call and tool loop: `provider_timeout`, begun by `ev-03672` | not confirmed, both | `ev-21330`: 125 of 394 checkouts had failed before |
| `4b9db0`, single call: `pool_starvation`, begun by the right release | not confirmed | `ev-03341`: the statement itself took 1,314 ms |
| `4b9db0`, tool loop: `pool_starvation`, begun by `ev-00840` | not confirmed | The same, and `ev-09730`: all was well for 16 s after |
| The six right ones: `786ab8`, `be53fc` three times, `2ef032` twice | supported, all | |

**The clearest example:** the answers for `be53fc` and `4b9db0` cite the same kind of log, "every database connection was taken". One is right and one is wrong. The citation cannot tell them apart, only the traces can. The right one does not cite such a trace, so its mark names the record that is missing.

## Every possible claim

Each known cause with each release, in the 40 development cases, with every record cited:

| | supported | not confirmed | not checked |
|---|---:|---:|---:|
| 24 right claims | 24 | 0 | 0 |
| 416 wrong claims | **0** | 290 | 126 |

If the 24 right claims cite only the release, all of them are `not checked`. These cases were known when the check was written, so this shows that it does what it should here, and not how it does on new ones.

## Limits

- **It is as good as the rules.** A cause that they do not know, `other`, can be contradicted by its time but never supported. A model that finds more than the rules gets `not checked`.
- **"At least one record" is a choice.** Pool starvation needs two facts. If the answer cites one of them, the code finds the other and says that it was not cited. Asking for both would have taken the mark from three right answers of M2.
- **Only the cause and the release are checked.** Not the sentences, the evidence against, the next step, or the verdicts `healthy` and `insufficient_evidence`. So the three weak sentences in [claude-desktop.md](claude-desktop.md) would not be found.
- **A fault that grows slowly,** like a memory leak, would be called `not confirmed` after 10 good seconds. This shop has none.
- **Traces are a sample.** If two database faults happen at once and only one is in it, the other is wrongly contradicted. No recorded case has both.
