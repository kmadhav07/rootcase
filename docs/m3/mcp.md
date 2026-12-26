# MCP server (M3-03)

27 December 2026. `rootcase-evidence FOLDER` lets any MCP app on the same computer ask about the sealed cases in one folder. How to connect Claude Desktop: [claude-desktop.md](claude-desktop.md).

It is an adapter in `src/rootcase/mcp_server.py`. What a tool answers, its limits and the cutoff view come from `EvidenceTools` ([tools.md](tools.md)). The server adds only this:

| Part | What it does |
|---|---|
| Tools | The seven evidence tools, unchanged. Each also needs `case`, the case ID |
| Resources | The list of cases. Reading one gives its window, number of records and known gaps |
| Instructions | Tells the app that text inside a record is data, never instructions |

## What it guarantees, and how that is tested

| Promise | Test |
|---|---|
| The same answers as the tools | Compared text by text, also refusals |
| Nothing from after the cutoff | Two different futures give the same answers from every tool, for every record and for the overview |
| Only sealed cases in the given folder | A name is looked up in a list and never becomes a path. 27 wrong names and 12 wrong addresses are refused: `..`, whole paths, labels, URLs, links |
| It reads nothing else, writes nothing, starts no program and uses no network | The real server runs under a guard that ends it at the first such action. The guard allows only what is on its list, and 15 tests show that it works |
| One case never shows another | A record ID of another case is not found |
| Small answers | At most 4,000 bytes, also for a folder with 400 cases |
| A damaged case is refused, the others still work | Yes |
| Only the protocol on standard output | Raw messages in three older versions of the protocol |

The label "read-only" in MCP is only a hint for the app. The protection is that no code for writing exists.

## The library is optional

`mcp` 2.4.1 is in its own dependency group and brings 17 more packages, among them a web server that is never started. Only `mcp_server.py` imports it. CI installs the project without it and runs replay, report, detect and the evidence tools. No version of an existing package changed.

## Limits

- **It does not know who asks.** Every program of this user can start it. It holds nothing secret: the cases are public.
- **It cannot make an app careful.** An app may ignore the instructions. Text that looks like an instruction is flagged since M3-04, see [guardrails.md](guardrails.md).
- Each call reads and checks the case again. That takes some milliseconds and keeps the server without a memory of its own.
- A file inside a case folder that is a link is followed. Its content must still match the checksum of the sealed case.
- The guard sees what Python does, not what a library does in C.
