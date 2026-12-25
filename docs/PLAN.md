# RootCase: final plan

24 December 2026. **Nothing implemented yet.** This replaces v1–v4 and the architecture review. Build from this file only.

**What it is:** an incident investigation tool that turns an alert into a cited diagnosis and an honest count of affected customers, plus a separate sandbox demonstration of approved recovery.

**Success:** a stranger clones it, replays an incident, reads a cited diagnosis and rescores the benchmark, with no API key and no payment.

**Limits:** one person, 15–20 hours a week, MacBook Air M1 with 8 GB, no new spending.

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
| Control schema, cancellation protocol or a merged control database | Too much machinery, or it removes the network boundary the crash tests exist to prove | A short-lived signed approval ticket (section 5) |
| 20 or 44 probes | Local probes cost nothing | 60. A 5% residual fault escapes about 4.6% of the time, a 10% fault about 0.2% |
| Define the AWS slice in M0 | It has no effect on M0–M5 | Define it in M6. The pipeline design itself is good and adopted |
| Give the single call the agent's evidence on disagreements | Extra quota for an exploratory result | Only if quota remains |

**Scope warning:** each review round added correct details, but also work. This plan marks what is required and what waits.

## 2. What the research changes

Sources are Anthropic's published engineering posts, two root-cause papers and PagerDuty's write-up. They show published practice, not everything these teams do internally.

| Finding | Effect on RootCase |
|---|---|
| Start with the simplest design and direct API calls. Frameworks can hide prompts [4] | One plain tool loop, no agent framework |
| In a 90-case study, simple setups beat hand-designed RCA agents [5] | One investigator, no fixed roles. Its authors note they did not prove the cause |
| Same study: agents used about 90K to over 2M tokens per case, mostly cached | **v4's estimate of about 18K may be too low.** Measure in M0 before designing the benchmark |
| Same study: one weaker model scored 62%, 69% and 76% on three identical passes | One pass can mislead. Repeat the important cases |
| Evals can start with 20–50 tasks. Each needs a reference solution. Include cases where the right answer is "nothing wrong" [6] | 52 cases is enough. Prove every case is solvable from its evidence |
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
      X --> I[LLM with read-only tools]
      R & I --> S[(RootCase DB)] --> U[Incident page]
    end
    subgraph Sandbox recovery
      U -->|approve| J[Job] --> W[Worker]
      W -->|signed ticket| P
      W --> V[Fresh checks]
    end
