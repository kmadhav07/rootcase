# M3-07: the real runs

28 December 2026. Rules, one single call and the Investigator (a tool loop) on the same 20 development cases, with what was known at the cutoff. Model: `openai/gpt-oss-120b` on Groq's free plan. No money was spent.

**This page names answers beside case IDs.** If you still want to investigate a case yourself, do that first.

All 40 scored runs and the 2 runs of the demo were made between 27 December, 04:01, and 28 December, 13:50 (IST), with a pause of 13 hours that the user asked for. Each has one attempt. None was broken off, repeated or left out. The setup was frozen in commit `7b94a7e` before the first run, and it still matched after the last one.

## What they said

Counts of 20 cases: 12 with a known fault, 4 healthy, 4 where the evidence is not enough.

| | Rules | Single call | Investigator |
|---|---:|---:|---:|
| Verdict right | 20 | 17 | 17 |
| Verdict, first cause and release right | 20 | 13 | 14 |
| First cause right, of 12 known faults | 12 | 9 | 10 |
| Cause and release right, of these 12 | 12 | 8 | 9 |
| False alarms, of 4 healthy cases | 0 | 0 | 1 |
| Faults called healthy, of 12 | 0 | 0 | 0 |
| Abstained ("not enough evidence") | 4 | 1 | 2 |
| Cause claimed without enough evidence, of 4 | 0 | 3 | 2 |
| Cited records that do not exist | 0 of 142 | 0 of 124 | 0 of 107 |

**The raw reply and the guarded result are the same in all 40 runs,** so one column stands for both. They are saved and scored apart in `answers/development/`. The guardrails had nothing to refuse, so these runs do not show how well they work.

| How the runs ended | Single call | Investigator |
|---|---:|---:|
| Answered | 20 | 20 |
| Refused by the guardrails | 0 | 0 |
| Failed, no answer | 0 | 0 |
| Fallback: the rules' answer shown instead | 0 | 0 |

## Do the records support the causes?

The check of M3-06 looks at every cause that was named, right or wrong.

| | Rules | Single call | Investigator |
|---|---:|---:|---:|
| Causes named | 12 | 15 | 16 |
| **Supported** | 12 | 7 | 7 |
| of these with partial citations | 0 | 2 | 1 |
| **Not confirmed:** a record contradicts it | 0 | 5 | 5 |
| **Not checked:** neither shown nor contradicted | 0 | 3 | 4 |

Compared with the labels, both methods together:

| The claim was | Supported | Not confirmed | Not checked |
|---|---:|---:|---:|
| right (17) | 14 | 0 | 3 |
| wrong (14) | 0 | 10 | 4 |

No wrong claim was supported, and no right one was called contradicted. The 3 right ones that were not checked cited no record that shows the cause itself. **This is no proof of the check:** it was written when these cases were known, and it uses the knowledge of the rules.

## Runs and claims are counted apart

A **run** is one method on one case. It is wrong if its verdict, its first cause or the release of that cause is wrong. A **claim** is one cause that a run names. A run can name none, one or several.

| | Single call | Investigator | Both |
|---|---:|---:|---:|
| Runs | 20 | 20 | 40 |
| **Wrong runs** | 7 | 6 | **13** |
| Runs that named no cause | 5 | 5 | 10 |
| Claims | 15 | 16 | 31 |
| Right claims | 8 | 9 | 17 |
| **Wrong claims** | 7 | 7 | **14** |

**13 and 14 differ by one claim.** Each of the 13 wrong runs has exactly one wrong claim. The 14th is the second cause that the Investigator named on `46507d`: pool starvation. That run counts as right, because its first cause and release are right.

## Every wrong answer

| Case | Who | Said | Right | The check |
|---|---|---|---|---|
| `d1d266` | Single | pool starvation, `ev-05069` | not enough evidence | Not confirmed: there was trouble before that release |
| `2433fc` | Both | slow query, `ev-03538` | not enough evidence | Not checked: the same version did this work in 4 ms (`ev-03982`) |
| `34caf6` | Single | provider timeout, `ev-03779` | not enough evidence | Not checked: the metrics show no failed checkouts |
| `34caf6` | Investigator | provider timeout, `ev-03240` | not enough evidence | Not checked: the same |
| `75aecc` | Both | pool starvation, `ev-03517` | the same cause, `ev-03115` | Not confirmed: a connection was kept too long before that release (`ev-03120`) |
| `e71644` | Investigator | validation regression, `ev-03477` | healthy | Not confirmed: 0 of 258 checkouts failed |
| `2a9e0b` | Both | pool starvation, `ev-03178` | slow query, the same release | Not confirmed: the statement itself took 1,094 ms |
| `46507d` | Single | pool starvation, `ev-03421` | slow query, the same release | Not confirmed: the statement itself took 1,822 ms |
| `3a4270` | Single | pool starvation, `ev-04952` | slow query, `ev-04739` | Not confirmed: the statement itself took 1,281 ms |
| `3a4270` | Investigator | pool starvation, `ev-04739` | slow query, the same release | Not confirmed: the same |

