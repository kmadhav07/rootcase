# AI failures to test against in M3

These failures happened in M2-12 with `openai/gpt-oss-120b` on Groq. Every one is saved as it came, so M3 can play it back without a key or a network. **Nothing here is fixed for the Investigator yet, because it does not exist.** Loop 2 of the M2 experiment handles two of the first six. R7 is a mistake of ours, not of the model.

These are development cases of version 1, in `cases/development-v1`. Passing them shows that a known mistake does not come back. It does not show that the Investigator is good, and the prompt must not be fitted to them.

## Malformed tool calls

| No. | What the model sent | Saved in `docs/m2/quota/` | What M3 must do | In loop 2 |
|---|---|---|---|---|
| R1 | A tool name with a leftover mark, `metrics<\|channel\|>commentary`. Groq answers 400, `tool_use_failed` | `loop-1/…181688-tools.json`, requests 6 to 9; `loop-1/…5d405f-tools.json`, request 8; `runs/…4b9db0-tools.json`, request 7 | Run the tool if the part before `<\|` is exactly one of the tools. Never guess a name that is not on the list. Count the call | Handled |
| R2 | The same refused call four times in a row, because the loop asked the same question again | `loop-1/…181688-tools.json`, requests 6 to 9 | Never send the same request twice after a refusal without changing something | Only through R1 |
| R3 | A tool call when only an answer was allowed. Groq answers 400, "Tool choice is none, but model called a tool" | `loop-1/…5d405f-tools.json`, request 10; `loop-1/…181688-tools.json`, request 11 | Say how many calls are left, and say when there are none. If it still asks for a tool, end with the rules' result, labelled as fallback | Told, but no fallback |
| R4 | Its thoughts instead of a tool call. Groq answers 400, `output_parse_failed` | `runs/…786ab8-tools.json`, request 8 | Treat it like a refused call and go on within the same limit. Never read the thoughts as an answer, although they named the right cause here | **Not handled:** the run ended without an answer |

The model may behave differently on Amazon Bedrock. That has not been tried.

## Wrong deployment blamed

| No. | What was said | What the records show | What M3 must do |
|---|---|---|---|
| R5 | `131831-181688`, both methods: `provider_timeout`, begun by `ev-03672` at 13:19:14. The M0 setup said `provider_timeout` too, but its format had no place for a release (corrected on 27 December 2026) | The fault is older than the release. `ev-00127` is a timeout at 13:18:38, and the window `ev-21330`, which ended at 13:19:06, already has 125 answers 504. The release changed Orders, not Payments. Right answer: `insufficient_evidence` | Not accept a cause that comes after its effect |
| R6 | `132107-4b9db0`, tool loop: `pool_starvation`, begun by `ev-00840` at 13:21:26. The single call named the right release, `ev-03308`, but the same wrong cause | The window `ev-09730`, which ended 16 seconds after that release, has no error and a p95 of 34 ms. The first slow statement, `ev-03341`, came within a second after `ev-03308` at 13:22:07. The statement itself takes over a second, so the cause is `slow_query` | Not accept a release that was followed by healthy windows. Tell a slow statement from a connection that is kept during other work |

Both can be checked by plain code after the model has answered, because the rules in `src/rootcase/rules.py` already ask these questions: was it healthy before, did it begin right after, and did the first sign come later than the release? An answer that fails the check should be shown as not confirmed. It must not lead to a rollback proposal.

## Later knowledge in the input

| No. | What happened | How it was found | What M3 must do |
|---|---|---|---|
| R7 | The model was given the impact and the notes about late records and unsent checkouts. All need records from after the cutoff | The user asked why the impact says 143 and the metrics 142 | Pass every case through `as_known_at_cutoff` before anything is sent, also in the MCP server. Keep `tests/test_known_at_cutoff.py` and add the Investigator to it |

If the Investigator needs a customer count, it has to be a second one, made only from what had arrived by the cutoff. PLAN.md section 5 says so since 27 December 2026.

## How to use them

1. Play back the saved replies in place of the provider, as `tests/test_llm_quota.py` does.
2. Assert the behaviour in the column "What M3 must do", and no wording of the model.
3. Keep the files as they are. A new failure gets a new number.
