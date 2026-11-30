"""Subgroup fairness gate — the only gate with unconditional release-blocking authority.

Implements ``docs/07-validation-and-benchmarks.md`` §7.4 and
``docs/adr/0007-subgroup-fairness-gate.md``.

WHY THIS EXISTS
---------------
Aggregate accuracy hides subgroup failure completely. A model can report 88% overall while
performing far worse for one group, and nothing on the dashboard says so. And a gap does not close
by itself as datasets grow; it closes through deliberate rebalancing and explicit fairness
constraints (docs/REFERENCES.md [13]).

An earlier version of this docstring quoted a specific "fifteen to twenty point" loss on minority
populations. docs/07 §7.2 records that this citation could not be verified and removed it; the
claim is removed here too. The argument for the gate does not depend on it (ADR-0015).

THREE RULES THAT MAKE THIS REAL RATHER THAN DECORATIVE
------------------------------------------------------
1. It runs automatically in CI, not as a manual review step. A gate a human has to remember to run
   is a gate that gets skipped under deadline pressure — which is exactly when a biased model is
   most likely to ship.
2. **"Not enough data to certify" BLOCKS THE RELEASE TOO.** The alternative, shipping uncertified
   and assuming it is fine, is precisely how gaps reach production. If a subgroup cannot be
   certified, the documented intended population must be narrowed IN WRITING to exclude it, so the
   limitation is visible to every clinician who uses the tool.
3. Remediation is rebalancing and fairness constraints, never waiting for more data.

A NOTE ON THE 10-POINT THRESHOLD
--------------------------------
It is a judgement call, not a derived constant, and it is recorded as one (ADR-0007).

WHY A POINT ESTIMATE IS NOT ENOUGH (ADR-0015)
---------------------------------------------
With n = 30 and accuracy near 80%, the 95% margin of error on a subgroup's accuracy is about
+/-14 points (docs/16 §8) — wider than the 10-point gap the gate exists to detect. A measured gap
of 3 points on 30 people is consistent with a true gap of 17. So a subgroup passes only if the
UPPER 95% bound of its gap is within the threshold, on accuracy, sensitivity and false-positive
rate. A subgroup too small for that is "not enough data to certify", which blocks under rule 2.

The bound uses a Wilson interval on the subgroup's metric and treats the population value as
fixed. That is a simplification (the population includes the subgroup and has its own error),
and it errs slightly toward passing; it is recorded here rather than hidden.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from dte.config import MAX_SUBGROUP_GAP, MIN_SUBGROUP_N


def _sensitivity(y_true: np.ndarray, y_pred: np.ndarray) -> Optional[float]:
    pos = y_true == 1
    return float(np.mean(y_pred[pos] == 1)) if pos.any() else None


def _false_positive_rate(y_true: np.ndarray, y_pred: np.ndarray) -> Optional[float]:
    neg = y_true == 0
    return float(np.mean(y_pred[neg] == 1)) if neg.any() else None


def _accuracy(y_true: np.ndarray, y_pred: np.ndarray) -> Optional[float]:
    return float(np.mean(y_true == y_pred)) if y_true.size else None


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion. Behaves sensibly at 0% and 100%."""
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return float(max(0.0, centre - half)), float(min(1.0, centre + half))


def _metric_counts(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, tuple[int, int]]:
    """(successes, denominator) for each gated metric."""
    pos = y_true == 1
    neg = y_true == 0
    return {
        "accuracy": (int(np.sum(y_true == y_pred)), int(y_true.size)),
        "sensitivity": (int(np.sum(y_pred[pos] == 1)), int(pos.sum())),
        "false_positive_rate": (int(np.sum(y_pred[neg] == 1)), int(neg.sum())),
    }


