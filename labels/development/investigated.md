# The user's own investigation, version 2

Four of the twenty cases, one for each fault, picked and ordered by chance. Written before the label is opened. A difference from the label is kept, not corrected. The four investigations of version 1 are in `labels/development-v1/investigated.md`.

**Not done yet.**

## case-20261226-173354-46507d

- Verdict: Diagnosed — slow query.
- What went wrong, in my own words: Orders started counting previous orders to generate receipt greetings. This database operation took too long, occupied connections and eventually exhausted the connection pool, causing HTTP 503 errors.
- The change that began it (evidence ID): ev-03421 at 17:34:55.948, Orders r27 to r28. receipt.greeting changed from by_time_of_day to by_earlier_orders.
- The records that convinced me (evidence IDs): ev-03418: The previous revision completed in 28 ms. ev-03467: Counting earlier orders took 1,823 ms, with only 1 ms spent waiting for a connection. ev-03510: Saving the outcome failed with PoolTimeout. ev-03662: All 10 connections were occupied, with 41 requests waiting. ev-15828: Payments remained healthy with a 16 ms p95 latency and zero errors.
- What speaks against it, or what I could not explain: Increased traffic could have worsened the problem, but the slow operation appeared immediately after the deployment. The 1,822 ms of non-waiting time in ev-03467 supports a slow query rather than connection starvation alone. The exact reason the query is slow still needs investigation.
- Help I had: AI-assisted investigation using ChatGPT. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says slow_query, begun by ev-03421. The question about traffic can be settled with the load generator's own record, which is not in the case: new customers came at the same rate all the time, 300 in 30 seconds. The extra requests were the same customers trying again, so they are a result of the fault and not its cause.

## case-20261226-171345-fee057

- Verdict:
- What went wrong, in my own words:
- The change that began it (evidence ID):
- The records that convinced me (evidence IDs):
- What speaks against it, or what I could not explain:
- Help I had:
- After opening the label:

## case-20261226-173042-49c682

- Verdict:
- What went wrong, in my own words:
- The change that began it (evidence ID):
- The records that convinced me (evidence IDs):
- What speaks against it, or what I could not explain:
- Help I had:
- After opening the label:

## case-20261226-173929-c46037

- Verdict:
- What went wrong, in my own words:
- The change that began it (evidence ID):
- The records that convinced me (evidence IDs):
- What speaks against it, or what I could not explain:
- Help I had:
- After opening the label:
