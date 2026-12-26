# The user's own investigation

Four of the twenty cases, one for each fault, in an order that says nothing. Written before the label was opened. A difference from the label is kept, not corrected.

## case-20261226-131329-786ab8

- Verdict: Diagnosed (provider timeout).
- What went wrong, in my own words: Payments started performing fraud reviews before processing the charge. This increased response time beyond Orders' 2-second deadline, causing HTTP 504 errors.
- The change that began it (evidence ID): ev-04203 at 13:14:44, Payments r15 to r17, where fraud.review changed from after_answer to before_charge.
- The records that convinced me (evidence IDs): ev-04223: fraud review took 2,417 ms out of 2,431 ms of payment processing, exceeding the deadline. ev-04324: Orders explicitly reports a 2,000 ms timeout. ev-11121 and ev-11123: Payments latency increased significantly despite reporting zero errors. ev-10988: a shorter fraud review completed within the deadline and checkout succeeded.
- What speaks against it, or what I could not explain: The Orders deployment ev-04385 happened at 13:14:47, after the first recorded timeout at 13:14:46. Database operations also remained fast, making database issues unlikely. We cannot confirm whether the customer in ev-04223 was charged. The payment processing finished after the timeout, but the trace alone doesn't establish whether the charge was successful or declined. I would verify the operation against the authoritative payment ledger.
- Help I had: AI-assisted guidance from ChatGPT. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says provider_timeout, begun by ev-04203. The customer of ev-04223 was charged once: ev-04362, a log of Payments with the same trace, says so, and the ledger agrees. Claude's tables had left that log out, so it could not be seen from them.

## case-20261226-131329-be53fc

- Verdict: Diagnosed: database connection pool starvation.
- What went wrong, in my own words: Orders appears to be holding database connections while sending receipts. This keeps connections occupied longer than necessary, eventually exhausting the pool and causing HTTP 503 errors.
- The change that began it (evidence ID): ev-03837 at 13:14:37, Orders r27 to r28, where receipt.send changed from in_batches to with_confirmation.
- The records that convinced me (evidence IDs): ev-04200: all 10 connections were occupied, with 20 requests waiting. ev-11476: saving the order took 1,582 ms, of which 1,579 ms was waiting; actual database work took 3 ms. ev-11476: sending the receipt took 1,434 ms inside the save-outcome operation. ev-04155 and ev-11913: database connection timeouts during different checkout stages.
- What speaks against it, or what I could not explain: Payments remained fast and reported zero errors. The earlier deployments were followed by healthy checkout metrics, making them less likely causes. This differs from the first case, which had a slow query taking 1,603 ms of actual work. Here the save-outcome step took 3,309 ms, including 1,874 ms waiting and 1,434 ms sending the receipt, leaving approximately 1 ms for other work.
- Help I had: AI-assisted guidance from ChatGPT. Claude showed the evidence as tables and gave no hints for this case, but asked whether it is the same fault as the first one, which also ended with PoolTimeout.
- After opening the label, same. The label says pool_starvation, begun by ev-03837.

## case-20261226-131608-2ef032

- Verdict: Diagnosed.
- What went wrong, in my own words: The new checkout validation rule appears to be incorrectly rejecting USD payments. Requests are returning 422 before an order is saved or Payments is called.
- The change that began it (evidence ID): ev-03061 at 13:17:04, where Orders changed checkout.rules from rules-4 to rules-5.
- The records that convinced me (evidence IDs): ev-03100 explicitly mentions USD currency rejection. ev-03104 and ev-07827 show 422 responses within 1 ms without executing any checkout steps. ev-07860 and ev-07862 show the increase in rejections.
- What speaks against it, or what I could not explain: The Payments deployment ev-03411 is unlikely to be responsible because the first rejection occurred five seconds before it, and rejected requests never reached Payments. One discrepancy to verify: the displayed 422 counts add up to 119, whereas the impact summary reports 120 rejected requests.
- Help I had: ChatGPT helped with the answer. Claude showed the evidence as tables and gave no hints.
- After opening the label, same. The label says validation_regression, begun by ev-03061. The discrepancy was checked in the raw recording and is no mistake: one refused request ended 0.06 seconds before the cutoff, and its record arrived after it. The metrics hold what was known at the cutoff, the impact holds what really happened.

## case-20261226-132107-4b9db0

- Verdict: not written out. A cause was named, so this counts as diagnosed.
- What went wrong, in my own words: A slow database query. Counting earlier orders took 1,603 ms of actual work, while saving the order took 15 ms and saving the outcome took only 2 ms. The slow query occupied database connections for longer, eventually exhausting the connection pool.
- The change that began it (evidence ID): ev-03308 at 13:22:07, which changed receipt.greeting to by_earlier_orders.
- The records that convinced me (evidence IDs): The strongest is ev-07397, compared with ev-00019 before the deployment. ev-03548 also confirms PoolTimeout with zero available connections.
- What speaks against it, or what I could not explain: not answered
- Help I had: Claude showed the evidence as tables and gave two hints before this answer: to compare the errors with the deployments, and to subtract the waiting time from each step. ChatGPT helped with the answer.
- After opening the label, same. The label says slow_query, begun by ev-03308. The label's list of proof does not name ev-07397, but that record shows the same thing: the list holds only the first six.
