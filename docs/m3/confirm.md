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

**Who brought a record is never mixed.** `cited` has the records that the model cited for this cause, `added` has those that only the check found. **Whether the citations are complete is a result of its own:**

| `citations` | The answer cites a record for |
|---|---|
| `complete` | each fact that its cause needs |
| `partial` | one of two. The check added the other, and the reason names it |
| `none` | no fact, although the records show the cause. The mark is then `not checked` |
| empty | nobody knows, because the rules did not find this cause |

So a cause can be `supported` with `partial` citations. The first says that the cause holds, the second how much of the proof the model brought itself.

The mark, its reason and the records are saved and shown beside the cause. **The words of the model are never changed,** and nobody may act on a cause that is not confirmed.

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
| `786ab8`, `2ef032` twice: right | supported | Citations complete |
| `be53fc` three times: right | supported | Citations **partial**: the check added the kept connection |

**The clearest example:** the answers for `be53fc` and `4b9db0` cite the same kind of log, "every database connection was taken". One is right and one is wrong. The citation cannot tell them apart, only the traces can. The right one does not cite such a trace, so its citations are `partial`.

## Every possible claim

Each known cause with each release, in the 40 development cases, with every record cited:

| | supported | not confirmed | not checked |
|---|---:|---:|---:|
| 24 right claims | 24 | 0 | 0 |
| 416 wrong claims | **0** | 290 | 126 |

If the 24 right claims cite only the release, all of them are `not checked`. These cases were known when the check was written, so this shows that it does what it should here, and not how it does on new ones.

## Limits

- **It is as good as the rules.** A cause that they do not know, `other`, can be contradicted by its time but never supported. A model that finds more than the rules gets `not checked`.
- **"At least one record" is a decision of the user.** Pool starvation needs two facts. One may come from the check, and then the citations are `partial`.
- **Only the cause and the release are checked.** Not the sentences, the evidence against, the next step, or the verdicts `healthy` and `insufficient_evidence`. So the three weak sentences in [claude-desktop.md](claude-desktop.md) would not be found.
- **Traces are a sample.** If two database faults happen at once and only one is in it, the other is wrongly contradicted. No recorded case has both.

## Faults that begin slowly

The check assumes that a release works at once. That is true for the four faults of this shop. **It is not true for every fault:** a memory leak, a table that grows, a cache that empties or a job that runs once an hour can hurt long after the release that caused them.

- **What would go wrong:** the checkouts are well for more than 10 seconds, so the right release is marked `not confirmed`. This is a false contradiction and worse than `not checked`.
- **For which claims:** all, also for the cause `other`, because the time is checked for every cause.
- **The rules have the same limit.** They accept only trouble that begins within 30 seconds.
- **What is not known:** how often this happens. No recorded case has such a fault, so nothing here was measured.
- **Before using it on another system:** the 10 seconds must be chosen again from its own faults. If slow ones are possible, good checkouts after a release should give `not checked`.
