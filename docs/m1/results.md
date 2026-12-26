# M1-12: the whole path on the Mac

26 December 2026. MacBook Air M1, 8 GB.

**Result: not finished.** The 15-minute memory test has not been run yet. Everything else is below.

To run it: restart the Mac, open only Docker and a terminal, and then

```
docker compose stop
PYTHONPATH=spikes uv run python -m memory_test.real
```

## Two new captures, from checkout to report

Made in a clean clone of commit `af1f803` with the commands of the README, one after the other. The thresholds of the rules were merged before (`788d76b`) and not changed. Each capture was made once, and none was thrown away.

| | Healthy | Slow revision |
|---|---|---|
| Command | `shop.capture` | `shop.capture --revision pay-r3 --at 60` |
| Verdict | `healthy`, right | `diagnosed`, `provider_timeout`, started by the deployment of `pay-r3`, right |
| Checkouts sent | 1,499 | 1,499 |
| Answers 201 / 402 / 504 | 1,439 / 60 / 0 | 1,045 / 38 / 416 |
| Late records, left out and counted | 17 | 151 |
| Report | [healthy.txt](reports/healthy.txt) | [slow-revision.txt](reports/slow-revision.txt) |

The statuses count finished requests only. One request of the first capture and 16 of the second were still open at the cutoff.

The slow report also cites two requests against the diagnosis. Both are exact ties: Orders gave up after 2,001 and 2,002 ms, and Payments needed 2,001 and 2,002 ms. The lookup then found the charge, so both customers got their confirmation. The other 408 timed-out requests with a known answer show Payments answering later than Orders waited.

## The ledger, checked without the project's code

`jq -r .operation_id ledger.jsonl | sort | uniq -d` prints nothing for either capture, and neither does the same command for `.amount_minor`, which is different for every checkout. Both ledgers have 1,439 charges: 1,499 checkouts less the 60 with a declined card. So everyone who got a 504 with a good card was charged once, although the shop could not confirm it.

## A separate reviewer

A reviewer with fresh context and no edit tools ran the payment and sealing checks in the clean clone and tried to break them. It was an AI agent, not a person.

- **Payments: holds.** 50 tests passed. It also killed Payments between saving the outcome and saving the charge: the checkout answered 504, nothing was in the ledger, and the retry charged once.
- **Sealing: one defect found, now fixed.** 55 tests passed. With its own code it recomputed the checksums, the late records and the rates, error counts and percentiles of both real cases, and all matched. Then it ran two sealers on one capture at the same time, and one published the half-written folder of the other. Sealers now wait for each other, and `test_two_sealers_at_the_same_time_cannot_mix_their_files` failed before the fix.

It also pointed out these limits, which stay:

- A changed word in the manifest itself, such as an emptied list of known gaps, is not noticed. Checksums cannot protect the file that holds them.
- If a service restarted and every record of its first run got lost, the gap check would not see it. Captures never restart a service today. This must be solved before a fault in M2 does.
- The file length may be read up to 0.5 seconds after the cutoff.
- A power cut while sealing is not covered, only a killed process.

## Known limits

- One capture of each kind is a check, not a measurement. M5 measures.
- The rules were written by someone who knew the fault. Only M5 has unseen faults.
- Affected orders are not counted yet. That is M2.
