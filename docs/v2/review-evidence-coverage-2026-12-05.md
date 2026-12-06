# Review evidence coverage — 2026-12-05

Read-only audit of project `test1`; no user data, jobs, or preferences were
changed.

| Measure | Count |
|---|---:|
| Retained observations | 611,250 |
| Production observations | 310,958 (21 older ML-disabled generations), none with evidence |
| Non-Production completed ML observations | 300,292 (19 ML-enabled generations), all with evidence |
| Complete generations | 40 |
| Native generations / physical ROI total | 52 / 710,295 |
| Evidence rows | 359,951 = 300,292 complete ML + 59,659 successful packets in 7 running runs |
| Pending items without evidence | 97 |
| ML runs | 26 = 19 complete + 7 running |
| Recipe jobs | 52 = 40 succeeded (21 old non-ML + 19 ML) + 12 dead letters (5 old lease expiry, 7 Oracle connection refusal) |
| Assets without a completed ML generation | 2 |

Observation identity is the immutable versioned observation/revision identity;
lookalike generations do not share observations or evidence. Review eligibility
now uses a successful packet per ROI even when its parent run remains running,
while preserving the run's status for provenance. A real interrupted-run ROI
was checked after deployment: its evidence is visible and its parent status is
still `running`. Retained population and Production preferences were unchanged.

Registry interaction: text entry commits comma-separated descriptors on comma,
Enter or paste, with removable chips and no Add button. Published vocabulary concepts
remain immutable. The tile ML badge is classifier confidence as a percent;
prototype similarity is separate. Disagreement means classifier class differs
from prototype class, not human-label disagreement.

Validation: 24 focused descriptor/evidence/migration backend checks and 20
adjacent API/finalization/interchange checks passed. Three browser flows passed,
covering delayed queued entry, stale-write recovery, explicit-ID suggestions,
ML confidence and disagreement filtering. Light 1440×900, dark 1280×800 and
narrow 390×820 captures were inspected. Svelte, API-client, contract and
production-build checks passed. Migration 0070 was applied locally and the
authenticated API reloaded. No user tags or inference jobs were created.

