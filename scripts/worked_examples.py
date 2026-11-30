#!/usr/bin/env python3
"""Reproduce every number in docs/16-worked-by-hand.md.

Run:  PYTHONPATH=src python scripts/worked_examples.py            # all sections
      PYTHONPATH=src python scripts/worked_examples.py --section 6

Every figure printed here is 🟡 ILLUSTRATIVE: it comes from a hand-sized example or from this
repository's synthetic generator. No real patient contributed to any of it.

Each section calls the repository's own code where the code exists, so the document and the
implementation cannot drift apart silently. Sections 6 and 8 are slow-ish (simulation); the rest
are instant.
"""

from __future__ import annotations

import argparse
import math
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
from scipy import stats

from dte.config import (
    BANDS,
    DAILY_CUE_BUDGET,
    MAX_DISTRESS_RATE,
    MAX_SUBGROUP_GAP,
    MIN_SUBGROUP_N,
)
from dte.fairness.subgroup import wilson_interval
from dte.fusion.detector import PLACE_SIGNIFICANCE, FusionInput, OpportunityDetector
from dte.models.decline import DeviationDetector, forecast_trajectory
from dte.signals.hrv import _agitation_index
from dte.twin import Baseline, RollingStat

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def header(n: int, title: str) -> None:
    print(f"\n{'=' * 78}\n§{n}  {title}\n{'=' * 78}")


# --------------------------------------------------------------------------- §1
def s1_rmssd() -> None:
    header(1, "From heartbeats to a feature: RMSSD by hand")
    rr = np.array([800.0, 820.0, 790.0, 810.0, 780.0])
    d = np.diff(rr)
    print(f"R-R intervals (ms):        {rr.tolist()}")
    print(f"successive differences:    {d.tolist()}")
    print(f"squared:                   {(d**2).tolist()}")
    print(f"mean of squares:           {np.mean(d**2):.1f}")
    print(f"RMSSD = sqrt(mean):        {math.sqrt(np.mean(d**2)):.2f} ms")
    print(f"heart rate = 60000/mean:   {60000 / rr.mean():.1f} bpm")
    print("(the production function also needs >= 10 beats; this is the arithmetic only)")


# --------------------------------------------------------------------------- §2
def s2_robust_z() -> None:
    header(2, "Is today unusual for this person? Robust z by hand")
    week = [1.02, 0.98, 1.00, 1.05, 0.97, 1.01, 0.99]
    s = RollingStat(window_days=30)
    for v in week:
        s.update(v)
    print(f"7 days of walking speed (m/s): {week}")
    print(f"median = {s.median:.2f}, MAD = {s.mad:.2f}")
    today = 0.94
    print(
        f"today {today}: robust z = 0.6745 x ({today} - {s.median:.2f}) / {s.mad:.2f} "
        f"= {s.robust_z(today):+.2f}"
    )
    print(
        f"ordinary z for comparison: mean {s.mean:.4f}, sd {s.std:.4f}, z = {s.z_score(today):+.2f}"
    )
    s.update(1.40)
    print("\nadd one wild reading (1.40, e.g. phone carried in a car):")
    print(
        f"  mean -> {s.mean:.4f}, sd -> {s.std:.4f}; ordinary z of 0.94 -> {s.z_score(today):+.2f}"
    )
    print(
        f"  median -> {s.median:.3f}, MAD -> {s.mad:.3f}; "
        f"robust z of 0.94 -> {s.robust_z(today):+.2f}"
    )


# --------------------------------------------------------------------------- §3
def s3_agitation() -> None:
    header(3, "The agitation veto by hand")
    rmssd, lfhf = 20.0, 2.5
    t1 = 1 - rmssd / 45.0
    t2 = (lfhf - 1.0) / 3.0
    print(f"RMSSD term:  1 - {rmssd:.0f}/45 = {t1:.3f}, weight 0.45 -> {0.45 * t1:.3f}")
    print(f"LF/HF term:  ({lfhf} - 1)/3 = {t2:.3f}, weight 0.35 -> {0.35 * t2:.3f}")
    print("no movement channel: weights renormalised over 0.80")
    print(
        f"index = ({0.45 * t1:.3f} + {0.35 * t2:.3f}) / 0.80 = {_agitation_index(rmssd, lfhf):.3f}"
        f"  (veto at 0.70 -> cue allowed)"
    )
    print(f"with movement irregularity 0.6: {_agitation_index(rmssd, lfhf, 0.6):.3f}")
    print(
        f"RMSSD alone vetoes when 1 - r/45 > 0.70, i.e. r < {45 * 0.30:.1f} ms; "
        f"check r=13: {_agitation_index(13.0, None):.3f}"
    )


