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

**Not in the scores:** the scorer looks at the first cause only. On `46507d` the Investigator named the right cause first and pool starvation second. The second one is not confirmed.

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
| Uncached tokens in all | 0 | 69,423 | 214,159 |
| Uncached for a case, middle / most | 0 | 3,512 / 4,092 | 8,638 / 22,380 |
| Model at work for a case, middle / most | – | 1.8 / 2.0 s | 3.6 / 6.1 s |
| Whole run, middle / most | 1.5 / 4.3 ms | 5 / 19 s | 86 / 176 s |

- The whole run is longer than the model's work because the free plan allows 8,000 tokens a minute, and the program waits for that.
- Groq rejected 4 requests of the Investigator (status 400), in 3 cases, because the model garbled the name of a tool, such as `logs<|channel|>commentary`. The run went on each time. Groq gave no token count for these, so the figures above are without them. The guardrails counted them in full.

## The row of the quota table

The highest case, `a8ea32`, needs **26,120 uncached tokens** for both methods, or 32,826 for the highest case if nothing is cached. That is the row **25K–60K**, the same as in M2 (28,910, measured on 7 other cases). The row allows one pass only, unless the tool output shrinks more.

The daily limit of 100 requests is a bucket: one request comes back every 14 minutes and 24 seconds.

## The demo incident, in no score

The double charge, `case-20261226-221810-e547db`, ran with the same setup.

| | Rules | Single call | Investigator |
|---|---|---|---|
| Said | provider timeout, `ev-03908` | the same | the same |
| Check | supported | supported, complete citations | not checked: it cites no record that shows the cause itself |
| Requests, uncached tokens | – | 1, 3,943 | 6, 11,199 |

**No method says that customers were charged twice,** or that the release of Orders before it (`ev-02146`) made a second try dangerous. The Investigator lists that release among its evidence without a word about it. The 232 orders that were charged twice are found by plain code that compares the records, not by a model.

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
