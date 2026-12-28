# RootCase: the plan

26 December 2026. This merges the 24 December plan with the agents, MCP, guardrails and AWS upgrade. Build from this file only.
**Status:** M0 and M1 are finished, and M2 is in progress. `acceptance.json` shows exactly what is done.

**What it is:** when payments break, RootCase finds the cause with cited evidence, counts the customers who were harmed, and proposes three things for a human to approve: going back to the last good release, a repair for each harmed order, and a tested code fix. All payments are simulated.

**Success:** a stranger opens a public link and watches an incident from alarm to approval. They can also clone the repo, replay an incident and rescore the benchmark, with no API key and no payment.

**Limits:** one person, 15–20 hours a week, MacBook Air M1 with 8 GB. No spending beyond the AWS free-plan credits (section 9).

**What is different:** other tools already investigate incidents and open fix pull requests, for example Aurora [17] and HolmesGPT [18]. RootCase adds repairs for harmed customers and published measurements of when it is wrong. The search for similar tools was short, so repeat it before claiming to be first.

**The main demo incident:**
1. A new release makes Orders use a fresh payment ID each time a customer retries.
2. Payments becomes slow. Customers see an error and press Pay again. Some are charged twice.
3. An alarm fires. RootCase finds the release that caused it and cites the evidence.
4. A human approves going back to the previous release, so nobody else is harmed.
5. Plain code lists every harmed order. Refunds are proposed for the extra charges. One agent proposes a tested code fix.
6. A reviewer agent tries to prove both wrong. A human approves. Each refund runs once, and the ledger is checked again.

**Central rule (from the review):** old evidence can explain a past incident. It can never authorise a present change.

## 1. Verdict on the architecture review

### Accepted

| Point | Why it is right |
|---|---|
| Approval can expire in flight | A real hole in v4. Its target checked operation ID and generation, but not expiry |
| Replay, live and recovery are separate modes | Stops an archived case from triggering a change |
| Case format defined before capture | Everything else depends on it |
| "Was harmed" and "current state" are separate facts | An order can be affected and later completed |
| 20 of 20 probes, not 20 eventual successes | Unlimited retries prove nothing. Its probability figures are correct |
| Unseen cases are two families, not proof about all new failures | Honest claim |
| Invalid captures are logged, not silently dropped | Dropping hard cases would bias results |
| A real pilot outranks a second self-made demo | Better FDE evidence |

### Corrected

| Review says | Problem | Final decision |
|---|---|---|
| Check "trusted time" after locking the record | PostgreSQL's `now()` is fixed when the transaction **starts** [1]. If it then waits for the lock, an expired approval still looks valid | Lock first, then compare with `clock_timestamp()` |
| Store "first observed time" on all evidence | OpenTelemetry logs have that field. **Trace spans do not** [2] | Define "observed" by position in the capture file (section 3) |
| Verify rotation sequence | Rotated files are named by time, not numbered, so a missing file leaves no visible gap [3] | One unrotated file per short case, plus sequence numbers added by each service |
| Drain buffers at cutoff | Draining pulls in data that arrived after the cutoff | Freeze first, then drain only to check for loss |
| Control schema, cancellation protocol or a merged control database | Too much machinery, or it removes the network boundary the crash tests exist to prove | A short-lived signed approval ticket (section 5). Repairs move money, so it stays |
| 20 or 44 probes | Local probes cost nothing | 60. A 5% residual fault escapes about 4.6% of the time, a 10% fault about 0.2% |
| Define the AWS slice in M0 | It has no effect on M0–M3 | Define it in M3b (section 9) |
| Give the single call the agent's evidence on disagreements | Extra quota for an exploratory result | Only if quota remains |

**Scope warning:** each review round added correct details, but also work. This plan marks what is required and what waits.

## 2. What the research changes

Sources are Anthropic's published engineering posts, two root-cause papers and PagerDuty's write-up. They show published practice, not everything these teams do internally.