# --------------------------------------------------------------------------- §4
def s4_fusion() -> None:
    header(4, "How much does the brain signal decide? The fusion score by hand")
    d = OpportunityDetector()
    w = d.weights
    ctx = PLACE_SIGNIFICANCE["known-significant"]
    content = 1.0
    print(f"weights {w}, threshold {d.threshold}")
    print(
        f"meaningful place = {ctx}, 2 photos -> content = {content}, quality 0.9 (no attenuation)"
    )
    fixed = w["context"] * ctx + w["content"] * content
    print(f"context + content = {w['context']} x {ctx} + {w['content']} x {content} = {fixed:.3f}")
    need = (d.threshold - fixed) / w["neural"]
    print(f"neural score needed = ({d.threshold} - {fixed:.3f}) / {w['neural']} = {need:.4f}")
    print(f"neural score = z / 3, so z needed = {3 * need:.3f}")
    base = dict(
        place_class="known-significant",
        hour_of_day=10,
        agitation_index=0.3,
        eligible_content_count=2,
        signal_quality=0.9,
        consent_permits_cue=True,
    )
    for z in (0.0, 0.3, 0.42, 1.0):
        r = d.decide(FusionInput(theta_alpha_z=z, **base))
        print(f"  code check, theta z={z:<4}: {r.explain()}")
    top = w["context"] * 1.0 + w["content"] * 1.0
    print(f"best possible score with NO neural signal: {top:.2f} (threshold {d.threshold})")
    print(f"P(z >= 0.42) for a standard normal (noise alone): {stats.norm.sf(0.42):.2f}")


# --------------------------------------------------------------------------- §5
def _ar1(n: int, rho: float, rng: np.random.Generator) -> np.ndarray:
    x = np.empty(n)
    prev = 0.0
    for i in range(n):
        prev = rho * prev + math.sqrt(1 - rho**2) * rng.standard_normal()
        x[i] = prev
    return x


def s5_false_alarms() -> None:
    header(5, "How many false alerts? The acute check by arithmetic")
    p = 2 * stats.norm.sf(2.0)
    print(f"P(|z| >= 2) on one day (normal):       {p:.4f}")
    print(f"P(3 days in a row) if days independent: {p:.4f}^3 = {p**3:.2e}")
    print(f"expected per patient-year:              365 x {p**3:.2e} = {365 * p**3:.3f}")
    print(
        "\nbut daily readings are correlated. Simulated, 2000 patient-years each, known baseline:"
    )
    rng = np.random.default_rng(0)
    rates = {}
    for rho in (0.0, 0.5, 0.8):
        x = _ar1(365 * 2000, rho, rng)
        b = (np.abs(x) >= 2).astype(int)
        run3 = b[2:] & b[1:-1] & b[:-2]
        onsets = int(((run3[1:] == 1) & (run3[:-1] == 0)).sum())
        rates[rho] = onsets / 2000
        print(
            f"  lag-1 correlation {rho}: {rates[rho]:.3f} false alerts per feature per patient-year"
        )
    feats, patients, ceiling = 6, 100, 11
    per_week = rates[0.5] * feats * patients / 52
    print(
        f"\n{feats} features x {patients} patients at correlation 0.5: "
        f"{rates[0.5]:.3f} x {feats} x {patients} / 52 = {per_week:.1f} false alerts per week"
    )
    print(
        f"against a weekly ceiling of {ceiling}: "
        f"{per_week / ceiling:.0%} of it used before any real alert"
    )


