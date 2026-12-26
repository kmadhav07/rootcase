# Answers of the 20 development cases, version 2

**This folder holds the answers.** Investigate a case in `cases/development` before you open its label, its recipe or `attempts.jsonl` here. Never give this folder to an investigator, human or not.

These cases are for building RootCase. They are public, so a good score on them proves little. The M5 benchmark uses other cases.

Version 1 is kept in `labels/development-v1`, `cases/development-v1` and `answers/development-v1`. The number and the size of its releases gave the answers away. Never add up results of the two versions.

## Nothing around the evidence gives the answer away

Every case has two or three releases. Each changes exactly one of the four settings that can bring a fault, one or two dull ones and the build number. How many there are, when they come and which one matters is drawn before it is decided what the case is about. `uv run python -m evals.leaks labels/development cases/development` checks the finished cases for this, and the tests run it on every pull request.

It cannot promise everything. The four harmful values, such as `before_charge`, appear only where they do harm, because in this shop they always do. Harmless values that sound alike, such as `before_payout`, appear too. A reader who has learnt the harmful values from other cases does not need the evidence.

## Who wrote the labels

The program that creates the fault, `evals.development`, also writes the label. That was the user's decision for these 20 cases. The user investigates four of them, one for each fault, before seeing the answer. The result goes into `investigated.md`, also where it differs.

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

This gives another case of the same kind, not the same bytes: customers, pauses and waiting times differ. The time from the fault to the cutoff was drawn between 60 and 150 seconds and is saved in the recipe. The seed is the first one, counted up from 2, whose plans pass the check above.

## What the verdicts mean

- **diagnosed:** the records show the fault at work and the change that began it.
- **healthy:** no customer had an error or waited longer than a second. More customers or a harmless release are healthy.
- **insufficient_evidence:** customers were hurt, but no record shows what began it. In two of these cases the fault was already there when the recording began. In the other two, something outside the shop blocked a table, and the shop cannot know that.

A reader may see *how* a fault works in the first two of these and still not know what began it. RootCase calls that insufficient, because a rollback needs a change to take back. This is a definition, not a fact of nature.

## Limits

- The reference evidence is chosen by code: the change, up to six records that show the fault, and the request metrics just before and after.
- The slow statement, the mail server and the fraud review are simulated waits.
- All cases have the same steady load of 10 customers a second, plus the spikes.