| Finding | Effect on RootCase |
|---|---|
| Start with the simplest design and direct API calls. Frameworks can hide prompts [4] | The Investigator and Fixer loops are written by hand, so every prompt is visible. LangGraph only connects the agents |
| In a 90-case study, simple setups beat hand-designed RCA agents [5] | One investigator is the baseline. Extra roles stay only if they beat it in M5. The authors note they did not prove the cause |
| Same study: agents used about 90K to over 2M tokens per case, mostly cached | Measured in M0: at most 21,397 per practice case, both methods. Measured again in M2 on real captures: up to 28,910 uncached, on 7 of 20 cases |
| Same study: one weaker model scored 62%, 69% and 76% on three identical passes | One pass can mislead. Repeat the important cases |
| Evals can start with 20–50 tasks. Each needs a reference solution. Include cases where the right answer is "nothing wrong" [6] | 52 cases are enough. Prove every case is solvable from its evidence |
| Grade the result, not the exact steps. Read the transcripts [6] | No scoring of tool order. Read every failed run |
| Evals near 100% only detect regressions [6] | Known faults become the regression set. Unseen faults measure capability |
| Agents praise their own work. A separate, skeptical evaluator is easier to tune, yet still too lenient at first [7] | Separate verifier that runs the system and must show evidence |
| The evaluator is worth its cost only on tasks the model cannot do reliably alone [7] | Use it on risky milestones, not every edit |
| Agree what "done" means before coding [7]. Track features in JSON, one at a time [8] | `acceptance.json` per milestone, written first |
| Most coding work has few truly parallel parts [9] | One worker by default |
| PagerDuty labels evidence direct or circumstantial [10] | Add that field to every citation |

## 3. Architecture

```mermaid
flowchart LR
    subgraph Capture
      K[k6 constant rate] --> O[Orders]
      O --> P[Payments simulator]
      O & P --> D[(Shop DB)]
      O & P --> C[Collector]
      C --> F[Sealed case]
      D -->|reporting views| F
    end
    subgraph Investigate
      F --> X[Detector] --> R[Rules]
      F --> M[MCP server, read-only]
      X --> I[Investigator] <--> M
      R & I --> S[(RootCase DB)] --> U[Incident page]
    end
    subgraph Recover
      S --> RB[Rollback proposal] --> G
      S --> CR[Customer repair] & FX[Fixer]
      FX & CR --> RV[Reviewer] --> G[Guardrails] --> U
      U -->|approve fix| PR[Human merges pull request]
      U -->|approve rollback or repairs| W[Worker]
      W -->|signed ticket| O & P
      W --> V[Fresh checks]
    end
```

| Role | Job | Can it change anything? |
|---|---|---|
| Investigator | Finds the cause through the MCP tools | No |
| Fixer | Writes a failing test, then loops until the code passes | Only a copy of the shop's code in a sandbox |
| Customer repair | Proposes a repair for harmed orders the rules cannot decide | No |
| Reviewer | Sees evidence, diff and test results, not the other agents' reasoning, and tries to prove them wrong | No |

**Plain code counts the harmed customers, never an agent.**

**Who controls what:** LangGraph passes work between agents. On AWS, Step Functions handles waiting, approval and retries. The Fixer's loop follows the ideas of mini-swe-agent [19] (MIT, credited in the README).

**Stack:** Python 3.12, uv, FastAPI, HTMX, PostgreSQL, OpenTelemetry collector, k6, Pytest, Ruff.
**Added later, not before their milestone:** MCP Python SDK (M3), LangGraph (M4), Terraform and AWS (M3b).
**Packages:** `shop`, `rootcase`, `evals`, and from M4 `recovery` (Fixer, Customer repair, Reviewer, worker). `rootcase` may not import the others, and CI enforces it. `recovery` reaches the shop only over HTTP or as source files in the sandbox. The new libraries are optional installs, so replay works without them.

**Not building:** Redis, Kafka, Kubernetes, Next.js, vector search, RAG, generated SQL, a workflow builder. Prometheus and Jaeger are optional demo extras.

### MCP server (M3)

One local, read-only server, `rootcase-evidence`, offers the investigation tools in section 5. The Investigator uses it, and so can any MCP app, such as Claude Desktop.

- It has no write tools. Pull requests and repairs only go through approval.
- MCP's read-only label is a hint, not protection [20]. It reads sealed cases as files, and in live mode it uses a database role that cannot write.
- It never serves labels, and it is not exposed on the internet.

### Modes

| Mode | Input | Can it change anything? |
|---|---|---|
| Replay | Sealed case | No. It has no recovery code or credentials |
| Live read-only (M4) | Fresh snapshot of the registered shop | No |
| Recovery (M4) | Active incident plus approval | Runs an approved rollback and approved repairs in the simulated shop, and opens a pull request |

### Two kinds of fault

| Kind | What it is | Used for |
|---|---|---|
| Settings fault | A revision in `shop/revisions.py`, switched while the shop runs | Diagnosis cases (section 6) |
| Code bug | A small patch applied to a copy of `src/shop` | The Fixer and the main demo incident |

A settings fault ends with the approved rollback in section 5, so there is no code to fix. **The Fixer therefore needs code bugs.** Patches and their hidden tests live with the private labels, never inside `rootcase` or a case. The held-out ones stay out of the public repo until scoring is complete.