# --------------------------------------------------------------------------- §6
def _series(
    kind: str,
    days: int,
    rng: np.random.Generator,
    rho: float = 0.0,
    onset: int = 60,
    sd: float = 0.05,
) -> np.ndarray:
    noise = _ar1(days, rho, rng)
    out = np.empty(days)
    for d in range(days):
        if kind == "none" or d < onset:
            drop = 0.0
        elif kind == "step":
            drop = 0.15
        else:  # slow: 0.0015 m/s per day, about 0.045 m/s per month
            drop = 0.0015 * (d - onset)
        out[d] = 1.0 + sd * noise[d] - drop
    return out


def _run(x: np.ndarray, previous: bool) -> list:
    """Feed one series day by day, evaluating as the engine does (60-observation history).

    previous=True reproduces the old behaviour by configuration: a window of 720 values and no
    drift check.
    """
    b = Baseline(window_days=720) if previous else Baseline()
    det = DeviationDetector(drift_h=float("inf")) if previous else DeviationDetector()
    hist: list[float] = []
    out = []
    for d, v in enumerate(x):
        b.update({"g": float(v)}, at=T0 + timedelta(days=d))
        hist.append(float(v))
        out.append(det.evaluate("g", hist[-60:], b) if d >= 14 else None)
    return out


def _first_after(states: list, start: int) -> int | None:
    for d in range(start, len(states)):
        if states[d] is not None and states[d].deviated:
            return d - start
    return None


def _onsets(states: list, kind: str | None = None) -> int:
    n, prev = 0, False
    for r in states:
        cur = r is not None and r.deviated and (kind is None or r.kind == kind)
        if cur and not prev:
            n += 1
        prev = cur
    return n


def s6_slow_decline() -> None:
    header(6, "Slow decline and a baseline that moves")
    print("walking speed 1.00 m/s, daily noise sd 0.05; onset at day 60")
    print("step = drop of 0.15 at once; slow = 0.0015 m/s per day (~0.045 per month)\n")
    for label, previous in (("PREVIOUS behaviour", True), ("NEW behaviour (ADR-0014)", False)):
        print(label)
        for kind, days, seeds in (("step", 180, 25), ("slow", 200, 25)):
            delays = [
                _first_after(
                    _run(_series(kind, days, np.random.default_rng(100 + s)), previous), 60
                )
                for s in range(seeds)
            ]
            found = [d for d in delays if d is not None]
            med = f"median {np.median(found):.0f} days" if found else "-"
            print(f"  {kind:<4}: detected {len(found)}/{seeds}, {med}")
        b = Baseline(window_days=720) if previous else Baseline()
        for d, v in enumerate(_series("slow", 180, np.random.default_rng(1))):
            b.update({"g": float(v)}, at=T0 + timedelta(days=d))
        st = b.stats["g"]
        print(
            f"  after 120 days of slow decline: rolling median {st.median:.3f}, "
            f"spread {st.mad / 0.6745:.3f}, values held {st.n}"
        )
    print("\nfalse alerts on stable synthetic data (NEW behaviour), 40 patient-years each:")
    for rho in (0.0, 0.5):
        runs = [_run(_series("none", 380, np.random.default_rng(s), rho), False) for s in range(40)]
        drift = np.mean([_onsets(r, "drift") for r in runs])
        acute = np.mean([_onsets(r, "acute") for r in runs])
        print(
            f"  correlation {rho}: drift {drift:.2f}, acute {acute:.2f} "
            "per feature per patient-year"
        )
    slow_ar = [
        _first_after(_run(_series("slow", 200, np.random.default_rng(100 + s), 0.5), False), 60)
        for s in range(25)
    ]
    found = [d for d in slow_ar if d is not None]
    print(
        f"slow decline with correlation 0.5: detected {len(found)}/25, "
        f"median {np.median(found):.0f} days"
    )