@dataclass
class SubgroupMetrics:
    attribute: str
    group: str
    n: int
    accuracy: Optional[float] = None
    sensitivity: Optional[float] = None
    false_positive_rate: Optional[float] = None
    certifiable: bool = True
    reason: str = ""
    gaps: dict[str, float] = field(default_factory=dict)
    gap_upper_bounds: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        def r(v: Optional[float]) -> Optional[float]:
            return round(v, 4) if v is not None else None

        return {
            "attribute": self.attribute,
            "group": self.group,
            "n": self.n,
            "accuracy": r(self.accuracy),
            "sensitivity": r(self.sensitivity),
            "false_positive_rate": r(self.false_positive_rate),
            "certifiable": self.certifiable,
            "reason": self.reason,
            "gaps": {k: round(v, 4) for k, v in self.gaps.items()},
            "gap_upper_bounds": {k: round(v, 4) for k, v in self.gap_upper_bounds.items()},
        }


@dataclass
class FairnessReport:
    """The gate's verdict. ``passed=False`` blocks a release, unconditionally."""

    passed: bool
    max_gap: Optional[float]
    max_gap_group: Optional[str]
    population_accuracy: Optional[float]
    threshold: float = MAX_SUBGROUP_GAP
    min_subgroup_n: int = MIN_SUBGROUP_N
    subgroups: list[SubgroupMetrics] = field(default_factory=list)
    uncertifiable: list[str] = field(default_factory=list)
    imprecise: list[str] = field(default_factory=list)
    max_gap_metric: Optional[str] = None
    max_gap_upper: Optional[float] = None
    blocking_reasons: list[str] = field(default_factory=list)
    remediation: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "max_gap": round(self.max_gap, 4) if self.max_gap is not None else None,
            "max_gap_group": self.max_gap_group,
            "max_gap_metric": self.max_gap_metric,
            "max_gap_upper": round(self.max_gap_upper, 4)
            if self.max_gap_upper is not None
            else None,
            "imprecise": self.imprecise,
            "population_accuracy": round(self.population_accuracy, 4)
            if self.population_accuracy is not None
            else None,
            "threshold": self.threshold,
            "min_subgroup_n": self.min_subgroup_n,
            "subgroups": [s.to_dict() for s in self.subgroups],
            "uncertifiable": self.uncertifiable,
            "blocking_reasons": self.blocking_reasons,
            "remediation": self.remediation,
        }

    def summary(self) -> str:
        verdict = "PASSED" if self.passed else "BLOCKED"
        gap = f"{self.max_gap:.1%}" if self.max_gap is not None else "n/a"
        return (
            f"Fairness gate {verdict}. max_gap={gap} (threshold {self.threshold:.0%}) "
            f"across {len(self.subgroups)} subgroups; {len(self.uncertifiable)} uncertifiable, "
            f"{len(self.imprecise)} too imprecise to rule out a gap above the threshold."
        )


