# ADR-0015: The fairness gate must rule out a gap, not just fail to measure one

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Model owner, clinical owner, data-governance officer, patient/family representative
- **Relates to:** B1.3 · [ADR-0007](0007-subgroup-fairness-gate.md) (extends; does not supersede) · [§16 Worked by hand](../16-worked-by-hand.md#8-how-many-people-a-fairness-check-needs)

## Context

ADR-0007 blocks a release when any subgroup's gap to the population exceeds 10 points, or when a
subgroup has fewer than 30 people. Two problems were found when the numbers were worked by hand.

1. **n = 30 cannot certify a 10-point gap.** At 80% accuracy (🟡 ILLUSTRATIVE arithmetic) the 95% margin of error on a
   subgroup of 30 is about ±14 points. A measured gap of 3 points is consistent with a true gap
   of 17. The gate was passing subgroups it had no statistical basis to pass.
2. **Only accuracy was checked.** ADR-0007 says the gap applies "on every metric". The code
   checked accuracy alone. A model can have identical accuracy in two groups while missing far
   more true cases in one of them, which is the error that matters most for screening.

Separately, ADR-0007's context cites a "fifteen to twenty point" loss (refs [14][19]) that docs/07
§7.2 records as unverifiable. ADRs are not edited once merged, so this ADR records that the claim
should not be relied on. The case for the gate does not depend on it.

## Decision

1. The gate checks **accuracy, sensitivity and false-positive rate** for every subgroup.
2. For each, it computes a 95% Wilson interval on the subgroup's value and the largest distance
   from that interval to the population value (the **upper bound of the gap**).
3. A subgroup is certified only if every upper bound is within the threshold. A subgroup whose
   point gap is within 10 points but whose upper bound is not is reported as **imprecise**, and
   imprecise blocks a release under ADR-0007 rule 2 ("not enough data to certify blocks too").
4. `n ≥ 30` remains as a hard floor below which no metric is reported.

## Consequences

### Positive
- The gate now says what it can actually support. A pass means "a gap above 10 points has been
  ruled out", not "a gap above 10 points was not observed".
- Sensitivity gaps are visible. On the repository's own synthetic biased cohort, the largest gap is
  on sensitivity, not accuracy.

### Negative
- **Much larger subgroups are needed.** Certifying ±5 points at 80% accuracy needs about 250
  people per subgroup; sensitivity needs that many *positive cases* in the subgroup
  (🟡 ILLUSTRATIVE arithmetic, §16.8). Small-site deployment becomes harder still, strengthening
  the case for federated evaluation (ADR-0003).
- The CI "fair cohort must pass" step now uses a synthetic cohort of 12,000 instead of 2,000.

### Neutral / accepted costs
- The population value is treated as fixed, though it has its own error and includes the
  subgroup. This errs slightly toward passing and is recorded rather than hidden.
- Calibration and AUC, also listed in ADR-0007, are still not gated.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| Raise `MIN_SUBGROUP_N` to 250 | A single n ignores that sensitivity depends on positive cases, not people, and that precision depends on the metric's value. |
| Report the interval but do not block | Reporting without authority is documentation, not a control (ADR-0007). |
| Bootstrap intervals | Heavier and harder for a clinical committee to check by hand; Wilson is exact enough and explicable. |

## How this is enforced

- `evaluate_fairness` and `wilson_interval` in
  [`src/dte/fairness/subgroup.py`](../../src/dte/fairness/subgroup.py).
- Tests: `TestPrecisionIsRequired` in `tests/test_fairness.py`; the imprecise-subgroup and
  sensitivity-gap tests fail on the previous code.
- CI: `fairness-gate` job in `.github/workflows/ci.yml`, including a large biased cohort that must
  still block.

## Revisit if

The team adopts a formal fairness constraint (for example equalised odds) or a validated method
for the population's own uncertainty.