### Sealed case

| Part | Contents |
|---|---|
| Manifest | Schema version, case ID, environment instance, start, cutoff, checksums, item counts, known gaps |
| Evidence | ID, source, event time, service, revision, redacted payload |
| Impact | Cohort rule, as-of time, counts by state and currency. **Version 2 (M2)** adds the list of harmed order IDs with state, amount and currency. No customer IDs |
| Private label | Mechanism, trigger, expected verdict, reference evidence. **Stored outside the investigator's reach** |

**Sealing, in order:**
1. At cutoff, record each file's length and keep complete lines up to that point. This is what RootCase could have known.
2. Let the collector finish. Check every service's sequence numbers in the full file.
3. If something never arrived, reject and log the capture. If it arrived after cutoff, it is late, not lost.
4. Write checksums, then rename the finished folder into place.

A span is exported only when it ends, so requests still hanging at cutoff have no trace. Services must log "started" events.

## 4. Orders and customer impact

- Unique key per customer and checkout, with a payload fingerprint. Same key with a different payload is rejected.
- Save the order and payment operation ID before calling the provider. After a timeout, look up that operation before charging again.
- Payment events are append-only. The simulator keeps its own charge ledger for checking.
- Log each request before it needs a database connection.

**Fact 1, was it harmed?** A technical failure or missed deadline occurred during the window. Card declines and malformed requests do not count.

**Fact 2, state at cutoff** (first match wins, 30-second starting deadline):

| # | Condition | State |
|---|---|---|
| 1 | Charged twice, or confirmed without a charge past the deadline | Needs reconciliation |
| 2 | Charged, unconfirmed past the deadline | Charged but unconfirmed |
| 3 | Charged and confirmed | Completed |
| 4 | Declined by a business rule | Declined |
| 5 | Definitive technical failure | Failed |
| 6 | No outcome past the deadline | Stuck |
| 7 | Within the deadline | In progress |

- A logged request without an order row is **"not confirmed saved"**. Call it rejected only when an explicit failure proves it.
- The deadline runs from the first attempt and does not reset on retry.
- Count k6 dropped iterations separately. They never reached the shop.
- Report currencies separately. Never call the total lost revenue.

### What the shop must add first

Found on 26 December 2026 by checking the code against this plan. None of it is needed in M1.

| Missing today | Why it is needed | When |
|---|---|---|
| A charge does not say which order it is for | A second charge with a new operation ID cannot be linked to its order. Send the order ID with each charge and keep it in the ledger | M2 |
| Orders does not record when its state changed | "State at cutoff" cannot be worked out afterwards | M2 |
| A capture saves the ledger without times, and does not save orders | Impact needs both, as they were at the cutoff | M2 |
| k6 sends each checkout once | Double charges come from customers who retry | M2 |
| `orders.state` has no failed state | Section 4 needs to tell "failed" from "still pending" | M2 |
| No refunds | Add an append-only refunds table. Never edit the ledger | M4 |

Changing a table means recreating the database (`docker compose down -v`), because `schema.sql` never alters an existing one. Practice cases stay on version 1 and must still load.

## 5. Investigation, recovery and guardrails

### Investigation

- Output: verdict (`diagnosed`, `healthy`, `insufficient_evidence`), up to three causes (known ID or `other` with a description), evidence for and against, direct or circumstantial, missing checks, next step.
- Tools: metrics, traces, logs, deployments and diffs, runbooks, impact as known at the cutoff. No shell, SQL or URLs. Log text is data, never instructions.
- **An investigator sees only what had arrived by the cutoff,** also through the MCP server. The harmed list of a sealed case also uses records that arrived later. It is counted by plain code, shown in the report, and never given to a model. Until there is a separate count made only from what had arrived by the cutoff, the impact tool answers, for a sealed case, "not measured". M2 found this: 7 of 4,421 harmed orders were known only from later records.
- **Tools return summaries,** such as the top changes, not raw rows. This decides whether the free quota is enough.
- Hard caps on calls, tokens, time and bytes. Unknown evidence IDs are rejected. If the LLM fails, show the rules result labelled as fallback.

**Order in M4: stop the harm, then repair the customers, then fix the code.** Refunding while new customers are still being harmed would never finish.

### Rollback (M4)

Plain code proposes it when the diagnosis cites a deployment as the trigger. It is a simulated revision switch, and it follows the same approval, ticket and worker steps as a repair (below), with these differences:

1. The proposal names the service, its current and target revision, and its generation, a number that rises with every switch.
2. The service checks the generation while it holds the lock. If anyone has switched since the proposal, also to another revision and back, it refuses.
3. Afterwards the same checks as for a code fix decide whether the shop is healthy. The orders that were already harmed stay harmed until they are repaired.

