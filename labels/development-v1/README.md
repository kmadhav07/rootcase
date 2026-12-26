# Answers of the 20 development cases, version 1

**Replaced on 26 December 2026. Kept as history, unchanged.** An independent reviewer found that the shape of the releases gave the answers away. Releases with a fault were bigger: all 10 with five changes were the faulty ones. And "four releases, or one with five changes" told the known faults from the rest in 20 of 20 cases, without a look at any log.

The harmed lists, the user's investigations and the answers of all methods are right for these cases and stay as records. Their scores must not be mixed with version 2, and they say even less about quality than was thought. We found no sign that a method used the leak. The rules never read what a release changed, and no saved AI reply mentions its size.

`uv run python -m evals.leaks labels/development-v1 cases/development-v1` shows the leak. The generator that made these cases is in the commit `19b9778`. What follows was written then, with the old folder names.

**This folder holds the answers.** Investigate a case in `cases/development` before you open its label, its recipe or `attempts.jsonl` here. Never give this folder to an investigator, human or not.

These cases are for building RootCase. They are public, so a good score on them proves little. The M5 benchmark uses other cases.

## Who wrote the labels

The program that creates the fault, `evals.development`, also writes the label. That was the user's decision for these 20 cases. The user investigates four of them, one for each fault, before seeing the answer. The result is in `investigated.md`, also where it differs.

## What is here

| File | What it says |
|---|---|
| `recipes/01.json` to `20.json` | What happens and when, made from a fixed seed |
| `case-….json` | The label: verdict, cause, trigger, records that prove it, and the harmed orders by the ledger and k6 |
| `attempts.jsonl` | Every try. A capture that was not used is listed with its reason |

## Make one again

```
uv run python -m evals.development make labels/development/recipes/07.json --cases /tmp/cases --labels /tmp/labels
```

This gives another case of the same kind, not the same bytes: customers, pauses and waiting times differ. The time from the fault to the cutoff was drawn between 60 and 150 seconds and is saved in the recipe.

## What the verdicts mean

- **diagnosed:** the records show the fault at work and the change that began it.
- **healthy:** no customer had an error or waited longer than a second. More customers or a harmless release are healthy.
- **insufficient_evidence:** customers were hurt, but no record shows what began it. In two of these cases the fault was already there when the recording began. In the other two, something outside the shop blocked a table, and the shop cannot know that.

A reader may see *how* a fault works in the first two of these and still not know what began it. RootCase calls that insufficient, because a rollback needs a change to take back. This is a definition, not a fact of nature.

## Limits

- The reference evidence is chosen by code: the change, up to six records that show the fault, and the request metrics just before and after.
- The slow statement, the mail server and the fraud review are simulated waits.
- All cases have the same steady load of 10 customers a second, plus the spikes.
