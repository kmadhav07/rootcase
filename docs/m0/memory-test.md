# M0-09: memory test

26 December 2026 (25 December in UTC, as the records show). MacBook Air M1, 8 GB.

**Result: pass.** The planned setup ran for 15 minutes and used no swap at all.

## Setup

- Mac restarted, Chrome and the editor closed. Docker at 2 GB and 4 CPUs.
- In Docker: PostgreSQL and the OpenTelemetry collector. Directly on the Mac: two small placeholder FastAPI services, and k6.
- Load: 10 checkouts a second. Each one writes to the database, calls Payments and sends traces.

## Result

| Check | Limit | Measured |
|---|---|---|
| Swap growth over 15 minutes | 100 MB | 0 MB |
| Containers killed or restarted | 0 | 0 |
| Checkouts finished | 9,000 | 9,001, none failed or dropped |
| Spans saved by the collector | 36,000 | 36,004 |
| Swap samples, 30 seconds apart | 31 | 31 |

macOS reported normal memory pressure in every sample, and free memory never fell below 54%.

## Memory used

| Part | Highest |
|---|---:|
| Docker, as seen by the Mac | 1,790 MB |
| PostgreSQL, inside Docker | 37 MB |
| Collector, inside Docker | 49 MB |
| Orders | 72 MB |
| Payments | 68 MB |
| k6 | 45 MB |

Docker did not use its own swap either. Processor use per sample is in `samples.jsonl`.

## Limits of this result

- **Provisional.** The services are placeholders. Repeat it with the real ones in M1.
- Containers were sampled every 30 seconds, so a short peak could be missed.
- The Mac was freshly restarted and nearly empty. In a one-minute rehearsal a few minutes after the restart, Docker took about 3,200 MB, so its share varies.
- Before the restart the same Mac had about 12 GB of swap in use. For captures and demos, close Chrome and the editor first.

## Run it again

```
uv run --group memory-test python spikes/memory_test/run.py
```

It refuses to start on an unprepared Mac, and saves each run in a new folder in `memory-test/`.
