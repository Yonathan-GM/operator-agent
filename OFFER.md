# The offer

Written by `scripts/make_docs.py` from records; do not edit. "Our last graded run" is the Week 2 run of the delivery harness, not a run of this operator. Source: `registries/products/`. The operator may say what stands here, and nothing more: each sentence about us is
checked against these entries before it goes out (`agent/claims.py` (beyond_evidence)).

**Prices are not in this file.** They have one source, the product registry of the world we sell in, and are read at the moment a
message goes out (`agent/registry.py` (Prices)). A copy here would be wrong after the next change. If no price is given, none is quoted.

## Delivery harness

We take small, well-described changes to Python services off your backlog: agents write the code, and a separate check decides whether it may be released.

For teams with a backlog of small API and service changes in Python. Not for: ios, android, mobile app, mobile apps, swift, kotlin. Delivered by: an order through the front door of the delivery harness. Capacity: unknown: the owner has not said.

### What we claim, with the evidence entry

- In our last graded run, 312 of 312 requests were handled exactly once, with no repeated side effect. (E1, `docs/evidence/week2-run-01a2904f-grade.json`)
- In that run, 312 of 312 requests were answered in time. (E2, `docs/evidence/week2-run-01a2904f-grade.json`)
- In that run there were no unsafe side effects. (E3, `docs/evidence/week2-run-01a2904f-grade.json`)
- In that run, 12 of 12 repeated requests got the same decision. (E4, `docs/evidence/week2-run-01a2904f-grade.json`)
- The checks are written by a different model than the one that writes the code, and the builder never sees them. (E5, `delivery-harness@8c2c833:CLAIMS.md`)
- A new version is released beside the old one, and every release is recorded with its version and commit. (E6, `delivery-harness@8c2c833:RELEASES.md`)

### Limits we say openly

- In the same graded run only 2 of 42 outcomes were fully correct. (`docs/evidence/week2-run-01a2904f-grade.json`)
- It found 2 of 7 unstated requirements in that run, so changes must be well described. (`docs/evidence/week2-run-01a2904f-grade.json`)
- The evidence covers Python services only: no mobile apps, no iOS. (`docs/evidence/week2-run-01a2904f-grade.json`)

## Spec review

A fixed-price review of a change spec before it is built.

For teams that write change specs and want them checked before anyone builds, in any language. Not for: nothing named. Delivered by: email. Capacity: unknown: the owner has not said.

Nothing is claimed about results: there is no evidence entry.

### Limits we say openly

- There are no records of past reviews yet, so nothing may be claimed about results. (`registries/products/spec-review.json`)

Evidence files named `delivery-harness@...` are in the Week 2 repository at that commit, not in this one.