def evaluate_fairness(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    attributes: dict[str, Sequence[str]],
    threshold: float = MAX_SUBGROUP_GAP,
    min_n: int = MIN_SUBGROUP_N,
) -> FairnessReport:
    """Run the gate.

    Args:
        y_true: ground-truth labels.
        y_pred: model predictions.
        attributes: mapping of attribute name to per-sample group labels. Expected keys in a real
            deployment: ``age_band``, ``sex``, ``race_ethnicity`` (where lawfully collected),
            ``primary_language``, ``education_band``, ``site``. These are used for EVALUATION
            ONLY and must never be model inputs.
        threshold: maximum permitted gap, as a proportion (0.10 = 10 percentage points).
        min_n: minimum samples for a subgroup to be certifiable.

    Returns:
        A :class:`FairnessReport`. ``passed=False`` means the release is blocked.
    """
    yt = np.asarray(y_true, dtype=int)
    yp = np.asarray(y_pred, dtype=int)
    if yt.shape != yp.shape:
        raise ValueError("y_true and y_pred must have the same shape")

    population_accuracy = _accuracy(yt, yp)
    pop_counts = _metric_counts(yt, yp)

    subgroups: list[SubgroupMetrics] = []
    uncertifiable: list[str] = []
    imprecise: list[str] = []
    gaps: list[tuple[float, str, str, float]] = []

    for attr, labels in attributes.items():
        lab = np.asarray(labels, dtype=object)
        if lab.shape[0] != yt.shape[0]:
            raise ValueError(f"attribute '{attr}' length does not match y_true")
        for group in sorted({str(g) for g in lab}):
            mask = lab.astype(str) == group
            n = int(mask.sum())
            m = SubgroupMetrics(attribute=attr, group=group, n=n)

            if n < min_n:
                m.certifiable = False
                m.reason = (
                    f"n={n} is below the minimum of {min_n}. CANNOT CERTIFY. "
                    "Collect more data, or narrow the documented intended population in writing "
                    "to exclude this group."
                )
                uncertifiable.append(f"{attr}={group} (n={n})")
                subgroups.append(m)
                continue

            m.accuracy = _accuracy(yt[mask], yp[mask])
            m.sensitivity = _sensitivity(yt[mask], yp[mask])
            m.false_positive_rate = _false_positive_rate(yt[mask], yp[mask])

            sub_counts = _metric_counts(yt[mask], yp[mask])
            notes: list[str] = []
            for metric, (k, d) in sub_counts.items():
                pk, pd = pop_counts[metric]
                if d == 0 or pd == 0:
                    imprecise.append(f"{attr}={group}: no cases to measure {metric}")
                    continue
                pop_val = pk / pd
                gap = abs(k / d - pop_val)
                lo, hi = wilson_interval(k, d)
                upper = max(abs(lo - pop_val), abs(hi - pop_val))
                m.gaps[metric] = gap
                m.gap_upper_bounds[metric] = upper
                gaps.append((gap, f"{attr}={group}", metric, upper))
                notes.append(f"{metric} gap {gap:.1%} (95% upper bound {upper:.1%})")
                if upper > threshold and gap <= threshold:
                    imprecise.append(
                        f"{attr}={group}: {metric} gap {gap:.1%} but cannot rule out "
                        f"{upper:.1%} (n={d})"
                    )
            m.reason = "; ".join(notes)

            subgroups.append(m)

    worst = max(gaps, key=lambda x: x[0]) if gaps else None
    max_gap = worst[0] if worst else None
    max_gap_group = worst[1] if worst else None
    max_gap_metric = worst[2] if worst else None
    max_gap_upper = max((g[3] for g in gaps), default=None)

    blocking: list[str] = []
    remediation: list[str] = []

    if max_gap is not None and max_gap > threshold:
        blocking.append(
            f"Subgroup {max_gap_metric} gap {max_gap:.1%} for {max_gap_group} exceeds the "
            f"{threshold:.0%} threshold."
        )
        remediation.append(
            "Rebalance the training data for the affected subgroup and add explicit fairness "
            "constraints. Do NOT wait for a larger dataset — the gap does not close on its own "
            "(docs/REFERENCES.md [13])."
        )

    if imprecise:
        blocking.append(
            f"{len(imprecise)} subgroup measurement(s) are too imprecise to certify a gap within "
            f"{threshold:.0%}: {'; '.join(imprecise)}."
        )

    if uncertifiable or imprecise:
        if uncertifiable:
            blocking.append(
                f"{len(uncertifiable)} subgroup(s) cannot be certified: {', '.join(uncertifiable)}."
            )
        remediation.append(
            "Either collect enough data to certify these subgroups, or narrow the model's "
            "documented intended population IN WRITING so the limitation is visible to every "
            "clinician who uses the tool. Shipping uncertified is not an option."
        )

    return FairnessReport(
        passed=not blocking,
        max_gap=max_gap,
        max_gap_group=max_gap_group,
        population_accuracy=population_accuracy,
        threshold=threshold,
        min_subgroup_n=min_n,
        subgroups=subgroups,
        uncertifiable=uncertifiable,
        imprecise=imprecise,
        max_gap_metric=max_gap_metric,
        max_gap_upper=max_gap_upper,
        blocking_reasons=blocking,
        remediation=remediation,
    )