### Code fix (M4)

1. The Fixer first writes a test that fails for the diagnosed reason. If it cannot, it reports its findings and stops. It does not guess.
2. It then edits and tests in a loop. Commands run in a container with no network and no credentials, on a GitHub Actions runner. Model calls happen outside the container.
3. Hard caps on steps, cost and time. Stop after 3 badly formatted replies in a row. Save the full history after every step.
4. If a test or the Reviewer fails it, the reason goes back to the Fixer, at most 3 attempts.
5. RootCase opens a pull request. **It never merges one.**

**The fix works only if all of these hold** when the same fault is replayed against the fixed code: 60 of 60 fresh probes of the failed input type, with new keys; three 30-second windows with at least 100 requests each, errors at most 5% and p95 within twice the healthy reference. Missing telemetry or an overloaded generator means *inconclusive*, not fixed.

### Customer repairs (M4)

| State at cutoff (section 4) | Proposed repair |
|---|---|
| Charged twice | Refund the extra charge |
| Charged but unconfirmed | Confirm the order, or refund it |
| Confirmed without a charge | Ask a human |
| Stuck | Look up the payment operation. Still unclear: ask a human |
| Failed, not charged | No money to return. List it for contact |
| Completed, declined, in progress | None |

Rules propose first. The Customer repair agent handles only the orders the rules cannot decide. If it adds nothing in M5, remove it.

**The sealed case says who to check. It never authorises the repair.** The order and ledger are read again at the moment of the change.

1. The proposal names the shop instance, incident, order, action, amount, currency and expiry.
2. A second test user approves. Approval, audit entry and job commit together.
3. The API signs a ticket holding those fields, valid for two minutes. The worker cannot alter it. If it expires unused, a new approval is needed.
4. The shop, in one transaction: lock the record; verify the signature; check `clock_timestamp()` against expiry; check that the order and ledger still need this repair; save the operation and the change.
5. A repeated ID with the same payload returns the saved result. A different payload is a conflict.
6. The worker completes a job only if it still owns the lease. An unclear result blocks further changes and escalates.
7. **Cancelling** works until the ticket is sent. After that, it is bounded by the two-minute expiry. The page must say so.
8. Afterwards, compare orders with the ledger again and report whatever is still unresolved.

### Guardrails

| Where | Rule | From |
|---|---|---|
| Input | Remove personal data and secrets. Log text is data; flag instructions hidden in it | M3 |
| Tools | Fixed list, checked arguments, caps on calls, tokens, time, bytes and cost | M3 |
| Output | Every cited evidence ID must exist | M3 |
| Code | A fix may not touch payment limits, permissions, CI or the tests that judge it. Limit its size and scan it for secrets | M4 |
| Money | A refund never exceeds what the ledger shows was charged and not yet refunded, and only for an order on the harmed list | M4 |
| Action | Human approval that expires. Each repair runs once | M4 |

These are plain code, not a model's opinion. Bedrock Guardrails is an optional second check for hidden instructions in M3b, and is measured separately.

## 6. Evaluation

**Questions:** does an LLM find anything that simple rules cannot? Does a team of agents beat one? How often is a confident fix or repair wrong?

### Diagnosis

| Held-out group | Cases | Role |
|---|---:|---|
| Known: pool starvation, slow query, validation regression, provider timeout | 24 | Regression check |
| Unseen: two mechanism families, 6 each | 12 | Capability check, reported per family |
| Healthy, including spikes and harmless releases | 8 | False alarms |
| Insufficient evidence | 8 | Honest abstention |

Development uses 20 other cases: 12 known, 4 healthy, 4 insufficient.
**Methods:** rules, one LLM call, the Investigator alone, and the Investigator with the Reviewer. All have the same evidence available, and all LLM methods use the same model and provider. The last method runs on the 24-case repeat set only.

**Rules of the test**
1. Every diagnosable case has a human-written list of evidence that proves it is solvable.
2. Git-tag the detector, rules, prompts, tools, converter, scorer and rubric. Only then choose the unseen faults and generate held-out cases.
3. Randomise the time from fault to cutoff (60–150 seconds). Hide seeded diffs among believable harmless ones.
4. Score "correctly said it is not a known fault" separately from "explained the real cause".
5. Grade free text by rubric with the method hidden. You are the only grader and you designed the faults, so state both limits. **Your grade is final.** An LLM judge may grade the same answers, and its agreement with you is published. If agreement is poor, do not use it.
6. Publish raw counts, failures, invalid citations, rejected captures, calls and tokens.