```

**Stack:** Python 3.12, uv, FastAPI, HTMX, PostgreSQL, OpenTelemetry collector, k6, Pytest, Ruff.
**Packages:** `shop`, `rootcase`, `evals`. `rootcase` may not import the other two, and CI enforces it.

**Not building:** Redis, Kafka, Kubernetes, Next.js, LangGraph, MCP, vector search, generated SQL, agent roles, a workflow builder. Prometheus and Jaeger are optional demo extras.

### Modes

| Mode | Input | Can it change anything? |
|---|---|---|
| Replay | Sealed case | No. It has no recovery code or credentials |
| Live read-only (M4) | Fresh snapshot of the registered shop | No |
| Sandbox recovery (M4) | Active incident plus approval | One allowlisted simulated switch |

### Sealed case

| Part | Contents |
|---|---|
| Manifest | Schema version, case ID, environment instance, start, cutoff, checksums, item counts, known gaps |
| Evidence | ID, source, event time, service, revision, redacted payload |
| Impact | Cohort rule, as-of time, counts by state and currency |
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

## 5. Investigation and recovery

### Investigation

- Output: verdict (`diagnosed`, `healthy`, `insufficient_evidence`), up to three causes (known ID or `other` with a description), evidence for and against, direct or circumstantial, missing checks, next step.
- Tools: metrics, traces, logs, deployments and diffs, runbooks, impact. No shell, SQL or URLs. Log text is data, never instructions.
- **Tools return summaries,** such as the top changes, not raw rows. This decides whether the free quota is enough.
- Hard caps on calls, tokens, time and bytes. Unknown evidence IDs are rejected. If the LLM fails, show the rules result labelled as fallback.

### Recovery

1. The proposal names the environment instance, incident, service, current and target revision, generation, parameters and expiry.
2. A second test user approves. Approval, audit entry and job commit together.
3. The API signs a ticket holding those fields, valid for two minutes. The worker cannot alter it. If it expires unused, a new approval is needed.
4. Payments, in one transaction: lock the record; verify the signature; check `clock_timestamp()` against expiry; check instance, generation and transition; save the operation and the change.
5. A repeated ID with the same payload returns the saved result. A different payload is a conflict.
6. The worker completes a job only if it still owns the lease. An unclear result blocks further changes and escalates.
7. **Cancelling** works until the ticket is sent. After that, it is bounded by the two-minute expiry. The page must say so.

**Healthy means all of these:** 60 of 60 fresh probes of the failed input type, with new keys; three 30-second windows with at least 100 requests each, errors at most 5% and p95 within twice the healthy reference. Missing telemetry or an overloaded generator means *inconclusive*, not healthy. Report unresolved orders separately.

Call it a "simulated revision switch".

## 6. Evaluation

**Question:** does an LLM find anything that simple rules cannot?

| Held-out group | Cases | Role |
|---|---:|---|
| Known: pool starvation, slow query, validation regression, provider timeout | 24 | Regression check |
| Unseen: two mechanism families, 6 each | 12 | Capability check, reported per family |
| Healthy, including spikes and harmless releases | 8 | False alarms |
| Insufficient evidence | 8 | Honest abstention |

Development uses 20 other cases: 12 known, 4 healthy, 4 insufficient.
**Methods:** rules, one LLM call, and the LLM with tools. All have the same evidence available.

**Rules of the test**
1. Every diagnosable case has a human-written list of evidence that proves it is solvable.
2. Git-tag the detector, rules, prompts, tools, converter, scorer and rubric. Only then choose the unseen faults and generate held-out cases.
3. Randomise the time from fault to cutoff (60–150 seconds). Hide seeded diffs among believable harmless ones.
4. Score "correctly said it is not a known fault" separately from "explained the real cause".
5. Grade free text by rubric with the method hidden. You are the only grader and you designed the faults, so state both limits.
6. Publish raw counts, failures, invalid citations, rejected captures, calls and tokens.

### Quota decision, made with M0 measurements

Published Groq limits are 100 requests, 200K tokens a day and 8K tokens a minute per listed model. Cached tokens do not count, but cache hits are not guaranteed [11].

| Uncached tokens per case, both LLM methods | Plan |
|---|---|
| Up to 25K | 52 cases once, then two more passes on a 24-case repeat set: 100 case-runs, about 13 days |
| 25K–60K | Shrink tool output first. If still high, one pass only: up to 16 days |
| Over 60K | Stop and redesign the tools or evidence |

The repeat set is 12 known plus all 12 unseen cases. Request counts must also fit: up to 10 calls per case-run (1 single call and 9 in the tool loop) gives at most 1,000 calls, or 10 daily quota windows. Collect everything with one model in one period, since Groq retired several models in 2026 [12].

If rules win everywhere, publish that.

## 7. Working on your Mac

The reading taken during the v4 review showed 12.5 GB of swap in use with Docker off, Chrome at about 2.9 GB, and Docker allowed to take all 8 GB.

**New and important:** GitHub's standard Linux runners have 4 CPUs and 16 GB, include an ARM option, and are free without a minute limit for public repositories [13]. So:

| Work | Where |
|---|---|
| Writing code, unit tests, replay, LLM calls | Your Mac |
| One or two captures and the live demo | Your Mac, with Chrome and the editor closed |
| **Final 72-case capture** | **GitHub Actions** |

- Capture held-out cases there only after the freeze tag, so publishing them cannot affect tuning. Capture all cases on the same runner type.
- Shared runners can also be noisy. Record baseline latency, generator drops and memory for every case.
- Run Python directly during development. Only PostgreSQL and the collector use Docker.

**Do before M0:** restart the Mac. Set Docker to 2 GB memory and 4 CPUs as a starting point. Check for needed images before shrinking its disk limit, because that may delete them.

## 8. Schedule

| Stage | Weeks | Build | Exit test |
|---|---|---|---|
| **M0 Prove it** | 1–2 | Public repo, CI, case schema, three handwritten cases (one unusual), throwaway LLM trial, memory test | Replay works offline. Tokens per case measured and a quota row chosen. Stack runs 15 minutes without swap growth |
| **M1 Thin path** | 3–5 | Checkout, provider timeout fault, sealing, rules, plain-text report | Lost response never double-charges. Late evidence is absent before its time. A damaged case is refused |
| **M2 Trustworthy data** | 6–8 | Other three faults, impact, scorer, development cases | Impact matches k6 and the charge ledger. No label leaks |
| **M3 Public demo** | 9–11 | Detector, bounded tools, incident page | Clean clone works without a key. **Publish and start applying** |
| **M4 Recovery** | 12–14 | Live mode, approval, ticket, worker, checks | Expired-in-flight, changed payload, A→B→A, reset, stale worker and three crash points are all safe |
| **M5 Benchmark** | 15–17 | Freeze, capture, run, grade, analyse | Scores recompute offline from saved outputs and grades |
| **M6 AWS** | 18–19 | Replay pipeline | Section 9 |
| **M7 Second user** | 20–22 | Read-only pilot. If none, your RAG app | One documented change from feedback |
| Buffer | 23–26 | Delays | |

**M3 also publishes a live demo:** the replayed incidents as static, read-only pages on GitHub Pages, made by RootCase from sealed cases. It is free, with no server, no key, no uploads and no live LLM calls. Saved LLM answers are shown with their mistakes.

Start pilot conversations in week 6. Weeks are estimates. **If late, cut M6, then reduce M4 to approval and rejection. Never cut M5.**

## 9. AWS

**Build:** S3 upload → SQS → Lambda (validate, run detector and rules) → versioned result in S3, with a dead-letter queue and an alarm, all in Terraform. Test duplicate messages, bad input and teardown. S3 events arrive at least once, and writing results where they retrigger the function causes a loop [14], so use a separate bucket.

- **Never had an AWS account:** open one in week 18. The free plan gives $100 in credits, up to $100 more, for at most six months, then closes [15]. A one-day full deployment on ECS is an optional extra.
- **Had one before:** Lambda and SQS list monthly free allowances [16], but storage and logs could cost small amounts. To guarantee zero spending, validate the Terraform and test locally, and say it was not deployed.

Call it a "cloud replay pipeline".

## 10. How we build it with Claude Code

```text
Contract (you approve) → one worker, one feature → tests → verifier on risky work → you review → commit
```

| Your original idea | Final form |
|---|---|
| Orchestrator | The main session |
| Parallel workers | One. A second only for independent work without Docker |
| Verifier | Fresh context, no edit tools, runs the system and shows evidence. Used for payments, impact, sealing, scorer and recovery |
| Evals and judge | Tests judge code. The benchmark judges diagnoses |
| You review | Approve each contract first. Read all payment, impact, ticket and scorer code line by line |
| Memory agent | `acceptance.json`, clear commits and a short `CLAUDE.md`. Mistakes become tests |

- Agents may mark an acceptance item as passed, but not edit or delete it.
- Read what the verifier did, not only its verdict. When it is too lenient, fix its instructions.
- After each milestone, explain the design from memory on one page.

## 11. Still unproven

- Tokens per case (M0), the main risk to the whole benchmark.
- Whether 2 GB is enough for Docker (M0).
- Whether runner noise is acceptable (first tried in M2).
- All week estimates. AWS eligibility.

**Planning ends here.** The remaining unknowns need measurements, not another document. Change this plan only when a test result contradicts it.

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
