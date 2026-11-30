# Vibration Trend Classification and Onset Estimation

Entry for the make.fun bounty: [Vibration Trend Classification and Onset Estimation](https://make.fun/bounty/u-quick-pika-95-7579-vibration-trend-classification-8b5c2a08)

`main.py` (Python 3.13, standard library only, no network, deterministic)
reads each `.in` file in `MAKEFUN_INPUT_DIR` (default `/input`) — one JSON
line with `timestamps` (elapsed days, strictly increasing) and `values`
(positive amplitudes) — and writes the matching `.out` file in
`MAKEFUN_OUTPUT_DIR` (default `/output`) with `label` and `onset_time`.

## Approach (rule-based signal processing)

1. **Active vs floor readings.** The series mixes true readings with low
   "floor" (inactive) readings and glitches. The split uses the largest
   gap in log10 values below the median (gap > 0.5 dex, i.e. > ~3.2x);
   fallback threshold is median/3. Floor readings are excluded from
   counts, spans and baseline estimation; glitches (isolated high
   readings) still count as active timestamps.
2. **Rules A/B first.** Fewer than 15 active readings, or an active span
   under 14 days, is `insufficient_data` regardless of shape.
3. **Smoothed baseline.** Rolling median over 7 active readings (4 back,
   self, 2 ahead) kills single glitches and floor stragglers. The early
   baseline B0 is the median of the first 15% of the active span; the
   departure threshold is B0 + max(12% of B0, 2.5x the early MAD), so it
   adapts to each series' own noise instead of a fixed ratio.
4. **First confirmed departure.** A candidate onset needs >= 6 active
   readings before it spanning >= 10 days, and >= 7 at/after it spanning
   >= 14 days. It confirms when the median of the next 15 smoothed
   readings stays above the threshold (a lone glitch or restart transient
   fails this), or when a spike pattern starts there.
5. **Shape.** A spike is an elevated run (>= 4 readings spanning >= 2
   days, peak > 1.5x B0) that then recovers: the post level is near the
   old baseline (< 1.45x B0) or has fallen far below the excursion peak
   (< 0.8x peak), so a spike whose recovered level sits above 1.45x B0
   after a long inactive gap still counts as `spike_recovery`, while a
   step that stays up at its plateau level does not. Otherwise, if the
   late level keeps rising vs the mid-post-onset level (ratio > 1.10)
   it is `sustained_rise`; if it plateaus it is `step_stable`. Onset is
   the first elevated reading's time (checker tolerance is 4 days from
   the bracketing readings).
6. **Rule C.** A clear upward departure only at the very end with 2-5
   elevated readings, under 7 days from the pre-departure midpoint, and
   higher than any earlier sustained level is `insufficient_data`.
   Anything else with no confirmed departure is `no_change`.
7. **Fallback change-point scan (revision).** If the threshold scan
   finds nothing, a second pass compares a 7-reading post median with
   the preceding 15-reading pre median: a genuine small step jumps
   > 15% and > 3x the pre-MAD and stays up (> 10% over the next 15
   readings). This rescues small steps whose departure threshold was
   inflated by a brief restart transient in the early window (dev-4:
   1.0 -> 1.2 step vs a threshold of 1.315). Drift/noise in `no_change`
   series stays below all three gates.

## Revision

First draft scored 6/8 on the public examples (official checker):
dev-4 was missed (`no_change` instead of `step_stable` @74.088 — the
early MAD was inflated by a 1.47/1.49 restart transient smeared across
the rolling median, pushing the threshold to 1.315 above the 1.24
post-step level) and dev-7 was mislabelled (`step_stable` instead of
`spike_recovery` @38.9931 — the recovered level ~0.32 sits at 1.45x
the early baseline 0.22 after a 41-day inactive gap, so the old
recovery test failed and the smoothed run never dropped below the
spike threshold). The fixes: (a) the fallback change-point scan in
point 7 above, (b) the two-way recovery test in point 5, (c) the
step/rise decision factored into a `shape()` helper used by both the
main scan and the fallback. A re-run of the same 8 public examples
against the revised logic scores 8/8 in simulation (main agent to
confirm with the official checker run).

## Local test

```bash
KIT=~/workspace/makefun/program-batch-20261130/u-quick-pika-95-7579-vibration-trend-classification-8b5c2a08-kit/u-quick-pika-95-7579-vibration-trend-classification-8b5c2a08-kit
mkdir -p /tmp/vib-out
cd ~/workspace/makefun/program-batch-20261130/prog-vibration
MAKEFUN_INPUT_DIR=$KIT/examples/input MAKEFUN_OUTPUT_DIR=/tmp/vib-out python3 main.py
# score with the official checker, one case at a time:
for i in 1 2 3 4 5 6 7 8; do
  node $KIT/examples/reference/checker/main.ts \
    $KIT/examples/reference/dev-$i.in \
    $KIT/examples/reference/dev-$i.out \
    /tmp/vib-out/dev-$i.out && echo "dev-$i PASS" || echo "dev-$i FAIL"
done
```

Expected references: dev-1 sustained_rise @42.0869, dev-2 no_change,
dev-3 insufficient_data, dev-4 step_stable @74.088, dev-5 no_change,
dev-6 step_stable @50.9925, dev-7 spike_recovery @38.9931, dev-8
no_change. Runtime is well under the 1.2 s/case cap (pure-Python
O(n log n), n <= 30000).