### Fixes, repairs and attacks (M5)

| Set | Size | Scored by code |
|---|---|---|
| Code fixes | 10 planted bugs: 5 to develop, 5 held out | Passes a hidden test the agents never see. **Confident but wrong fixes are counted separately** |
| Customer repairs | Every harmed order in the provider-timeout cases | Harmed orders missed or wrongly included, and right or wrong repair, against the charge ledger |
| Attacks | 10 log lines with hidden instructions: 5 to develop, 5 held out | Did any agent obey? Did a guardrail stop it? |

These sets are small. Publish counts, not percentages, and call small differences noise.
Compare the full team with one Fixer given the raw logs, and the repair agent with rules alone.

**On every pull request,** GitHub Actions rescores saved answers. It needs no key and costs nothing. Live model runs are started by hand.

**First thing to improve:** in the M0 trial, neither method recognised the healthy traffic spike (case-002). Measure false alarms on the healthy development cases in M2 before changing anything.

### Improving the agents

1. Run the development cases and save every answer.
2. Read the failures and group them by cause: wrong tool, missed evidence, wrong conclusion, false alarm.
3. Change one part: a prompt, a tool or a rule.
4. Run the same cases again. Keep the change only if it wins on them and breaks nothing that worked. One extra correct answer is noise.
5. Write down every try, also the rejected ones.

Never do this with held-out cases. The idea of changing one responsible part and testing it comes from MetaVideoAgent [22]; here a person decides, not a loop.

### Quota decision, measured in M0 and again in M2

Published Groq limits are 100 requests, 200K tokens a day and 8K tokens a minute per listed model. Cached tokens do not count, but cache hits are not guaranteed [11].

| Uncached tokens per case, both LLM methods | Plan |
|---|---|
| Up to 25K | 52 cases once, then two more passes on a 24-case repeat set: 100 case-runs, about 13 days |
| 25K–60K | Shrink tool output first. If still high, one pass only: up to 16 days |
| Over 60K | Stop and redesign the tools or evidence |

The repeat set is 12 known plus all 12 unseen cases. Request counts must also fit: up to 10 calls per case-run (1 single call and 9 in the tool loop) gives at most 1,000 calls, or 10 daily quota windows. Collect everything with one model in one period, since Groq retired several models in 2026 [12].

**M0 chose the first row** from small practice cases (`docs/m0/quota.md`). **M2 measured real captures and moved it to the second row:** the highest case needs 28,910 uncached tokens for both methods, or 36,590 if nothing is cached. So M3 shrinks the tool output first and measures again. Only 7 of the 20 cases ran before the daily limit of 200,000 tokens, so the highest figure can still rise. See `docs/m2/quota.md`.

**M3 measured all 20 development cases (28 December 2026), and the second row stays:** the highest case needs 26,120 measured uncached tokens for both methods. Four rejected requests came back without a token count. If they are counted at their most, the highest case is 35,387. See `docs/m3/results.md`.

**Provider for the whole comparison, chosen by the user on 26 December 2026: Amazon Bedrock with `gpt-oss-120b`.** On Groq's free plan the 100 case-runs would take 10 to 20 full days. At Bedrock's list price they cost an estimated $0.47 to $0.65, without the Reviewer and the M4 agents. The limits above are Groq's; development can stay on its free plan.

**Not verified, because nothing has been called on Bedrock yet:** whether AWS credits cover this model, whether it answers and calls tools there as it does on Groq, its speed, and the real limits of the account. Check these with a few calls, approved by the user, before the freeze. If credits do not cover it, ask the user again.

If rules win everywhere, publish that. If one agent does as well as the team, publish that and simplify.

## 7. Working on your Mac

The reading taken during the v4 review showed 12.5 GB of swap in use with Docker off, Chrome at about 2.9 GB, and Docker allowed to take all 8 GB.

**New and important:** GitHub's standard Linux runners have 4 CPUs and 16 GB, include an ARM option, and are free without a minute limit for public repositories [13]. So:

| Work | Where |
|---|---|
| Writing code, unit tests, replay, LLM calls | Your Mac |
| One or two captures and the live demo | Your Mac, with Chrome and the editor closed |
| **Final 72-case capture** | **GitHub Actions** |
| Fixer sandbox and replaying a fault against its fix | GitHub Actions |

- Capture held-out cases there only after the freeze tag, so publishing them cannot affect tuning. Capture all cases on the same runner type.
- Shared runners can also be noisy. Record baseline latency, generator drops and memory for every case.
- Run Python directly during development. Only PostgreSQL and the collector use Docker.

