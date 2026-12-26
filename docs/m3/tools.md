# Evidence tools (M3-02)

27 December 2026. Seven read-only tools in `src/rootcase/tools.py`. The MCP server (M3-03) and the investigator (M3-05) both use them. They know no AI provider and add no dependency.

| Tool | Argument | Answer |
|---|---|---|
| `metrics` | `service` | Rows in order of time, with the revision |
| `logs` | `service` | Kinds of messages, errors first: how many, first, last, range of each number |
| `traces` | `service` | Kinds of requests, and every step of the slowest one |
| `deployments` | `service` | Releases and what each changed |
| `runbooks` | `topic` | General advice. No evidence, no setting of the shop |
| `impact` | none | "Not measured" for a sealed case |
| `record` | `id` | One record with its fields |

```python
tools = EvidenceTools(case)
output = tools.call("logs", {"service": "orders"})
output.text, output.evidence_ids, output.refused
```

## What it guarantees

- **Nothing from after the cutoff.** `EvidenceTools` applies `as_known_at_cutoff` itself, so no caller can forget it. It also leaves out any record dated after the cutoff. Two different futures give the same output from every tool and for every record.
- **`evidence_ids` are exactly the records in the text,** also after a cut. M3-04 will check citations against them. That proves only that a record was shown, not that it supports a diagnosis.
- **At most 4,000 bytes for one output.** A cut output says how many lines are missing.
- **Fixed names and arguments.** Anything else is refused in words, without repeating what was sent. An ID is looked up in the case and never used as a path.
- **The same case always gives the same text,** whatever the order of the file.
- Captured text stays on its line, in plain ASCII. Marking it as data for a model is part of M3-04.

## Size, compared with M2

All summaries together, for the 20 development cases ([tools.txt](tools.txt)):

| | M2 | M3 |
|---|---:|---:|
| Characters | 172,012 | 98,974 (42% less) |
| Records cited by the rules that are shown | 131 of 142 | 141 of 142 |
| Outputs that were cut | none | none |
| List of tools, sent with every request | 1,323 | 1,850 |

The one record that is not shown says that the database was fast before the trouble.

## Limits

- **Characters are not tokens.** Whether the free quota is enough is measured with real runs in M3-07.
- **Smaller does not mean better answers.** No model has used these tools yet.
- The summaries were designed after looking at these 20 cases, so 141 of 142 is no measure for new ones.
- A summary hides things: the traces show the steps of the slowest request of each kind, and the others only through `record`.
- `record` shortens a single value of more than 900 characters, and cuts a record of more than 4,000 bytes. Both say so.
- The three handwritten cases have four metric rows dated 0.1 or 0.2 seconds after their cutoff. The tools leave them out, `rootcase replay` still shows them.

## Do it again

```
uv run pytest tests/test_tools.py tests/test_known_at_cutoff.py
uv run python spikes/llm_quota/sizes.py cases/development
```
