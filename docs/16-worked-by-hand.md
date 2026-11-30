# 16 · The Digital Twin Engine, Worked by Hand

> 🟡 **Every number in this document is ILLUSTRATIVE.** Each comes from a hand-sized example or from
> this repository's synthetic data generator. No real patient contributed to any of it. Where a
> figure comes from someone else's published study it is marked 🔵 LITERATURE.
>
> Every number can be reproduced: `PYTHONPATH=src python scripts/worked_examples.py` (see
> [Reproduce](#reproduce)).

## Why this document exists

Architecture documents say what a system does. This one checks whether the numbers inside it hold
up. The method is borrowed from Dorien Herremans' *Signal Path* walkthrough of neural audio codecs:
a toy example small enough to do on paper, then the same calculation run through the real code,
then a measurement on (here, synthetic) data, then a link to the decision it affects.

Doing this found real problems. Three were fixed in the same change that added this document
([ADR-0014](adr/0014-frozen-anchor-for-drift-detection.md),
[ADR-0015](adr/0015-fairness-gate-requires-precision.md), and the forecast interval in §9). Two are
recorded as open questions (§4, §7). That is the point: a calculation that can only confirm the
design is decoration.

**The path through the engine:** a sensor reading becomes a feature (§1), the feature is compared
with the person's own normal (§2), physiology can veto a cue (§3), the cue decision is a weighted
score (§4), deviations become alerts (§5, §6), the cue learner needs data (§7), the fairness gate
needs people (§8), and forecasts need honest intervals (§9).

---

## 1. From heartbeats to a feature

**The idea.** A wristband records the time between heartbeats (R-R intervals). Heart-rate
variability summarises how much those gaps change from beat to beat. Lower variability is one sign
of stress. The engine uses RMSSD: the square root of the mean of the squared beat-to-beat
differences.

**By hand.** Five beats, gaps in milliseconds (🟡 ILLUSTRATIVE):

| | | | | | |
|---|---|---|---|---|---|
| R-R (ms) | 800 | 820 | 790 | 810 | 780 |
| difference | | +20 | −30 | +20 | −30 |
| squared | | 400 | 900 | 400 | 900 |

Mean of squares = (400 + 900 + 400 + 900) ÷ 4 = 650. RMSSD = √650 ≈ **25.5 ms**.
Heart rate = 60,000 ÷ mean gap (800 ms) = **75 bpm**.

**In the code.** [`signals/hrv.py`](../src/dte/signals/hrv.py) does exactly this, after removing
gaps outside 300–2,000 ms and refusing to compute anything from fewer than 10 beats or a beat
confidence under the 0.80 minimum. Refusing is the design: insufficient data stays insufficient.

---

## 2. Is today unusual for this person?

**The idea.** The twin compares a person with themselves, never with a population (principle P1).
It uses the median and the median absolute deviation (MAD) rather than the mean and standard
deviation, because one bad reading moves the mean a lot and the median hardly at all.

Think of the baseline as the person's own ruler. The robust z-score is how many "ruler units" today
is from their usual day:

    robust z = 0.6745 × (today − median) ÷ MAD

The 0.6745 makes the result line up with an ordinary z-score when the data are bell-shaped.

**By hand.** Seven days of walking speed in m/s (🟡 ILLUSTRATIVE): 1.02, 0.98, 1.00, 1.05, 0.97,
1.01, 0.99.

- Sorted: 0.97, 0.98, 0.99, **1.00**, 1.01, 1.02, 1.05, so the median is 1.00.
- Distances from the median, sorted: 0, 0.01, 0.01, **0.02**, 0.02, 0.03, 0.05, so the MAD is 0.02.
- Today, 0.94: robust z = 0.6745 × (−0.06) ÷ 0.02 = **−2.02**. That breaches the |z| ≥ 2 threshold.

**Why robust.** Add one wild reading, 1.40 (the phone rode in a car):

| | Ordinary (mean, sd) | Robust (median, MAD) |
|---|---|---|
| Before | mean 1.003, sd 0.027 → z(0.94) = −2.34 | median 1.000, MAD 0.020 → z = −2.02 |
| After one 1.40 | mean 1.0525, sd 0.143 → z(0.94) = **−0.79** | median 1.005, MAD 0.020 → z = **−2.19** |

🟡 ILLUSTRATIVE. One bad reading made the ordinary score hide a real slowdown. The robust score
barely moved.

---

## 3. The agitation veto

**The idea.** A memory cue delivered to an agitated person can make things worse. So agitation is
not one input among several: above 0.70 it blocks the cue outright ([§3.3](03-digital-twin-engine.md)).

The index combines up to three signals, each scaled to 0–1:

- RMSSD term: 1 − RMSSD ÷ 45 (45 ms or more counts as fully calm), weight 0.45
- LF/HF term: (LF/HF − 1) ÷ 3 (1 is neutral, 4 or more fully aroused), weight 0.35
- Movement irregularity, weight 0.20

If a signal is missing, the remaining weights are rescaled to add up to 1.

**By hand.** RMSSD 20 ms, LF/HF 2.5, no movement data (🟡 ILLUSTRATIVE):

- RMSSD term: 1 − 20/45 = 0.556, × 0.45 = 0.250
- LF/HF term: (2.5 − 1)/3 = 0.500, × 0.35 = 0.175
- Weights available: 0.45 + 0.35 = 0.80
- Index = (0.250 + 0.175) ÷ 0.80 = **0.531**, below the 0.70 veto threshold, so the cue is allowed.

**Why the rescaling matters.** Without it, missing movement and LF/HF data would cap the index at
0.45, below the veto threshold, and the safety control would be switched off by missing data. With
rescaling, RMSSD alone triggers the veto below 1 − 0.70 = 0.30 × 45 = **13.5 ms**. Check: RMSSD
13 ms gives 0.711.

**Caveat.** The 45 ms and LF/HF reference points are typical adult values, not this person's own.
The code says so; a real system would personalise them.

---

## 4. How much does the brain signal decide?

**The idea.** The Memory Anchoring Pipeline sends a cue when a weighted score passes a threshold of
0.62:

    score = 0.35 × context + 0.40 × neural + 0.25 × content

The neural channel has the largest weight. The design story ([§4](04-memory-anchoring-pipeline.md))
is that EEG tells the system when a person is receptive.

**By hand.** A meaningful place (context 0.90), two eligible photos (content 1.00), good signal
quality (🟡 ILLUSTRATIVE):

- Context + content = 0.35 × 0.90 + 0.25 × 1.00 = **0.565**
- Neural score needed: (0.62 − 0.565) ÷ 0.40 = 0.1375
- The neural score is theta z ÷ 3, so the theta z-score needed is **0.41**

**In the code.** Same inputs through `OpportunityDetector.decide`:

```text
theta z=0.0 : conf=0.56 -> SILENT
theta z=0.3 : conf=0.60 -> SILENT
theta z=0.42: conf=0.62 -> DELIVER
theta z=1.0 : conf=0.70 -> DELIVER
```

**What this means.** A z-score of 0.41 is ordinary noise. For a bell-shaped signal, about **34%**
of moments clear it by chance (🟡 ILLUSTRATIVE, normal approximation). In a good place with good
content, the cue decision is driven by place and content, and the EEG barely affects it. With no
EEG at all, the highest possible score is 0.35 + 0.25 = **0.60**, just 0.02 under the threshold.

This is not a safety failure: the tier gate ([ADR-0010](adr/0010-tiered-fidelity-ladder.md)) still
silences the pipeline without neural sensing, and the agitation veto still applies. But it weakens
the claim that brain state decides timing. **Open question, not fixed here:** either the neural
channel should be a minimum requirement (for example theta z ≥ 1 as a gate), or the weights should
be re-derived. Both are calibration decisions that need the neural-channel ablation in
[§7.6](07-validation-and-benchmarks.md).

---

## 5. How many false alerts?

**The idea.** An acute deviation alert fires when |robust z| ≥ 2 on three consecutive days.

**By hand, assuming independent days** (🟡 ILLUSTRATIVE):

- Chance of |z| ≥ 2 on one day: 0.0455
- Three days in a row: 0.0455³ ≈ 0.000094
- Per patient-year: 365 × 0.000094 ≈ **0.034** false alerts per feature

**But days are not independent.** A bad week is a run of bad days. Simulated with a known baseline
and lag-1 correlation between days (🟡 ILLUSTRATIVE, 2,000 synthetic patient-years each):

| Day-to-day correlation | False alerts per feature per patient-year |
|---|---|
| 0.0 | 0.034 |
| 0.5 | 0.47 |
| 0.8 | 1.76 |

At correlation 0.5, six monitored features and 100 patients: 0.47 × 6 × 100 ÷ 52 ≈ **5.4 false
alerts a week**, about half of the agreed weekly ceiling of 11 ([§3.7](03-digital-twin-engine.md))
before a single real alert (🟡 ILLUSTRATIVE). With the baseline estimated from 30 days instead of
known exactly, the simulated acute rate at correlation 0.5 is higher again, about 1.1 (§6).

**What to do with this.** The day-to-day correlation of real features is unknown. Measuring it is
cheap and should happen in the first weeks of any pilot, before the alert ceiling is agreed.

---

## 6. Slow decline and a baseline that moves

**The idea.** Until [ADR-0014](adr/0014-frozen-anchor-for-drift-detection.md), the baseline was
updated by every new reading, including the readings being tested. Picture measuring someone's
height with a ruler that shrinks at the same rate they do: the measurement never changes.

**The test.** Walking speed 1.00 m/s with daily noise of 0.05, steady until day 60. Then either a
sudden drop of 0.15, or a slow decline of 0.0015 m/s per day (about 0.045 m/s per month). 25
synthetic runs each (🟡 ILLUSTRATIVE).

| | Sudden drop | Slow decline |
|---|---|---|
| Previous behaviour | 22 of 25 detected, median 2 days | **11 of 25 detected, median 87 days** |
| New behaviour | 25 of 25, median 2 days | **25 of 25, median 41 days** |

🟡 ILLUSTRATIVE. Why the old version struggled: after 120 days of slow decline its baseline median
had slid from 1.00 to 0.946 and its spread had more than doubled (0.087 against about 0.040). The
decline had become "normal". The old baseline also held 180 values, not the documented 30 days,
because its limit was `window_days × 24`.

**The fix, in two parts.**

1. **A frozen anchor.** After 30 days, the median and spread are copied once and never updated
   automatically. A clinician can reset it (`Baseline.reanchor`) after accepting a new level.
2. **A drift check against the anchor.** A CUSUM adds up how far each day sits from the anchor,
   minus an allowance of 0.5 sigma, and alerts when the total passes 8 sigma. Each day's
   contribution is capped at 3 sigma so that one wild reading cannot cross the line alone.

By hand, ignoring noise, with the anchor at 1.00 and sigma 0.05: each day of decline moves the
speed 0.0015 ÷ 0.05 = 0.03 sigma further below the anchor. On day 90 it is 0.9 sigma below, so
that day adds 0.9 − 0.5 = 0.4 to the total. Days before about day 77 (where the decline reaches
0.5 sigma) add nothing. Adding up 0.03 × (day − 60) − 0.5 from day 77 onward, the total passes 8
on **day 100**, 40 days after onset, when the speed is 1.2 sigma below the anchor. The simulated
median, with noise and the widened spread described next, is 41 days (🟡 ILLUSTRATIVE).

**What it costs.** The anchor's spread is deliberately widened (see `freeze_anchor` in the code): the
larger of two spread estimates, then multiplied by √((1 + r) ÷ (1 − r)) for day-to-day
correlation r. That makes drift slower to detect but keeps false alerts down. Measured on stable
synthetic data, 40 patient-years each (🟡 ILLUSTRATIVE):

| Day-to-day correlation | Drift false alerts per feature-year | Slow decline detected |
|---|---|---|
| 0.0 | 0.20 | 25/25, median 41 days |
| 0.5 | 0.68 | 25/25, median 55 days |

How the settings were chosen: anchoring at 14 days instead of 30 made the anchor itself noisy, and
that noise, not the threshold, produced most false alerts. The threshold of 8 was then picked from
a sweep of 4, 5, 6 and 8. These are starting points, not tuned values.

---

## 7. How fast can the cue learner learn?

**The idea.** The cue learner ([ADR-0008](adr/0008-contextual-bandit-for-cue-selection.md)) keeps
a separate score for each combination of place type, time of day and cue type, and learns from the
caregiver's report of how each cue landed.

**By hand** (🟡 ILLUSTRATIVE):

- 5 place types × 3 time slots × 4 cue types = **60** combinations
- At most 8 cues a day: 8 ÷ 60 = 0.13 observations per combination per day
- To reach 10 observations in every combination: 10 ÷ 0.13 ≈ **75 days**

That is a best case. Most moments are blocked by the gates (§3, §4, quiet hours, refractory
period), and some caregiver reports never arrive.

**Certifying the distress ceiling.** The release target is a distress rate at or below 1%
([§7](07-validation-and-benchmarks.md)). With zero distress events observed in n cues, the 95%
upper bound is about 3 ÷ n (the "rule of three"). So 3 ÷ n ≤ 0.01 means n ≥ **300 cues**: 37.5 days
for one person at the full budget, with no distress at all (🟡 ILLUSTRATIVE). Exact check:
1 − 0.05^(1/300) = 0.0099.

**Open question, not fixed here.** At this rate the learner will spend most of its first months on
its starting values. Pooled starting values from other people (allowed by ADR-0008 as priors) and
coarser combinations may matter more than the learning rule itself.

---

## 8. How many people a fairness check needs

**The idea.** The fairness gate ([ADR-0007](adr/0007-subgroup-fairness-gate.md)) blocks a release
if any subgroup's performance is more than 10 points from the population's. It also blocks if a
subgroup has fewer than 30 people. The question is whether 30 people can show a gap is under 10.

**By hand.** At 80% accuracy, the 95% margin of error is 1.96 × √(p(1 − p) ÷ n) (🟡 ILLUSTRATIVE):

| Subgroup size | 95% margin of error |
|---|---|
| 30 (the old minimum) | ±14.3 points |
| 100 | ±7.8 points |
| 246 | ±5.0 points |

People needed for ±5 points: 1.96² × 0.8 × 0.2 ÷ 0.05² ≈ **246**.

So with 30 people the margin of error is wider than the gap being tested. A measured gap of 3 points
is consistent with a true gap of 17.

**The fix** ([ADR-0015](adr/0015-fairness-gate-requires-precision.md)). The gate now computes a 95%
Wilson interval for each subgroup and passes only if the **upper bound** of the gap is within 10
points, on accuracy, sensitivity and false-positive rate. Worked example (🟡 ILLUSTRATIVE): the
population is at 91.1%, a subgroup scores 27 of 30 = 90.0%. Point gap: 1.1 points, which the old gate
passed. Wilson interval: 74.4% to 96.5%. Upper bound of the gap: 91.1 − 74.4 = **16.7 points**,
so the new gate blocks it as "too imprecise to certify".

**Consequence.** Sensitivity is measured on true cases only, so certifying it needs roughly 250
*converters* per subgroup, not 250 people. For a single community site this is out of reach, which
strengthens the case for federated evaluation ([ADR-0003](adr/0003-federated-learning-over-central-pooling.md)).

---

## 9. Forecast intervals with three visits

**The idea.** The trajectory forecaster fits a straight line through cognitive scores and shows a
prediction interval. Its width depends on a value from the t-distribution that grows sharply as
data get thin.

**By hand.** With n visits there are n − 2 degrees of freedom:

| Visits | Degrees of freedom | 95% t value |
|---|---|---|
| 3 | 1 | 12.71 |
| 6 | 4 | 2.78 |
| 12 | 10 | 2.23 |
| 30 | 28 | 2.05 |

The old code used 2.78 for every case up to 30 visits. At three visits, the minimum the forecaster
accepts, the interval was 12.71 ÷ 2.78 ≈ **4.6 times too narrow**, exactly where the data are
thinnest (🟡 ILLUSTRATIVE arithmetic). The code comment said exact values would need scipy, which
the repository already depends on.

**After the fix.** MoCA scores of 26, 25 and 23.5 at months 0, 6 and 12 give a 12-month interval of
14.8 to 27.3 (🟡 ILLUSTRATIVE). That is wider than the usable limit of 8 points, so the point estimate is
suppressed and only the range is shown, which is the honest outcome with three visits.

---

## What to remember

- **Robust statistics earn their place:** one bad reading can hide a real slowdown from a mean
  and standard deviation, but not from a median and MAD (§2).
- **Missing data must not switch off a safety control:** rescaling the agitation weights keeps the
  veto reachable (§3).
- **The brain signal barely decides cue timing at current weights.** Open question (§4).
- **Correlated days multiply false alerts** by roughly 14 at correlation 0.5. Measure correlation
  before agreeing an alert ceiling (§5).
- **A baseline that learns from what it tests absorbs slow decline.** Fixed with a frozen anchor
  and a drift check (§6, ADR-0014).
- **The cue learner and the distress check need months of data per person** (§7).
- **30 people cannot certify a 10-point fairness gap.** Fixed by requiring the gap's upper bound to
  be within the threshold (§8, ADR-0015).
- **Thin data need wide intervals.** Fixed with exact t values (§9).

All of these are calculations on a design. None is evidence about real patients.

## Reproduce

```bash
make dev
PYTHONPATH=src python scripts/worked_examples.py             # all sections, about a minute
PYTHONPATH=src python scripts/worked_examples.py --section 6 # one section
PYTHONPATH=src pytest -q tests/test_models.py tests/test_twin.py tests/test_fairness.py
```

The script calls the repository's own functions wherever they exist (`RollingStat`,
`_agitation_index`, `OpportunityDetector`, `DeviationDetector`, `wilson_interval`,
`forecast_trajectory`), so this document cannot drift from the code without the numbers changing.
Section 6 reproduces the previous behaviour by configuration (a 720-value window and no drift check)
so the before-and-after comparison runs on today's code.

## References

- Herremans, D. (2026). *Neural Audio Codecs Up Close: Codebooks and Residual Vector Quantization,
  Worked by Hand.* Signal Path (Substack). The method this document borrows.
- Page, E. S. (1954). Continuous inspection schemes. *Biometrika*, 41(1/2), 100–115. The CUSUM.
- Wilson, E. B. (1927). Probable inference, the law of succession, and statistical inference.
  *Journal of the American Statistical Association*, 22(158), 209–212. The interval in §8.
- Hanley, J. A., & Lippman-Hand, A. (1983). If nothing goes wrong, is everything all right?
  *JAMA*, 249(13), 1743–1745. The rule of three in §7.