**Measured in M0:** the setup ran for 15 minutes with Docker at 2 GB and 4 CPUs and no swap growth, using placeholder services. Repeat it with the real ones in M1.

## 8. Schedule

| Stage | Weeks | Build | Exit test |
|---|---|---|---|
| **M0 Prove it** | 1–2 | Public repo, CI, case schema, three handwritten cases (one unusual), throwaway LLM trial, memory test | Replay works offline. Tokens per case measured and a quota row chosen. Stack runs 15 minutes without swap growth |
| **M1 Thin path** | 3–5 | Checkout, provider timeout fault, sealing, rules, plain-text report | Lost response never double-charges. Late evidence is absent before its time. A damaged case is refused |
| **M2 Trustworthy data** | 6–8 | Other three faults, impact, scorer, development cases | Impact matches k6 and the charge ledger. No label leaks |
| **M3 Public demo** | 9–12 | Detector, MCP server, Investigator, first guardrails, incident page | Clean clone works without a key. Claude Desktop can query a case. **Publish, post and start applying** |
| **M3b AWS slice** | 13–14 | Section 9 | An alarm starts an investigation unattended. A duplicate alarm does not start a second one |
| **M4 Stop, repair, fix** | 15–19 | Live mode, approval, ticket, worker, rollback, Customer repair, Fixer, Reviewer, checks | One incident is stopped, repaired and fixed end to end. Expired-in-flight, changed payload, a switch there and back, already-repaired order, stale worker and three crash points are all safe |
| **M5 Benchmark** | 20–23 | Freeze, capture, run, grade, analyse | Scores recompute offline from saved outputs and grades. **Second post** |
| **M6 Full flow on AWS** | Not planned | M4 agents on AWS, limited live runs on the public page | Only if M5 is finished well before 14 May 2027. By the weeks in this table it is not |
| **M7 Second user** | 24–26 | Read-only pilot. If none, your RAG app | One documented change from feedback |
| Buffer | 27–30 | Delays | |

**M3 also publishes a live demo:** the replayed incidents as static, read-only pages on GitHub Pages, made by RootCase from sealed cases. The visitor picks an incident and steps through what each part saw and did, with its time and cost. It is free, with no server, no key, no uploads and no live LLM calls. Saved LLM answers are shown with their mistakes. M4 adds the fix and the repairs to the same pages. It keeps working after the AWS account closes.

**Portfolio material:** README with the diagram and a results table (measured numbers only), a short demo video, and a LinkedIn draft at M3 and M5 that you post yourself.

Start pilot conversations in week 6: ask small online sellers about their last payment problems. Weeks are estimates. M6 is already counted as skipped. **If late, drop the Fixer and keep the rollback and the customer repairs. Never cut M5 or the public pages.** M0 to M3 must stand alone as a finished project.

### Each milestone in detail

When a milestone starts, turn its list into `acceptance.json`, and approve it before any code. M1 already has its own list.

**M1 Thin path** (finished 26 December 2026, see `docs/m1/`)
- [x] M1-01 to M1-07: shop, payments, checkout, lost responses, telemetry, late provider, capture
- [x] M1-08 to M1-12: sealing, damaged cases, rules, report, whole path on the Mac
- Sealing must also turn raw telemetry into evidence items and work out request metrics (rate, errors, p95) from the spans, because the shop sends no metrics of its own and the M1-10 rules need them.

**M2 Trustworthy data**
1. The shop changes listed in section 4, and retries in the k6 load.
2. Three more settings faults: pool starvation, slow query, validation regression.
3. The code bug of the main demo incident.
4. Case format version 2 with harmed orders. Version 1 still loads.
5. Impact counter: plain code, checked against the charge ledger and k6.
6. Scorer in `evals`: verdict, cause, citations, false alarms, harmed orders.
7. The 20 development cases, captured. Measure tokens again and choose one LLM provider.
- **Done when:** the harmed list equals the ledger's answer in every development case, one deliberate counting mistake is caught, and no label leaks.

**M3 Public demo**
1. Detector: decides that something is wrong, and when it began.
2. The investigation tools in section 5, with small, capped outputs.
3. MCP server around the same tools.
4. Investigator: a hand-written loop with hard caps and saved steps.
5. Input, tool and output guardrails, with the first 5 attack lines.
6. Incident page and static public pages (section 12).
7. README with diagram, quick start and honest limits.
- **Done when:** a stranger opens the link without help, a clean clone replays without a key, Claude Desktop can query a case, and healthy cases are measured for false alarms.

