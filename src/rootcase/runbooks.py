"""General advice for whoever investigates. Written by hand, the same for every case.

It says how to look and never what to find: no setting of the shop is named here.
"""

RUNBOOKS = {
    "releases": """
Was it a release?
1. Find the first metric window with failed or slow requests, and the last good one before it.
2. A release can be the cause only if it came before the first sign of trouble. Compare the times.
3. If healthy windows followed a release, that release is not the cause.
4. Several releases close together: look for the one whose change fits the kind of failure.
5. Trouble that was there before the first record cannot be blamed on a release seen later.
""",
    "timeouts": """
A service got no answer in time
1. Open a failed trace. Compare how long the caller waited with how long the other side needed.
2. Look at the other service's own metrics. If it was slow for everybody, look there for a change.
3. If the other service was quick, the time was lost before or after it: look at the other steps.
4. A timeout does not say if the work was done. The other side may have finished it later.
""",
    "database": """
Requests wait for the database
1. A database step has two parts: waiting for a connection (waited_ms) and using it (the rest).
2. Long waiting means that the connections are taken. Find the step that keeps one for long.
3. Long use of a connection: is it the statement itself, or other work done meanwhile?
4. When one step is slow, everything behind it waits too. The first slow step matters most.
""",
    "refusals": """
Requests are refused
1. A refusal is a quick answer: the service decided against the request.
2. Compare what the refused requests have in common with those that are accepted.
3. A few refusals are normal. Compare the share before and after in the metrics.
4. A declined card is an answer from the bank and no fault of the service.
""",
    "traffic": """
More customers than usual
1. Compare started requests per second with the time before.
2. More traffic with quick answers and no errors is not an incident.
3. Customers who try again also raise the traffic. Then failures come first, and traffic follows.
""",
    "not-enough-evidence": """
When to say that the cause is not known
1. Say so if no record shows the cause directly, or if two causes fit equally well.
2. Name what is missing and which record would decide it.
3. The same moment is a hint and no proof.
""",
}
