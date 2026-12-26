# The user's own investigation

Four of the twenty cases, one for each fault, in an order that says nothing. Written before the label was opened. A difference from the label is kept, not corrected.

## case-20261226-131329-786ab8

- Verdict:
- What went wrong, in my own words:
- The change that began it (evidence ID):
- The records that convinced me (evidence IDs):
- What speaks against it, or what I could not explain:
- Help I had:
- After opening the label, same or different:

## case-20261226-131329-be53fc

- Verdict:
- What went wrong, in my own words:
- The change that began it (evidence ID):
- The records that convinced me (evidence IDs):
- What speaks against it, or what I could not explain:
- Help I had:
- After opening the label, same or different:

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