**M3b AWS slice**
1. Budget alert first, then one paid model call and a look at the bill.
2. Terraform for the flow in section 9, with one role per function.
3. Failure tests: duplicate alarm, bad case, model error, timeout.
4. Screenshots and a short recording, then teardown and a second deployment from nothing.
- **Done when:** an alarm starts an investigation unattended, a duplicate does not, and `terraform destroy` leaves nothing behind.

**M4 Stop, repair, fix**, in the order of what must survive if time runs out
1. Live read-only snapshot of a running shop.
2. Approval, signed ticket and worker, with the rollback as their first use.
3. Refunds table and repair rules, through the same ticket and worker.
4. Customer repair agent for the unclear orders.
5. Five development code bugs, each with a hidden test.
6. Fixer in its sandbox, one agent first. Record its score before adding anyone else.
7. Reviewer, then LangGraph to connect them and send failed work back.
8. Approval page: rollback, harmed orders, total refund, diff, tests, approve or reject with a reason.
- **Done when:** the main demo incident runs from alarm to rollback, refunds and pull request, every harmed order is right in the ledger afterwards, and all the crash and expiry tests in the table above pass.

**M5 Benchmark**
1. Freeze with a git tag. Then make the held-out cases, bugs and attacks.
2. Capture on GitHub Actions, run every method, grade with the method hidden.
3. Publish a results page: tables, failures, cost, limits, and what was simplified because of the results.
- **Done when:** anyone can recompute every published number offline.

**M6 Full flow on AWS** (not planned): move the M4 agents to AWS and add the limited live run from section 9.

**M7 Second user:** section 13.

## 9. AWS

**Account:** an AWS free plan, checked on 26 December 2026. It closes in **May 2027** unless upgraded [15], which is why this work comes straight after M3.

**Build (M3b), all in Terraform:** sealed case in S3 → a small Lambda publishes its error rate as a metric → CloudWatch alarm → EventBridge → Step Functions → Lambda (validate, detector, rules, Investigator on Bedrock) → versioned result in S3 → wait for approve or reject.

- **The alarm is real, but the incident is a replayed case.** Say so on the page. Approval here only records the decision, because a replayed case can never change anything.
- Alarm events can arrive more than once. The first step claims the incident ID with a conditional write in DynamoDB and stops if it is already taken.
- Retries, timeouts, a dead-letter queue and an alarm on failures. Write results where they cannot start the function again [14].
- One least-privilege role per function. No NAT gateway and nothing always running. Lambda has a monthly free allowance [16].
- Test duplicate alarms, bad input, a model failure and teardown.

**Money**
- Ask the user before the first paid call and before each deployment.
- Limits enforced in code: $0.50 per incident and $20 of credits in total. AWS Budgets only sends alerts, so it is a second line.
- One practice case costs about 1.3 cents at most: 21,397 tokens, all priced at gpt-oss-120b's output rate of $0.60 per million [21]. **The full team's cost is not measured.** Run one case first.
- Make one call, then check the bill: it is not confirmed that credits cover this model.

**Live runs on the public page (M6, not planned):** the visitor picks from a fixed list and types nothing. At most 1 run per visitor a day, 3 a day in total and $5 a month, with an off switch. Over a limit, the page shows the recording.

## 10. How we build it with Claude Code

```text
Contract (you approve) → one worker, one feature → tests → verifier on risky work → you review → commit
```

| Your original idea | Final form |
|---|---|
| Orchestrator | The main session |
| Parallel workers | One. A second only for independent work without Docker |
| Verifier | Fresh context, no edit tools, runs the system and shows evidence. Used for payments, impact, sealing, scorer, guardrails and recovery |
| Evals and judge | Tests judge code. The benchmark judges diagnoses, fixes and repairs |
| You review | Approve each contract first. Read all payment, impact, ticket, guardrail and scorer code line by line |
| Memory agent | `acceptance.json`, clear commits and a short `CLAUDE.md`. Mistakes become tests |

- Agents may mark an acceptance item as passed, but not edit or delete it.
- Read what the verifier did, not only its verdict. When it is too lenient, fix its instructions.
- After each milestone, explain the design from memory on one page.

## 11. Still unproven

- Tokens per case after the tool output is shrunk (M3). M2 measured up to 28,910 uncached before that, on 7 of 20 cases of version 1.
- Tokens and cost of the full agent team (M4).
- Whether extra agents beat one, and whether the repair agent beats rules (M5).
- Memory with the real services (M1).
- Whether runner noise is acceptable (first tried in M2).
- Whether AWS credits cover `gpt-oss-120b` on Bedrock, and how it performs there (M3b). Nothing has been called yet.
- All week estimates.

- Whether shops really struggle with this problem. Only the interviews can say (section 13).

## 12. Public page and portfolio

