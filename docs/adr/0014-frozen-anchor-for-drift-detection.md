# ADR-0014: Detect slow drift against a frozen anchor, not only against a rolling baseline

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Model owner, clinical owner
- **Relates to:** B2.1 · [§3.1](../03-digital-twin-engine.md) · Principle P1 · [§16 Worked by hand](../16-worked-by-hand.md#6-slow-decline-and-a-baseline-that-moves)

## Context

The twin compares a person to their own baseline (P1). Until this decision there was one baseline,
and it was updated by every new reading, including the readings being tested.

That works for a **sudden** change: the change is tested against a month of normal days and stands
out. It fails for a **slow, steady** decline — the usual course of dementia. Each low reading pulls
the baseline median down and widens its spread, so the decline never looks unusual against its own
recent past. In a synthetic test (🟡 ILLUSTRATIVE, §16.6), a decline of about 0.045 m/s per month in
walking speed was caught in only 11 of 25 runs within 140 days, a median of 87 days after onset. The CUSUM change-point that existed in the
code was calculated but could not raise an alert.

A second defect made the baseline's behaviour hard to reason about: it held `window_days * 24`
values, which with daily data is about two years, while the documentation promised 30 days.

## Decision

1. **Two references per feature.** A *rolling* 30-day baseline (time-based, as documented) answers
   "is today unusual?". A *frozen anchor* — median and spread captured once, after a full 30-day
   window — answers "has this person drifted from where they started?".
2. **Two checks, either of which can raise a deviation.** The existing acute check (robust
   |z| ≥ 2 on 3 consecutive observations, rolling baseline). A new drift check: two-sided CUSUM
   against the anchor, `k = 0.5`, `h = 8` (in anchor-sigma units), each step capped at ±3.
3. **A deliberately wide anchor spread.** The larger of the MAD-based and ordinary standard
   deviation, widened by `sqrt((1 + r) / (1 - r))` for lag-1 autocorrelation `r` (clipped to
   [0, 0.8]).
4. **Re-anchoring is a clinical action.** `Baseline.reanchor()` exists for after a clinician
   accepts a new level as the person's new normal. It must never run on a schedule.

## Consequences

### Positive
- In the same synthetic test, slow decline is detected in 25 of 25 runs, median 41 days after
  onset with independent daily noise and 55 days with correlated noise (🟡 ILLUSTRATIVE, §16.6).
- The baseline window now matches its documentation.

### Negative
- New false alerts. With synthetic stationary data: about 0.2 drift alerts per feature per
  patient-year with independent noise, 0.7 with lag-1 correlation of 0.5 (🟡 ILLUSTRATIVE). These
  count against the agreed weekly alert ceiling (§3.7).
- The drift check is silent until day 30, later than the acute check (day 14).
- A confirmed decline keeps re-alerting until someone re-anchors. The alert budget's
  same-driver de-duplication limits this to once a week.

### Neutral / accepted costs
- `k`, `h`, the cap and the anchor size were chosen from a synthetic trade-off sweep, not real data.
  They are calibration parameters and are expected to change.
- Two-sided, because the harmful direction differs by feature and no validated direction table
  exists.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| Freeze the whole baseline after establishment | Loses the acute check's ability to track ordinary seasonal change; a sudden change would then be judged against a stale month. |
| Exclude the last N days from the rolling baseline | Delays absorption but does not stop it; any decline slower than N days still disappears. |
| Anchor at the 14-day minimum | The median and spread from 14 points were noisy enough to dominate false drift alerts in the sweep (§16.6). |
| One-sided CUSUM per feature | Needs a per-feature "bad direction" table that nobody has validated. |

## How this is enforced

- `RollingStat.freeze_anchor`, `Baseline.reanchor` in [`src/dte/twin.py`](../../src/dte/twin.py).
- `DeviationDetector` in [`src/dte/models/decline.py`](../../src/dte/models/decline.py).
- Constants `ANCHOR_MIN_OBSERVATIONS`, `DRIFT_CUSUM_K`, `DRIFT_CUSUM_H`, `DRIFT_CUSUM_CLIP` in
  [`src/dte/config.py`](../../src/dte/config.py).
- Tests: `TestSlowDriftDetection` in `tests/test_models.py`, `TestWindowAndAnchor` in
  `tests/test_twin.py`. The slow-decline test fails on the previous code.
- Reproduction: `python scripts/worked_examples.py --section 6`.

## Revisit if

Real longitudinal data show a different false-alert rate or decline speed, or the receiving team
reports that drift alerts are crowding out acute ones within the weekly ceiling.
