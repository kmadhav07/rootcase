# M2-08: how large a case may be

26 December 2026, written before a development case was captured.

**Limit: 60,000 bytes for `evidence.jsonl`.**

## Why this number

| Step | Value | Source |
|---|---:|---|
| Tokens per case-run, both LLM methods, in the row chosen for the benchmark | 25,000 | [quota.md](../m0/quota.md), row 1 |
| Kept for the question, the tool list and the answers | 3,000 | An assumption |
| Characters in one token of this evidence | 2.7 | [llm-trial.md](../m0/llm-trial.md) |
| 22,000 tokens x 2.7 | 59,400 | Rounded to 60,000 |

So reading every line of a case once still fits the row. The evidence is ASCII almost everywhere, so a byte is a character.

A real capture of 150 seconds gave 2,351,047 and 2,948,626 bytes in M1. That is 40 to 50 times too much. The practice cases have 11,348 to 14,017.

## What this limit does not do

- **It does not promise 25,000 tokens.** The tool loop sends the conversation again with every request, so its cost depends on the size of each tool output. M2-12 measures it, and M3 sets a limit for each tool.
- **It does not cover `impact.json`.** That file lists every harmed order and is never shortened.

## What is kept

1. All metrics and all deployments. The metrics and the impact are worked out from every record, before anything is left out.
2. A sample of customers, each with the logs and traces of all their attempts. Half a story could hide a double charge.

Customers are put into groups by two things only: the highest HTTP status they got, or none, and whether an answer took a second or longer. One customer is taken from each group in turn, until nothing more fits. Within a group the order is the first, the last, the middle, and then the middles of what is left. There is no chance in it, and no rule looks at a revision, a setting, a message or a span inside the request.

**The mix is not the real one.** Every group gets its turn, so a rare kind of answer looks common: in one capture 3% of all answers were declined cards, but 38% of the sample. The metrics have the true shares, and the known gaps of each case say so.

The known gaps of a case say how many logs and traces were left out. Evidence keeps the number it had among all records, so the numbers of a case have holes.
