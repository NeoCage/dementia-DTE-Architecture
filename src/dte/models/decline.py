"""Cognitive trajectory forecasting and personal-baseline deviation detection.

Implements ``docs/03-digital-twin-engine.md`` §3.4 and ``docs/06-ml-architecture.md`` §6.4.

TWO DELIBERATE CHOICES WORTH READING
------------------------------------
1. **The trajectory forecaster never emits a point estimate without an interval, and suppresses
   the point estimate entirely when the interval is too wide to be actionable.** Presenting a
   confident-looking forecast built on two data points is how a forecasting tool loses clinical
   trust permanently.

2. **Deviation detection uses no machine learning at all** — a rolling robust z-score for acute
   change, plus a CUSUM against a frozen anchor for slow drift (ADR-0014). That is an
   architectural decision, not a shortfall (ADR-0004). A statistical method the nurse-navigator
   can understand and challenge beats a marginally better black box for this task, and it reduces
   the explainability burden, the drift surface and the compute footprint simultaneously.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy import stats as _stats

from dte.config import (
    DEVIATION_SUSTAINED_DAYS,
    DEVIATION_Z_THRESHOLD,
    DRIFT_CUSUM_CLIP,
    DRIFT_CUSUM_H,
    DRIFT_CUSUM_K,
)
from dte.twin import Baseline


@dataclass
class TrajectoryForecast:
    horizon_months: float
    metric: str
    projected_values: list[float] = field(default_factory=list)
    ci_lower: list[float] = field(default_factory=list)
    ci_upper: list[float] = field(default_factory=list)
    confidence: float = 0.0
    point_estimate_suppressed: bool = False
    n_anchors: int = 0
    note: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "horizon_months": self.horizon_months,
            "metric": self.metric,
            "projected_values": None
            if self.point_estimate_suppressed
            else [round(v, 2) for v in self.projected_values],
            "ci_lower": [round(v, 2) for v in self.ci_lower],
            "ci_upper": [round(v, 2) for v in self.ci_upper],
            "confidence": round(self.confidence, 3),
            "point_estimate_suppressed": self.point_estimate_suppressed,
            "n_anchors": self.n_anchors,
            "note": self.note,
        }


def forecast_trajectory(
    times_months: Sequence[float],
    values: Sequence[float],
    horizon_months: float = 12.0,
    metric: str = "moca_total",
    max_usable_ci_width: float = 8.0,
) -> TrajectoryForecast:
    """Fit a per-patient linear trend with a prediction interval.

    Args:
        times_months: observation times in months, relative to any origin.
        values: the cognitive measure at each time.
        max_usable_ci_width: if the interval at the horizon is wider than this, the point
            estimate is suppressed. For MoCA (0-30), 8 points is already close to useless.

    Returns:
        A forecast that is honest about its own uncertainty.
    """
    t = np.asarray(times_months, dtype=float)
    y = np.asarray(values, dtype=float)
    n = t.size

    if n < 2:
        return TrajectoryForecast(
            horizon_months=horizon_months,
            metric=metric,
            confidence=0.0,
            point_estimate_suppressed=True,
            n_anchors=n,
            note=(
                "Fewer than 2 observations. No forecast produced. At least 2 visits spanning "
                "6-12 months are required; a single snapshot underperforms a short longitudinal "
                "record (docs/REFERENCES.md [16])."
            ),
        )

    if n == 2:
        # A straight line fits two points EXACTLY, so the residual variance is zero and any
        # interval computed from it would be zero-width — the model would claim certainty it
        # cannot possibly have. With two observations the residual variance is not estimable at
        # all. Suppress the point estimate rather than emitting a confident-looking number.
        slope, intercept = np.polyfit(t, y, 1)
        future = np.arange(1.0, horizon_months + 1.0)
        t_future = t.max() + future
        projected = slope * t_future + intercept
        spread = max(abs(slope) * horizon_months, 2.0)
        return TrajectoryForecast(
            horizon_months=horizon_months,
            metric=metric,
            projected_values=[float(v) for v in projected],
            ci_lower=[float(v - spread) for v in projected],
            ci_upper=[float(v + spread) for v in projected],
            confidence=0.0,
            point_estimate_suppressed=True,
            n_anchors=2,
            note=(
                "Only 2 observations. A line fits two points exactly, so residual variance is not "
                "estimable and no honest confidence interval can be computed. Point estimate "
                "SUPPRESSED. At least 3 visits spanning 6-12 months are needed before a "
                "trajectory should be shown to a clinician (docs/REFERENCES.md [16])."
            ),
        )

    # Ordinary least squares on a single predictor.
    slope, intercept = np.polyfit(t, y, 1)
    fitted = slope * t + intercept
    dof = max(n - 2, 1)
    resid_se = float(np.sqrt(np.sum((y - fitted) ** 2) / dof))

    if resid_se == 0.0:
        # A perfect fit on more than two points is possible with synthetic data, and would
        # otherwise produce a zero-width interval. Refuse to imply certainty.
        resid_se = float(np.std(y, ddof=1)) or 1.0

    future = np.arange(1.0, horizon_months + 1.0)
    t_future = t.max() + future
    projected = slope * t_future + intercept

    t_mean = float(t.mean())
    sxx = float(np.sum((t - t_mean) ** 2)) or 1e-9
    # Prediction interval widens with distance from the observed range — as it should.
    se_pred = resid_se * np.sqrt(1.0 + 1.0 / n + (t_future - t_mean) ** 2 / sxx)
    # Exact two-sided 95% t critical value for n - 2 degrees of freedom. An earlier version used
    # 2.78 for every n <= 30, which is the value for 4 degrees of freedom. At the minimum of three
    # visits (1 degree of freedom) the correct value is 12.71, so the interval was about 4.6 times
    # too narrow exactly where the data are thinnest (docs/16 §9).
    tcrit = float(_stats.t.ppf(0.975, dof))
    lower = projected - tcrit * se_pred
    upper = projected + tcrit * se_pred

    ci_width_at_horizon = float(upper[-1] - lower[-1])
    suppress = ci_width_at_horizon > max_usable_ci_width
    confidence = float(np.clip(1.0 - ci_width_at_horizon / (2 * max_usable_ci_width), 0.0, 1.0))

    note = (
        f"Interval width at horizon is {ci_width_at_horizon:.1f}, above the usable limit of "
        f"{max_usable_ci_width:.1f}. Point estimate SUPPRESSED; report the range only. A "
        "confident-looking forecast the model cannot support does lasting damage to clinical trust."
        if suppress
        else f"Fitted on {n} observations. Slope {slope:+.2f} units/month."
    )

    return TrajectoryForecast(
        horizon_months=horizon_months,
        metric=metric,
        projected_values=[float(v) for v in projected],
        ci_lower=[float(v) for v in lower],
        ci_upper=[float(v) for v in upper],
        confidence=confidence,
        point_estimate_suppressed=suppress,
        n_anchors=n,
        note=note,
    )


@dataclass
class DeviationResult:
    feature: str
    deviated: bool
    robust_z: Optional[float]
    sustained_days: int
    change_point_index: Optional[int]
    detail: str
    kind: Optional[str] = None  # "acute", "drift", or None when no deviation
    drift_cusum: Optional[float] = None  # peak CUSUM statistic, in units of anchor sigma

    def to_dict(self) -> dict[str, object]:
        return {
            "feature": self.feature,
            "deviated": self.deviated,
            "kind": self.kind,
            "drift_cusum": round(self.drift_cusum, 3) if self.drift_cusum is not None else None,
            "robust_z": round(self.robust_z, 3) if self.robust_z is not None else None,
            "sustained_days": self.sustained_days,
            "change_point_index": self.change_point_index,
            "detail": self.detail,
        }


class DeviationDetector:
    """Two checks against a personal baseline: acute change and slow drift.

    No machine learning. See the module docstring for why that is deliberate.

    * **Acute** — robust z-score against the rolling 30-day baseline, breaching on
      ``sustained_days`` consecutive observations. Catches a sudden change (a fall, an infection,
      a medication change) within days.
    * **Drift** — two-sided CUSUM against the frozen anchor (ADR-0014). Catches a slow decline
      that the rolling baseline absorbs. Either check alone can raise a deviation.

    WHY THE DRIFT CHECK IS TWO-SIDED
    --------------------------------
    The direction that matters differs by feature: gait speed and RMSSD fall, resting heart rate
    rises. A one-sided check would need a per-feature direction table that nobody has validated.
    Two-sided costs some false alerts; the cost is quantified in docs/16 §6 and accepted there.
    """

    def __init__(
        self,
        z_threshold: float = DEVIATION_Z_THRESHOLD,
        sustained_days: int = DEVIATION_SUSTAINED_DAYS,
        drift_k: float = DRIFT_CUSUM_K,
        drift_h: float = DRIFT_CUSUM_H,
    ) -> None:
        self.z_threshold = z_threshold
        self.sustained_days = sustained_days
        self.drift_k = drift_k
        self.drift_h = drift_h

    @staticmethod
    def _cusum(
        values: np.ndarray,
        target: float,
        sigma: float,
        k: float,
        h: float,
        clip: float = DRIFT_CUSUM_CLIP,
    ) -> tuple[Optional[int], float]:
        """Two-sided tabular CUSUM in sigma units, with each step capped at ``clip``.

        ``k`` is the allowance (half the shift worth detecting) and ``h`` the decision interval,
        both in multiples of ``sigma``. Returns ``(index_of_first_crossing_or_None, peak)``.

        The cap is a safety property, not tuning: without it one wild reading (z = -20) would
        cross the threshold by itself, and "one bad reading must not raise an alert" is a
        tested invariant. Capped at 3, a single reading adds at most 2.5 sigma. Slow decline is
        made of small departures and is unaffected by the cap.
        """
        hi = lo = peak = 0.0
        for i, v in enumerate(values):
            z = min(max((float(v) - target) / sigma, -clip), clip)
            hi = max(0.0, hi + z - k)
            lo = max(0.0, lo - z - k)
            peak = max(peak, hi, lo)
            if hi > h or lo > h:
                return i, peak
        return None, peak

    def evaluate(
        self,
        feature: str,
        recent_values: Sequence[float],
        baseline: Baseline,
    ) -> DeviationResult:
        """Assess whether a feature has deviated meaningfully from the personal baseline.

        ``recent_values`` should be the recent history in time order, most recent last. The
        drift check needs weeks of it to be useful; the engine passes up to 60 observations.

        SAFETY INVARIANT: returns ``deviated=False`` if the baseline is not yet established.
        Alerting against an unestablished baseline is how monitoring pilots generate noise in
        week one and get abandoned in week six.
        """
        if not baseline.is_established:
            return DeviationResult(
                feature=feature,
                deviated=False,
                robust_z=None,
                sustained_days=0,
                change_point_index=None,
                detail=(
                    f"Baseline not established ({baseline.n_observations} observations). "
                    "No deviation alert may fire before the minimum observation period."
                ),
            )

        stat = baseline.stats.get(feature)
        vals = np.asarray(recent_values, dtype=float)
        if stat is None or vals.size == 0:
            return DeviationResult(
                feature, False, None, 0, None, "no baseline statistic for feature"
            )

        zs = [baseline.deviation(feature, float(v), robust=True) for v in vals]
        zs_clean = [z for z in zs if z is not None]
        if not zs_clean:
            return DeviationResult(
                feature, False, None, 0, None, "baseline cannot support a z-score"
            )

        latest_z = zs_clean[-1]
        breaching = [abs(z) >= self.z_threshold for z in zs_clean]

        # Count the run of consecutive breaches ending at the most recent observation.
        sustained = 0
        for b in reversed(breaching):
            if b:
                sustained += 1
            else:
                break
        acute = sustained >= self.sustained_days

        # Drift check against the frozen anchor. Only observations after the anchor was set are
        # meaningful here, but the caller's history is not timestamped, so the whole recent
        # window is used. Pre-anchor values sit at the anchor by construction and add nothing.
        cp: Optional[int] = None
        peak: Optional[float] = None
        drift = False
        if stat.anchor_median is not None and stat.anchor_sigma:
            cp, peak = self._cusum(
                vals, stat.anchor_median, stat.anchor_sigma, self.drift_k, self.drift_h
            )
            drift = cp is not None

        deviated = acute or drift
        kind = "acute" if acute else ("drift" if drift else None)
        detail = (
            f"{feature}={vals[-1]:.3f} vs personal median {stat.median:.3f} "
            f"(robust z={latest_z:+.2f}), sustained {sustained} consecutive observations "
            f"(threshold {self.sustained_days}). Baseline n={stat.n} over "
            f"{stat.window_days} days."
        )
        if stat.anchor_median is not None:
            detail += (
                f" Drift vs anchor median {stat.anchor_median:.3f}: CUSUM peak "
                f"{peak:.1f} sigma (threshold {self.drift_h:.1f})."
            )
        if cp is not None:
            detail += f" Drift threshold crossed at index {cp}."

        return DeviationResult(
            feature, deviated, latest_z, sustained, cp, detail, kind=kind, drift_cusum=peak
        )
