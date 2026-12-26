# Detector (M3-01)

27 December 2026. `rootcase detect CASE` says if customers were hurt, in which window it began, and which records show it. It is plain code and names no cause.

**How it decides.** It uses the same windows of request metrics and the same limits as the rules, so there is no second copy and no new number. A window shows harm if at least 1 in 100 checkouts failed or was refused, if the p95 is 1 second or more, or if fewer than 9 in 10 were answered. Declined cards do not count. If metrics are missing, it says `unknown`, not that all is well.

## Results on the 20 development cases

| Question | Result |
|---|---:|
| **False negatives:** cases with harm that were not noticed | 0 of 16 |
| Windows with harm that look healthy | 0 of 61 |
| **False positives:** healthy cases with an alarm | 0 of 4 |
| Alarms before anything was wrong | 0 of 16 |
| Windows without harm that look bad | 0 of 44 |
| **Delay:** shortest, middle, longest of 14 cases | 4 s, 12.5 s, 33 s |
| Noticed later than in the first possible window | 2 of 14 |

Every case is in [detector.txt](detector.txt). The window in which the trouble began is in neither count of windows. In two of the 16 cases the fault is older than the recording, so they have no delay.

**The two late ones** began 2 and 3 seconds before a window ended. That was too little harm to show, so the next window noticed it, after 32 and 33 seconds.

## Limits

- **This is no measure of quality.** The limits are from M1, but refused checkouts were added to them in M2, after the first set of these faults was known. All faults here are strong. M5 measures it on cases nobody has seen.
- **Four healthy cases are few.** 0 of 4 does not mean that false alarms are rare.
- **The delay is the best possible one.** It counts to the end of the window. A live detector would also have to wait for records that are still on their way, and a sealed window may hold records that came after the window ended, up to the cutoff. Live mode comes in M4.
- With windows of 30 seconds, most of the delay is waiting for the window to end. Shorter windows would be faster and would have fewer customers to judge by. That was not tried.
- Slow answers below 1 second and a fault that hurts fewer than 1 in 100 are not noticed.

## Do it again

```
uv run rootcase detect cases/case-001
uv run python -m evals.check_detector labels/development cases/development
```
