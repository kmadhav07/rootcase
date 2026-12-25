# M0-07: LLM trial results

26 December 2026. Model: `openai/gpt-oss-120b` on Groq's free plan. Temperature 0, medium reasoning, no fallback model.
Raw records: `llm-trial/pass-1` and `llm-trial/pass-2`. Recompute every number with:

```
uv run python spikes/llm_trial/score.py docs/m0/llm-trial/pass-2
```

**This is a cost measurement, not a benchmark.** Three practice cases, two passes. It cannot say how good either method is.

## Method

- **Single call:** the output of all five tools is sent at once.
- **Tool loop:** the model asks for that same output through read-only tools, in at most 9 requests. Requests refused by the rate limit are retried and do not count towards the 9.
- The prompt and tools were committed before the first run (`e69b086`) and never changed. The labels folder was blocked by the operating system during both passes.
- Runbooks are in the plan's tool list, but the practice cases contain none, so that tool was left out.
- Between passes, one thing changed (`9f14981`): after a garbled tool call the trial asks again. All six runs were then repeated, not only the failed one.

## Correctness

| Case | Method | Pass 1 | Pass 2 |
|---|---|---|---|
| case-001 | single | Right verdict and cause | Right verdict and cause |
| case-001 | tools | Right verdict and cause | Right verdict and cause |
| case-002 | single | Wrong: `insufficient_evidence` | Wrong: `insufficient_evidence` |
| case-002 | tools | No answer: garbled tool call | No answer: used all 9 requests |
| case-003 | single | Right verdict, `other`: see the grade below | Right verdict and cause, graded by the user |
| case-003 | tools | Right verdict, wrong cause: `pool_starvation` | Right verdict, wrong ID: `provider_timeout`, but the text names the certificate |

No run cited an evidence ID that does not exist.

**Grade for case-003, single call, pass 2, by the user on 26 December 2026: correct.** The model identified the expired TLS certificate, the exact expiry time, the handshake failure and the resulting 502 responses. It did not mention connection reuse, but the root cause is right. The user designed the project and is the only grader. The pass 1 text names the same cause and was not graded separately.

- **case-001:** only the single call in pass 2 cited the deployment that triggered the fault.
- **case-002:** neither method recognised a healthy traffic spike. This is the false-alarm risk the plan tests with healthy cases.
- **case-003, tools, pass 1:** the model never opened the logs or traces, then guessed.

## Cost

Uncached = input - cached + output. Output already includes hidden reasoning.

| Case, both methods | Pass 1 | Pass 2 | Highest if nothing were cached | Requests |
|---|---:|---:|---:|---:|
| case-001 | 13,973 | 8,477 | 21,397 | 10 and 7 |
| case-002 | 6,033 (one run cut short) | 7,128 | 18,648 | 9 and 10 |
| case-003 | 11,282 | 9,386 | 19,882 | 6 and 11 |

The highest measured case is **13,973** tokens. Caching varied a lot between passes, so the "nothing cached" column is the safer guide.

## Latency and rate limits

| Method | Model time per run | Waiting for the free limit |
|---|---|---|
| Single | 1.6 to 2.1 s | None |
| Tools | 1.6 to 3.6 s | 39 to 110 s |

- Limits reported by the account: 100 requests a day and 8,000 tokens a minute.
- Two requests were refused with status 429, both in case-003 with tools in pass 2. Each worked after a short wait.

## Evidence size, and will real captures be larger?

| Case | Items | File | Tokens in the single call |
|---|---:|---:|---:|
| case-001 | 42 | 11,348 bytes | 2,164 |
| case-002 | 47 | 11,900 bytes | 2,083 |
| case-003 | 53 | 14,017 bytes | 2,369 |

**Yes, much larger.** These cases hold a small sample of logs. At 2 checkouts a second for 210 seconds, with about 4 log lines each, a full capture would have roughly 1,700 log lines instead of 17. This is an estimate until M1 captures one.

Tokens should grow far less than the files, because the tools group logs and cap each output at 6,000 characters. But if all five outputs reached that cap, the single call would need about 11,000 tokens. That is over the 8,000 a minute the free plan allows, so Groq would refuse it. The combined size needs its own cap before real captures are used.

## Known problems, for later milestones

Nothing here was fixed by changing the prompt. Three practice cases are too few to tune on, and a prompt fitted to them would prove nothing. Test any fix on the M2 development cases, never on held-out ones.

**1. Healthy traffic spike not recognised (case-002)**
- Single call, both passes: `insufficient_evidence`, although no request failed. The model treated a modest rise in latency as a fault.
- Tool loop, both passes: no answer. In pass 1 the tool name was garbled and Groq refused it. In pass 2 the model used eight tool calls, then tried a ninth when only an answer was allowed.
- For M2 and M3: measure false alarms on the healthy development cases before changing anything.

**2. Poor choice of tools**
- case-003, pass 1: the model stopped after metrics and deployments, never opened logs or traces, and blamed the connection pool.
- It often asks for one service at a time, so eight calls can run out before it has seen everything.
- An ID and its description can disagree: `provider_timeout` with a text about the certificate. Grade both.
- For M3: say in the conversation how many calls are left, and handle garbled calls. Record which sources were never opened, so an answer can be shown as incomplete.

**3. Request size**
- Each tool output is capped at 6,000 characters, but the single call joins five of them. At about 2.7 characters a token, that could reach 11,000 tokens. The free limit is 8,000 a minute.
- For M1 and M3: cap the combined size as well, and say in the evidence what was left out.
- Waiting for the limit, not the model, decides how long a tool run takes.
