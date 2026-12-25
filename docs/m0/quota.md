# M0-08: quota row

26 December 2026. Model: `openai/gpt-oss-120b`, Groq free plan.
**Status: approved by the user on 26 December 2026.**

## Choice

**Row 1 of PLAN.md section 6, "up to 25K":** 52 cases once, then two more passes on the 24-case repeat set. That is 100 case-runs, where one case-run is one case with both LLM methods.

The row is chosen with the cautious estimate, 21,397 tokens, not the lower measured one.

**On one condition:** measure again on real captures in M2, before the M5 freeze. The choice holds for the small practice cases and may not hold for larger ones.

## Tokens per case

Uncached = input - cached + output, both methods together. The cautious column assumes nothing is cached, because Groq does not guarantee cache hits. In the trial the cache covered between 7% and 76% of the tool loop's input.

| Case | Measured, higher of two passes | Cautious, higher of two passes |
|---|---:|---:|
| case-001 | **13,973** | **21,397** |
| case-002 | 7,128 | 18,648 |
| case-003 | 11,282 | 19,882 |

The highest case selects the row, not the average. Both figures are in row 1. The cautious one leaves only 3,603 tokens of room.

## Limits, rechecked today

| Limit | Value | Source |
|---|---|---|
| Requests a day | 100 | Reported by the account in every reply |
| Tokens a minute | 8,000 | Reported by the account in every reply |
| Tokens a day | 200,000 | Published table only; the replies do not report it |
| Requests a minute | 10 | Published table only |

No shutdown is announced for this model.

**Assumption, not confirmed:** 200,000 tokens a day. The published table does not make clear which plan it describes, and the account has not been checked. If the real figure is lower, the number of days grows in proportion: at 100,000 a day, 4 case-runs a day and 25 days.

## Does it fit?

| | Needed per case-run | Case-runs a day | Days for 100 |
|---|---:|---:|---:|
| Tokens, cautious | 21,397 | 9 | **12** |
| Tokens, measured | 13,973 | 14 | 8 |
| Requests, at most | 10 | 10 | 10 |

Tokens are the tighter limit. **Plan for 9 case-runs a day and 12 days**, close to the plan's estimate of 13.

A case-run needs up to 10 requests: 1 for the single call and 9 for the tool loop. PLAN.md section 6 said 900 calls and 9 days, which left out the single call. With the user's approval it now says at most 1,000 calls over 10 daily quota windows. Requests refused by the rate limit did not reduce the daily allowance in the trial.

## What could break this choice

The tool loop sends the whole conversation again on every request, so larger tool outputs cost many times their size. This estimate assumes no caching and starts from the most expensive run:

| Average tool output | Tokens per case-run, cautious | Row |
|---|---:|---|
| 505 characters (the trial) | 21,397 | 1 |
| About 700 characters | 25,000 | Edge of row 1 |
| About 2,900 characters | 60,000 | Edge of "stop and redesign" |
| 6,000 characters (today's cap) | Over 100,000 | Stop |

So today's cap of 6,000 characters per tool is far too loose to protect the quota.

## Conditions

1. In M2, measure both figures again on the development cases, which are real captures.
2. In M3, set token limits from those measurements, for each tool and for the single call's combined size. The limits must know what evidence is: shorten repeated and unchanged rows first, keep errors, changes and deployments, and always say what was left out. Test on the development cases that every reference evidence item is still reachable.
3. If the cautious figure passes 25,000, follow row 2 and shrink tool output first. Over 60,000, stop and redesign.
4. Development work shares the same daily allowance, so do not mix it with benchmark days.

## Recompute

```
uv run python spikes/llm_trial/score.py docs/m0/llm-trial/pass-1
uv run python spikes/llm_trial/score.py docs/m0/llm-trial/pass-2
```