One more wrong claim is in a run that counts as right: `46507d`, Investigator, the second cause. The check calls it not confirmed.

Two mistakes come back:

- **A symptom is taken for the cause.** When a slow statement uses up all connections, the logs say "database unavailable". The model then blames the pool.
- **It blames a release when it should abstain.** That is dangerous, because the next step is often to undo that release.

## Tokens and time

| | Rules | Single call | Investigator |
|---|---:|---:|---:|
| Requests | 0 | 20 | 128 |
| Input tokens | 0 | 51,902 | 279,335 |
| of these cached | 0 | 768 | 85,760 |
| Output tokens | 0 | 18,289 | 20,584 |
| Uncached tokens, **measured** | 0 | 69,423 | 214,159 |
| Requests with **unknown** token use | 0 | 0 | 4 |
| Tokens of these, at most | 0 | 0 | 50,054 |
| Measured uncached for a case, middle / most | 0 | 3,512 / 4,092 | 8,638 / 22,380 |

- Groq rejected 4 requests of the Investigator (status 400), in 3 cases, because the model garbled the name of a tool, such as `logs<|channel|>commentary`. The run went on each time. Groq gave no token count for these. So the Investigator used 214,159 measured tokens and between 0 and 50,054 more. The upper figure is what the guardrails counted.

**Time, for one case (middle / most) and for all 20:**

| | Single call | All | Investigator | All |
|---|---:|---:|---:|---:|
| Inference: the time Groq itself reports | 1.4 / 1.8 s | 27 s | 1.6 / 2.4 s | 35 s |
| Requests, from sending to the reply. Includes inference, Groq's queue and the network | 1.8 / 2.0 s | 33 s | 3.6 / 6.1 s | 75 s |
| Waiting for the free plan's 8,000 tokens a minute | 2.7 / 16.6 s | 128 s | 82.1 / 169.9 s | 1,720 s |
| Whole run | 4.7 / 18.6 s | 161 s | 85.6 / 176.4 s | 1,798 s |

- The rules take 1.5 / 4.3 ms, without a network.
- **Nearly all the time of the Investigator is waiting for the quota,** and not the model. Another plan would have other waits.
- Groq reports no inference time for the 4 rejected requests. They are in the second row only.
- The hours between runs, while the daily quota filled up again, are in none of these figures.

## The row of the quota table

| Highest case, both methods together | Uncached tokens |
|---|---:|
| Measured: `a8ea32` | 26,120 |
| With the unknown requests at their most: `46571b` | 35,387 (10,449 measured) |
| M2, on 7 other cases | 28,910 |

All three are in the row **25K–60K**, so it stays. That row allows one pass only, unless the tool output shrinks more.

The daily limit of 100 requests is a bucket: one request comes back every 14 minutes and 24 seconds.

## The demo incident, in no score

The double charge, `case-20261226-221810-e547db`, ran with the same setup.

| | Rules | Single call | Investigator |
|---|---|---|---|
| Said | provider timeout, `ev-03908` | the same | the same |
| Check | supported | supported, complete citations | not checked: it cites no record that shows the cause itself |
| Requests, uncached tokens | – | 1, 3,943 | 6, 11,199 |

**No method says that customers were charged more than once,** or that the release of Orders before it (`ev-02146`) made a second try dangerous. The Investigator lists that release among its evidence without a word about it. Plain code finds the 232 orders with more than one charge, by comparing the records. No model does.

The payment provider's own ledger confirms these 232 and no other. **By the cutoff, 133 had been charged twice and 99 three times:** 331 charges too many, worth 5,388.26 INR and 816.24 USD. The shop and the money are simulated. The ledger is in the raw recording, which is not published, so a reader can check the 232 in the sealed case but not this split.

## Published files

Every file of M3-07 was searched for the key, other key formats, account numbers, email addresses, card numbers, folder names of the Mac and network addresses. Only made-up values in a test were found. The replies of Groq keep their technical numbers (`req_…`, `chatcmpl-…`). They give no access and are part of the original reply.

## Limits

- **No winner can be named.** There is one run for each case, and 13 against 14 of 20 can be chance.
- The rules were written for version 1 of the cases and had not seen these 20. But the shop, the four faults and the author are the same, so 20 of 20 says little about other incidents.
- There is one model, one provider and one shop.
- "Harmed orders missed" in the `scores.txt` files comes from plain code. It says nothing about a model and is not reported here for one.
- After the last run, `evals.tally` was changed once: two numbers in its table could touch. Only spaces changed. The answers were written before that, and a test makes them again.

## Check it yourself

No key and no network are needed.

```
uv run python -m evals.tally docs/m3/runs
for how in single-raw single-guarded loop-raw loop-guarded; do
  uv run python -m evals.score answers/development/$how --labels labels/development --cases cases/development
done
```

The first must print `docs/m3/runs/summary.txt`, the others the `scores.txt` of each folder. Tests compare them too.
