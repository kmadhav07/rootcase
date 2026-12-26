# The Investigator: one hand-written loop (M3-05)

27 December 2026. A loop asks a model, runs the tools it wants, and asks again until there is an answer or a limit. **No model was asked for this step.** It was tested with the saved replies of M2 and with a provider that plays a script.

| File | What it knows |
|---|---|
| `src/rootcase/investigator.py` | The loop, the instructions and the record of a run. No provider, no network |
| `src/rootcase/groq.py` | Groq's free plan: the only module that uses a network. Another provider needs one module like it |
| `src/rootcase/guardrails.py` | What the model may do and see (M3-04), unchanged in what it allows |
| `src/rootcase/report.py` | Shows the answer of the model, or the one of the rules, and always which it is |

## The loop

1. The instructions and the name of the case are sent. The **loop** also offers the seven tools. The **single call** gets the output of the six tools that need no ID, and no tools. Everything else is the same for both.
2. Before each request the guardrails hold back the highest possible use. If it does not fit, the request is not sent.
3. If the model wants tools, they are run and it is asked again. If not, its text is the raw answer.
4. The guardrails check the raw answer. If it does not pass, or there is none, the fixed rules answer.
5. Only then does plain code add the harmed orders. By that time nothing is sent any more.

## What went wrong in M2, and what happens now

| | M2 | Now |
|---|---|---|
| R1 | A tool name came as `metrics<\|channel\|>commentary`, and Groq refused it | The part before `<\|` must be exactly one of the seven names. Then the tool is run and counted. No other name is guessed |
| R2 | A refused request was sent again as it was, and was refused again | A sentence is added that says what was wrong. Only "busy, wait 12 s" sends the same again, because then nothing was wrong with the request |
| R3 | The model did not know that the end was near | Each tool answer ends with the calls and replies that are left. The last request allows only an answer |
| R4 | Thoughts came instead of an answer | They are kept in the record and never read as an answer |

## The record of a run

One JSON file, written again after each step, so a program that dies leaves what it had. An older file is never replaced.

- **Each step:** what came back, the tool and its arguments, time, tokens and cost. Every request can be rebuilt exactly from the record, and a test does so.
- **The raw answer and the guarded one are separate fields.** `outcome` is `answered`, `refused` (there is a raw answer that did not pass) or `failed` (the run ended before there was one). M3-07 can count each apart.
- **Secrets:** the key, the account and personal data are removed before saving, also from raw replies.

## The saved replies of M2, played back

All 18 runs end as they should: 3 answered, 11 refused, 4 failed. **This is a test of the loop and no score of the model:**

- 10 of the 11 refused answers cite records that this model was shown by M2's older tools, and that today's tools do not show. None was made up. The other one cites nothing.
- None of the 4 failed runs gave an answer in M2 either. In one of them the free quota of the day had ended.

## Limits

- **The real Groq was not asked.** The connection was tested against a small server on this computer. The first real run is M3-07.
- **A refused reply is expensive.** Groq does not say what it used, so the highest possible use stays counted: 10,270 to 16,885 of the 60,000 tokens in M2's replies. Two of them late in a run can end it. **A tighter bound was measured and rejected:** the tokens of the last reply and the bytes added since. In 1 of 61 steps of M2, right after a refused reply, Groq counted 2,721 more tokens for 785 more bytes. Nobody knows why, so the full size stays. A test keeps this case. The header with the tokens that are left is no bound either: it often says less than Groq reported.
- The free plan is recognised only by the limits that Groq sends with a reply, so the first request is already sent by then. If they differ, the run ends.
- An accepted answer may still be wrong. It says "NOT checked: whether these records support it" until M3-06.
- Runs are not repeatable: the same request can get another reply. Only the playback is.
