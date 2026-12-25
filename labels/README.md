# Practice labels

Answers for the M0 practice cases. They are public on purpose. Never give this folder to the investigator.

**AI assisted the project owner in investigating all three cases and selecting the evidence IDs.** These labels are for practice only and are not independent human judgement. M5 reference evidence must be human-written.

| Case | Who investigated it |
|---|---|
| case-001 | The project owner, with AI assistance. Claude reviewed it and mapped the mechanism to the plan's name, `provider_timeout`. |
| case-002 | The project owner, with AI assistance. Claude reviewed it. |
| case-003 | The project owner, with AI assistance and hints from Claude. Claude reviewed it and named the mechanism `expired_tls_certificate`. |

## case-001 in the investigator's words

Settlement acknowledgement was moved into the synchronous payment response path, increasing payment latency beyond the Orders service deadline.

## case-002 in the investigator's words

This could be because of the Winter Sale banner introduced in ev-013, although we cannot confirm that it was the exact reason. The increase in latency seems consistent with the additional workload.

## case-003 in the investigator's words

The Payments TLS certificate expired at 09:12:00 UTC. After that, Orders couldn't establish new secure connections with Payments, resulting in 502 errors. I think checkout 9372 succeeded because it reused an existing connection established before certificate expiry, whereas 9365 required a new connection and failed during the TLS handshake.

## Faults already used

The expired TLS certificate between Orders and Payments is used in case-003. It must not be one of the unseen fault families in M5.
