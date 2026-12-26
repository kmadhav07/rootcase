# The user's own investigation, version 2

Four of the twenty cases, one for each fault, picked and ordered by chance. Written before the label is opened. A difference from the label is kept, not corrected. The four investigations of version 1 are in `labels/development-v1/investigated.md`.

**Done on 26 December 2026: four of four are the same as the label.** All four were done with help from ChatGPT, so they do not show what the user can find alone. The commits show that each answer was saved before its label was opened.

## case-20261226-173354-46507d

- Verdict: Diagnosed — slow query.
- What went wrong, in my own words: Orders started counting previous orders to generate receipt greetings. This database operation took too long, occupied connections and eventually exhausted the connection pool, causing HTTP 503 errors.
- The change that began it (evidence ID): ev-03421 at 17:34:55.948, Orders r27 to r28. receipt.greeting changed from by_time_of_day to by_earlier_orders.
- The records that convinced me (evidence IDs): ev-03418: The previous revision completed in 28 ms. ev-03467: Counting earlier orders took 1,823 ms, with only 1 ms spent waiting for a connection. ev-03510: Saving the outcome failed with PoolTimeout. ev-03662: All 10 connections were occupied, with 41 requests waiting. ev-15828: Payments remained healthy with a 16 ms p95 latency and zero errors.
- What speaks against it, or what I could not explain: Increased traffic could have worsened the problem, but the slow operation appeared immediately after the deployment. The 1,822 ms of non-waiting time in ev-03467 supports a slow query rather than connection starvation alone. The exact reason the query is slow still needs investigation.
- Help I had: AI-assisted investigation using ChatGPT. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says slow_query, begun by ev-03421. The question about traffic can be settled with the load generator's own record, which is not in the case: new customers came at the same rate all the time, 300 in 30 seconds. The extra requests were the same customers trying again, so they are a result of the fault and not its cause.

## case-20261226-171345-fee057

- Verdict: Diagnosed — database connection pool starvation.
- What went wrong, in my own words: Orders started sending receipts during order confirmation, apparently holding database connections while doing so. This exhausted the connection pool, causing requests to queue and eventually return HTTP 503 errors.
- The change that began it (evidence ID): ev-03475 at 17:14:50.325, Orders r12 to r14. receipt.send changed from with_statement to with_confirmation.
- The records that convinced me (evidence IDs): ev-03477: The previous revision completed in 22 ms. ev-03483: Saving the outcome took 1,573 ms, including 1,571 ms spent sending the receipt. ev-04268: Saving the order took 1,419 ms, of which 1,415 ms was spent waiting for a connection. ev-03958: All 10 connections were occupied, with 26 requests waiting. ev-12721: The request timed out before saving the order or calling Payments.
- What speaks against it, or what I could not explain: A slow query could also cause pool exhaustion, but the traces show most of the delay came from waiting for connections and sending receipts. Payments remained fast with zero errors. The exact connection holding behavior should still be confirmed from the code.
- Help I had: AI-assisted investigation using ChatGPT. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says pool_starvation, begun by ev-03475. The code of the shop, which is not in the case, confirms the open question: send_receipt() is called inside the block that has the connection (save_outcome in src/shop/orders.py), so the connection is kept until the receipt is sent.

## case-20261226-173042-49c682

- Verdict: Diagnosed — validation regression.
- What went wrong, in my own words: The new checkout validation rule appears to be incorrectly rejecting USD transactions. Orders returns HTTP 422 before saving the order or calling Payments.
- The change that began it (evidence ID): ev-05043 at 17:32:10.713, Orders r24 to r27. checkout.rules changed from rules-6 to rules-5.
- The records that convinced me (evidence IDs): ev-05072: First sampled warning explicitly mentions checkout refusal due to the USD currency rule. ev-05074: Checkout returned 422 in 3 ms without saving an order or calling Payments. ev-10758 and ev-10760: Both windows recorded 43 refusals out of 300 requests. ev-05102: Other checkouts still succeeded on r27.
- What speaks against it, or what I could not explain: Payments remained healthy, with zero errors and low latency. The earlier deployments were followed by successful checkouts. However, sampled logs alone cannot prove that every rejected request used USD.
- Customer impact: 143 requests were rejected before order creation. The 142 versus 143 discrepancy is explained by the late-arriving record. Please ensure the impact report distinguishes cutoff-visible data from retrospective ground truth.
- Help I had: AI-assisted investigation using ChatGPT. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says validation_regression, begun by ev-05043. The open question can be settled with the raw recording, which is not in the case: all 143 refusals were about USD, and all came from r27. The report now says which records the impact uses and which the metrics use.

## case-20261226-173929-c46037

- Verdict: Diagnosed — provider timeout.
- What went wrong, in my own words: Payments started performing fraud reviews before charging customers. This increased processing time beyond Orders' 2-second deadline, causing HTTP 504s.
- The change that began it (evidence ID): ev-03120 at 17:40:26.522, Payments r26 to r27. fraud.review changed from after_answer to before_charge.
- The records that convinced me (evidence IDs): ev-03116: Before deployment, Payments took 10 ms. ev-03131: Fraud review took 2,267 ms out of 2,285 ms, exceeding the caller's deadline. ev-03236: Orders explicitly reported a 2,000 ms timeout. ev-03130: A shorter fraud review completed successfully. ev-17573: Payments p95 reached 2,919 ms despite reporting zero errors.
- What speaks against it, or what I could not explain: The Orders deployment ev-04831 occurred after the first timeout, ruling it out as the initial trigger. Database operations remained fast. The exact reason individual fraud reviews take so long remains unclear.
- Customer impact: 692 harmed orders, including 649 completed, 25 declined and 18 still in progress, based on the retrospective impact calculation.
- Help I had: AI-assisted investigation using ChatGPT. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says provider_timeout, begun by ev-03120. The open question is answered by the code of the shop, which is not in the case: the simulated review takes one to three seconds by design (src/shop/payments.py), so some reviews end before Orders gives up after two seconds and some do not.
