# Tokens measured again, one provider chosen (M2-12)

26 December 2026. Model: `openai/gpt-oss-120b` on Groq's free plan, with the settings of M0: temperature 0, medium reasoning, at most 9 requests for the tool loop, no fallback model.

**Status: the user chose Amazon Bedrock with `gpt-oss-120b` for the whole comparison on 26 December 2026,** with the prices and limits below in front of them. Nothing has been spent and nothing is set up on AWS. Paid calls still need the user's approval.

**Everything here is about version 1 of the development cases.** It was replaced later that day, because the shape of its releases gave the answers away. The tokens are **provisional**: the first message to the model has the same size in version 2, but no tokens were counted there. The accuracy was not measured again. See [results.md](results.md).

**7 of 20 development cases ran with both methods** before the daily limit ended the run. That is enough to measure cost. It is far too little to rank the methods.

## Tokens per case

Measured as in M0. Uncached = input - cached + output. The last column assumes that nothing is cached.

| Case | Uncached, both methods | If nothing is cached | Requests, refused ones included |
|---|---:|---:|---:|
| `131329-786ab8` (the loop broke off) | 13,757 | 21,181 | 10 |
| `131329-be53fc` | 23,302 | 27,142 | 10 |
| `131601-5d405f` | 14,640 | 20,272 | 9 |
| `131608-2ef032` | 17,872 | 29,392 | 12 |
| `131831-181688` | **28,910** | **36,590** | 12 |
| `132107-4b9db0` | 19,496 | 26,408 | 13 |
| `133049-e0f5b2` | 19,948 | 23,020 | 9 |

The highest case decides, not the average. **28,910 is over 25,000, so the plan's second row applies: shrink tool output first.** M0 had chosen the first row. The 13 cases that did not run can only raise the highest figure.

These figures already have two savings. One single call exactly as in M0 cost 8,220 tokens on the largest case, because the impact tool listed order IDs up to its cap. It now gives counts only, and logs have no trace ID. The same call costs 5,487.

## Accuracy, on the same 7 cases

| | Rules | Single call | Tool loop |
|---|---:|---:|---:|
| Verdict right | 7 of 7 | 6 of 7 | 5 of 7 |
| Cause and trigger right | 4 of 4 | 3 of 4 | 2 of 4 |
| False alarms on healthy cases | 0 of 2 | 0 of 2 | 0 of 2 |
| Cause claimed without enough evidence | 0 of 1 | 1 of 1 | 1 of 1 |
| Abstained | 1 | 0 | 0 |
| No valid answer | 0 | 0 | 1 |
| Evidence IDs that do not exist | 0 | 0 | 0 |

**The rules had an advantage:** they were built on these cases by someone who knew the labels. This table does not show that rules are better.

What went wrong:

- **`181688`:** both methods blamed a release, although the timeouts were there before it. The right answer was to abstain.
- **`4b9db0`:** both methods called a slow query pool starvation. The tool loop also named the wrong release.
- **`786ab8`:** the tool loop ended without an answer. The model wrote its thoughts where a tool call belonged, and Groq refused it.

`harmed orders missed` in the tool loop's `scores.txt` comes from that missing answer. Plain code counts harmed orders for every method.

## Speed and limits

| | Single call | Tool loop |
|---|---:|---:|
| Model time, middle and most | 1.7 and 2.4 s | 4.6 and 5.6 s |
| Waiting for the free limit, middle and most | 9 and 25 s | 168 and 203 s |
| Requests refused by the minute limit | 6 | 5 |
| Runs stopped by the daily limit | 1 | 0 |

The daily limit is 200,000 tokens. M0 could only assume this; Groq's refusal now says it. It counted 196,391 used, while the runs saved here add up to 170,922. The difference is not explained, so plan with less than 200,000.

## Failed runs, kept

- `quota/loop-1/`: the tool loop of M0, on 3 cases. Two ended without an answer; the third was right. Scores: `answers/development-v1/llm-tools-loop-1`. The model garbled a tool name and the loop asked the same again, up to four times; and the model was not told that its calls had ended. Loop 2 understands such a name and says how many calls are left. Instructions and tools did not change.
- `quota/runs/*-stopped-1.json`: the request that the daily limit refused.
- `quota/as-in-m0/`: the one call with the setup of M0. It made the same mistake as the others on `181688`. The M0 answer does not name the change that began the fault, so `evals.score` cannot read it.

After loop 2 began, nothing was changed, although `786ab8` showed another fault.

## Providers, from their official pages on 26 December 2026

Dollars per million tokens. "100 case-runs" is the M5 plan for the single call and the Investigator, at the measured average (24,541 tokens in, 1,745 out) and at the highest case, with nothing cached.

| Provider, model | Input / output | 100 case-runs | Limits | Tool calls | Fixed JSON shape |
|---|---:|---:|---|---|---|
| Groq free, `gpt-oss-120b` | free | $0, **10 to 20 days** | 100 requests and 200,000 tokens a day, 8,000 tokens a minute | Yes | Yes |
| **Bedrock, `gpt-oss-120b`**, Virginia | $0.15 / $0.60 | **$0.47 to $0.65** | 10,000 requests and 100 million tokens a minute by default | Yes | Not confirmed for this model |
| Groq paid, `gpt-oss-120b` | $0.33 / $0.71 | $0.93 to $1.29 | 1,000 requests and 250,000 tokens a minute | Yes | Yes |
| Cerebras, `gpt-oss-120b` | $0.35 / $0.75 | $0.99 to $1.37 | Trial only: $5 for 30 days, needs a payment method | Yes | Yes |
| Google, `gemini-3.8-flash` | $0.75 / $3.75, double from 1 January | $2.49 to $6.80 | Free daily limit shown only after login; free data may be used to improve products | Yes | Yes |

Sources: [Groq limits](https://console.groq.com/docs/rate-limits), [Groq prices](https://console.groq.com/docs/models), [Bedrock price list](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/us-east-1/index.json) (published 23 December 2026), [Bedrock limits](https://docs.aws.amazon.com/general/latest/gr/bedrock.html), [Bedrock model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-120b.html), [Cerebras limits](https://inference-docs.cerebras.ai/support/rate-limits), [Cerebras model](https://inference-docs.cerebras.ai/models/openai-oss), [Gemini prices](https://ai.google.dev/gemini-api/docs/pricing).

## Why Bedrock, with the same model

1. **The free plan is too small for M5.** 100 case-runs need 10 to 20 full days, without the Reviewer or any development work.
2. **It is the cheapest paid choice** for the same open model, and M3b needs Bedrock anyway.
3. **Same model, so this measurement stays useful** as an estimate.

Not known, and to be checked with a few paid calls before anything is fixed:

- whether AWS credits cover this model, which needs one call and a look at the bill;
- whether the same model on Bedrock garbles tool calls as it does on Groq, and answers alike;
- the real limits of the user's account, which can be lower than the published ones.

Until then, development work can stay on Groq's free plan.

## Recompute

```
uv run python spikes/llm_quota/summary.py docs/m2/quota/runs
uv run python -m evals.score answers/development-v1/llm-single --labels labels/development-v1 --cases cases/development-v1 --only answers/development-v1/llm-single/asked.txt
```