# --------------------------------------------------------------------------- §7
def s7_bandit() -> None:
    header(7, "How fast can the cue learner learn? Data budget by arithmetic")
    places = [p for p in PLACE_SIGNIFICANCE]
    slots, arms = 3, 4
    cells = len(places) * slots * arms
    per_cell = DAILY_CUE_BUDGET / cells
    print(f"{len(places)} place types x {slots} time slots x {arms} cue types = {cells} cells")
    print(
        f"at the full budget of {DAILY_CUE_BUDGET} cues/day: "
        f"{per_cell:.3f} observations per cell per day"
    )
    print(
        f"10 observations per cell: 10 / {per_cell:.3f} = {10 / per_cell:.0f} days "
        "(upper bound on speed)"
    )
    print("\ncertifying the distress ceiling with zero events seen ('rule of three'):")
    n = 3 / MAX_DISTRESS_RATE
    print(
        f"  95% upper bound with 0 events in n cues ~ 3/n; "
        f"3/n <= {MAX_DISTRESS_RATE} -> n >= {n:.0f}"
    )
    print(
        f"  one person at the full budget: {n:.0f} / {DAILY_CUE_BUDGET} = "
        f"{n / DAILY_CUE_BUDGET:.1f} days"
    )
    exact = 1 - 0.05 ** (1 / n)
    print(f"  exact check: 1 - 0.05^(1/{n:.0f}) = {exact:.4f}")


# --------------------------------------------------------------------------- §8
def s8_fairness() -> None:
    header(8, "How many people a fairness check needs")
    p = 0.80
    print(f"subgroup accuracy {p:.0%}; normal-approximation 95% margin = 1.96 x sqrt(p(1-p)/n)")
    for n in (MIN_SUBGROUP_N, 100, 246):
        print(f"  n={n:<4}: +/-{1.96 * math.sqrt(p * (1 - p) / n):.1%}")
    need = (1.96**2) * p * (1 - p) / 0.05**2
    print(f"n for +/-5 points: 1.96^2 x {p} x {1 - p:.1f} / 0.05^2 = {need:.0f}")
    print("\nWilson interval (what the gate now uses):")
    for k, n in ((24, 30), (27, 30), (200, 250)):
        lo, hi = wilson_interval(k, n)
        print(f"  {k}/{n} = {k / n:.1%}: [{lo:.1%}, {hi:.1%}]")
    pop = 0.911
    lo, hi = wilson_interval(27, 30)
    upper = max(abs(lo - pop), abs(hi - pop))
    print(
        f"\nexample: population {pop:.1%}, subgroup 27/30 = 90.0%: point gap {abs(0.9 - pop):.1%}, "
        f"upper bound {upper:.1%} vs threshold {MAX_SUBGROUP_GAP:.0%} -> imprecise, blocks"
    )


# --------------------------------------------------------------------------- §9
def s9_trajectory() -> None:
    header(9, "Forecast intervals with three visits")
    for dof in (1, 4, 10, 28):
        print(f"  t(0.975, {dof:>2} dof) = {stats.t.ppf(0.975, dof):.2f}")
    print(
        f"three visits -> 1 dof: old value 2.78 vs correct {stats.t.ppf(0.975, 1):.2f}, "
        f"ratio {stats.t.ppf(0.975, 1) / 2.78:.1f}x"
    )
    f = forecast_trajectory([0.0, 6.0, 12.0], [26.0, 25.0, 23.5], horizon_months=12)
    print(
        f"MoCA 26, 25, 23.5 at months 0, 6, 12 -> 12-month interval "
        f"[{f.ci_lower[-1]:.1f}, {f.ci_upper[-1]:.1f}], "
        f"width {f.ci_upper[-1] - f.ci_lower[-1]:.1f}; "
        f"point estimate suppressed: {f.point_estimate_suppressed}"
    )


SECTIONS = {
    1: s1_rmssd,
    2: s2_robust_z,
    3: s3_agitation,
    4: s4_fusion,
    5: s5_false_alarms,
    6: s6_slow_decline,
    7: s7_bandit,
    8: s8_fairness,
    9: s9_trajectory,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--section", type=int, choices=sorted(SECTIONS))
    args = ap.parse_args()
    print("All figures below are 🟡 ILLUSTRATIVE (hand-sized or synthetic). Not clinical results.")
    print(f"EEG bands in use: {BANDS}")
    for n in [args.section] if args.section else sorted(SECTIONS):
        SECTIONS[n]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
