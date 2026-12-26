# RootCase

RootCase will turn an alert into a cited diagnosis and an honest count of affected customers.

**It is still being built.** Today it can replay a recorded incident and report on it with fixed rules, which know one kind of fault. No AI is used yet. [docs/PLAN.md](docs/PLAN.md) is the full plan, and [acceptance.json](acceptance.json) shows what is done in the current milestone.

## Replay an incident

You need [uv](https://docs.astral.sh/uv/). You do not need Docker, an API key or an account.

```
git clone https://github.com/kmadhav07/rootcase.git
cd rootcase
uv run --no-default-groups rootcase replay cases/case-001
```

It prints the time window, the evidence in the order it was captured, the affected orders and the known gaps. Try to find the cause yourself before you go on: the report and `labels/` give answers.

```
uv run --no-default-groups rootcase report cases/case-001
```

The report gives a verdict, the evidence for and against it, what is still unknown, and the records it rests on. If the evidence is not enough, it says so. `cases/case-003` is an example.

A case that was changed after sealing is refused: a changed byte, a missing or extra file, a wrong item count. This catches damage, not fraud. Someone who also rewrites `manifest.json` is not caught, and neither is a changed word in the manifest's own text.

## Start the shop

The shop is the small system that RootCase will investigate. So far it can take a checkout: Orders saves the order, then Payments charges a made-up card. If an answer gets lost or a service crashes, sending the same checkout again never charges twice. You need Docker.

```
docker compose up -d --wait
uv run python -m shop.database
uv run uvicorn shop.orders:app --port 8001
uv run uvicorn shop.payments:app --port 8002
```

Run the last two in separate terminals, and send a checkout from a third:

```
curl http://127.0.0.1:8001/checkout -H 'Content-Type: application/json' -d '{"customer_id": "customer-1", "checkout_key": "key-1", "amount_minor": 49900, "currency": "INR", "card": "test_ok"}'
```

Send it twice: you get the same order, and the card is charged once. The card `test_declined` is refused. You can also use the form at <http://127.0.0.1:8001/docs>. Everything listens on your own computer only. The database has no passwords, so use it for test data only.

`docker compose down -v` stops the containers and deletes the shop's data.

## Capture a run

You also need [k6](https://k6.io), which sends the checkouts.

```
uv run python -m shop.capture
uv run python -m shop.capture --revision pay-r3 --at 60
```

Each command starts a shop of its own, sends 10 checkouts a second for 150 seconds and removes the shop again, also after Ctrl-C. The second one switches Payments to another revision after 60 seconds. The result is a folder in `captures/`.

Seal it as a case, and then ask for a report:

```sh
uv run python -m rootcase.seal captures/capture-...
uv run rootcase report cases/case-...
```

A capture that lost a record is rejected, with the reason in `captures/rejected.jsonl`. The report lists every harmed order. To check that list against the provider's ledger and against what each simulated customer saw: `uv run python -m evals.check_impact CAPTURE CASE`.

## Run the checks

Start Docker first, because some tests use the real database. The capture tests also need k6.

```
docker compose up -d --wait
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

## Where things are

| Folder | What it holds |
|---|---|
| `src/shop` | The shop: Orders, Payments and the database schema |
| `src/rootcase` | The investigator. It never imports the other two packages |
| `src/evals` | The benchmark that will score diagnoses |
| `cases` | Recorded incidents |
| `labels` | Answers to the practice incidents, kept away from the investigator |
| `tests` | Automated tests |
| `docs` | The plan and the results of each milestone |
| `spikes` | Throwaway experiments from the first milestone, kept as evidence |

## License

[MIT](LICENSE)
