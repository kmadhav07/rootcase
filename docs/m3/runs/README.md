# The real runs of M3-07

Written on 27 December 2026, before the first run.

`frozen.json` holds everything that can change a result: the model and its settings, the prompts, the tools, the limits, the order of the runs, and a checksum of every case, label and file of code. `evals.runs` refuses to run if one of them has changed since, or if this file is not committed.

```
uv run python -m evals.runs freeze docs/m3/runs
uv run --env-file .env python -m evals.runs run docs/m3/runs
uv run python -m evals.tally docs/m3/runs --answers answers/development
```

The second command can be repeated on any day. It goes on where the last one ended.

## Rules, fixed before the results

1. **One run for each case and method.** Whatever it says is final: right, wrong, refused or failed.
2. **A run is made again only if there is no answer** because the free quota of the day ended, Groq could not be reached or had an error of its own (5xx), or the program was stopped. The broken attempt stays, and the next one gets the next number.
3. **Both methods run on a case before the next case begins.** Only cases that both finished are compared.
4. **Groq's free plan only.** There is no other provider in the code. A reply whose limits are not those of the free plan ends the run.
5. **What the model said and what the guardrails let through are scored apart.** A fallback is an answer of the rules and never one of the model.
6. **Unknown token use counts in full.** The limit is 60,000 tokens for one run.

## What is here

| Folder | What it holds | Scored |
|---|---|---|
| `development/` | 20 cases, two methods | Yes |
| `demo/` | The double charge, two methods. It is there to be shown | No |
| `practice/` | A check of the connection on the handwritten `case-001`, before the others | No |

Each file has every request, reply, refusal and wait of one attempt. Only secrets are removed: the key, the account number, and what looks like an email address, a card number or a password.

## After the last run

Added on 28 December 2026. All 42 runs are done, each with one attempt. The results are in [../results.md](../results.md), and the counts in `summary.txt`.

Then the width of a table in `src/evals/tally.py` was corrected, so its checksum is no longer the frozen one. `evals.runs run` therefore refuses this folder now. The code of the runs is in commit `e0b8399`.
