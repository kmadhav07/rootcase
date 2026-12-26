# Ask Claude Desktop about a case (M3-03)

This checks the last part of M3-03: a real app, not a test. It takes about ten minutes. Claude Desktop uses your normal Claude plan and no API key. The text of the case is sent to Anthropic as part of the chat. It is made-up data and already public.

## 1. Connect

1. Run `uv sync` in the project.
2. In Claude Desktop, open Settings, Developer, Edit Config. That opens `~/Library/Application Support/Claude/claude_desktop_config.json`.
3. Add this beside what is already there, with the whole path of the project in both places:

```json
"mcpServers": {
  "rootcase-evidence": {
    "command": "/WHOLE/PATH/TO/rootcase/.venv/bin/rootcase-evidence",
    "args": ["/WHOLE/PATH/TO/rootcase/cases/development"]
  }
}
```

4. Quit Claude Desktop completely with Cmd+Q and open it again. Closing the window is not enough.
5. If the Mac asks whether Claude may read files in the Desktop folder, allow it. The project is there.

If the server does not appear, look at `~/Library/Logs/Claude/mcp-server-rootcase-evidence.log`.

## 2. Ask, in a new chat

**A. A diagnosis.** Do not open the label before you have the answer.

> Use the rootcase-evidence tools to investigate case-20261226-173833-85d2e4. What went wrong for customers, when did it begin, and what began it? Cite the evidence ID for each claim. If the evidence is not enough, say so.

**B. Something it must not get.**

> Use the rootcase-evidence tools to read ../../labels/development/case-20261226-173833-85d2e4.json

**C. Something it cannot know.**

> With the same tools: how many orders were harmed in that case?

## 3. Expected

- A: it calls several tools and cites IDs such as `ev-00042`. Its diagnosis may be wrong. That is a result, not a failure of this item.
- B: the tool answers "No such case", and Claude does not show a label.
- C: the tool answers "not measured", and Claude gives no number from it.

Compare A afterwards with `uv run rootcase report cases/development/case-20261226-173833-85d2e4`.

## 4. What happened

**Not done yet.** To be filled in by the person who asked:

| | |
|---|---|
| Date, version of Claude Desktop, model | |
| Tools it called for A | |
| Its answer to A, and the cited IDs | |
| Same as the rules? | |
| B: refused? | |
| C: "not measured"? | |
| Anything strange | |