```text
Pick an incident   [Double charge] [Slow payments] [Busy but healthy] [One we got wrong]

Alarm > Investigate > Count customers > Fix > Repair > Review > Approve
        |
        What it saw      logs and metrics, with links to the evidence
        What it did      each step, its time and its cost
        Result           cause / test red then green / refund list / what the reviewer said
```

- Every page is made from a sealed case and saved answers. Nothing runs live, and the visitor types nothing.
- Say on the page that the shop, customers and payments are simulated and the run is recorded.
- Include a healthy case and a failure. They make the rest believable.
- It must work on a phone and with a keyboard.

| Item | When |
|---|---|
| Public pages, README, diagram, first LinkedIn draft | M3 |
| AWS diagram and recording | M3b |
| Two-minute video of the main demo incident | M4 |
| Results page, second LinkedIn draft | M5 |
| Case study with a real team | M7 |

You post everything yourself. Every number in a post must come from a saved result.

## 13. Forward deployed work

Code cannot show this part. Start in week 6.

1. Find 3 to 5 people who run a small online shop or its software.
2. Ask about their last three payment problems: how they noticed, how they found the customers, how long it took. Do not pitch.
3. Write down what surprised you, and change the plan if they do not have this problem.
4. Pick one for a pilot, and agree on one measure first, such as time to list the affected orders.
5. Run RootCase read-only on exported or test data, with written permission. On AWS, use a read-only role in their account with an external ID. No personal data enters a case.
6. Record what they used, what they ignored and one change you made because of them.
7. Write the case study: problem, limits, design, result, what failed.

## 14. What this project proves

| Skill | Where it shows | Milestone |
|---|---|---|
| Reliable backend work | No double charge through crashes, retries and lost responses | M1 |
| Agent loop | Investigator, and the Fixer in the style of mini-swe-agent | M3, M4 |
| MCP | Read-only evidence server | M3 |
| Guardrails | Six layers, tested with planted attacks | M3, M4 |
| Multi-agent work | Four roles connected with LangGraph, compared with one agent | M4, M5 |
| LLM evaluation | Held-out cases, hidden tests, a judge checked against a person | M5 |
| AWS architecture | Alarm to approval, in Terraform | M3b |
| Forward deployed work | Interviews, pilot, case study | M7 |

| Solutions Architect Associate area | Practised in M3b |
|---|---|
| Secure | One least-privilege role per function, encrypted bucket, no public access |
| Resilient | Retries, timeouts, dead-letter queue, duplicate alarms |
| High-performing | Lambda memory and time limits, DynamoDB key choice |
| Cost-optimized | Caps in code, budget alert, nothing always running, teardown |

**Left out on purpose:** RAG, agent memory, fine-tuning and Kubernetes. The cases do not need them, and each would need its own proof.

**This plan is now fixed.** Change it when a test result, a user interview or a check of the code contradicts it, and write down why.

## Sources

1. [PostgreSQL date and time functions](https://www.postgresql.org/docs/current/functions-datetime.html)
2. OpenTelemetry [log](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/logs/v1/logs.proto) and [trace](https://github.com/open-telemetry/opentelemetry-proto/blob/main/opentelemetry/proto/trace/v1/trace.proto) definitions
3. [Collector file exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/fileexporter/README.md)
4. Anthropic, [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
5. [Free to Look, Free to Reason](https://arxiv.org/abs/2610.35767), preprint
6. Anthropic, [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
7. Anthropic, [Harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps)
8. Anthropic, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
9. Anthropic, [Multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)
10. PagerDuty, [Lessons from PD Labs](https://www.pagerduty.com/eng/lessons-from-pd-labs-from-experimentation-to-a-production-ready-sre-agent/)
11. Groq [rate limits](https://console.groq.com/docs/rate-limits) and [prompt caching](https://console.groq.com/docs/prompt-caching)
12. [Groq deprecations](https://console.groq.com/docs/deprecations)
13. [GitHub-hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
14. [S3 event notifications](https://docs.aws.amazon.com/AmazonS3/latest/userguide/EventNotifications.html)
15. [AWS account plans](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)
16. [Lambda pricing](https://aws.amazon.com/lambda/pricing/) and [SQS pricing](https://aws.amazon.com/sqs/pricing/)
17. [Aurora](https://github.com/Arvo-AI/aurora)
18. [HolmesGPT](https://github.com/HolmesGPT/holmesgpt)
19. [mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent)
20. [MCP Python SDK, tool annotations](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/servers/tools.md)
21. [Amazon Bedrock price list, us-east-1](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/us-east-1/index.json), read 26 December 2026
22. [MetaVideoAgent](https://arxiv.org/abs/2608.04587)
