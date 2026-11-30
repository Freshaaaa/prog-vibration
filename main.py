"""Vibration trend classification and onset estimation (stdlib only).

Rule-based signal processing, no dependencies, deterministic:
- split active vs floor (inactive) readings by the largest gap in log10
  values below the median (fallback: median/3);
- insufficient-data rules A/B on the active set (count < 15, or active
  span < 14 days) take precedence regardless of shape;
- robust smoothed baseline (rolling median over 7 active readings),
  early baseline B0 and a departure threshold from the early MAD;
- scan for the first confirmed departure (sustained post-onset
  elevation, or a spike pattern with recovery);
- spike_recovery vs step_stable vs sustained_rise by the late vs
  mid-post-onset level; rule C for a tail-only departure; else no_change.
- fallback change-point scan (dev-4 fix): if the threshold scan finds
  nothing, compare a 7-reading post median against the preceding
  15-reading pre median; a genuine small step jumps >15% and >3*pre-MAD
  and stays up, while drift/noise in no_change series does not.
- spike recovery (dev-7 fix): the post level counts as recovered when it
  is near the old baseline OR has fallen far below the excursion peak,
  so a spike whose recovered level sits above 1.45x the early baseline
  (after a long inactive gap) is still recognised as a spike, while a
  step that stays up at its plateau level is not.
"""
import json
import math
import os
import statistics


def med(xs):
    return statistics.median(xs)


def classify(ts, vs):
    # ---- active vs floor (inactive) readings ----
    logs = sorted(math.log10(v) for v in vs)
    mlog = math.log10(med(vs))
    n = len(logs)
    best_gap, best_thr = 0.0, None
    for i in range(n - 1):
        if i + 1 >= n / 2 or logs[i + 1] > mlog:
            break
        g = logs[i + 1] - logs[i]
        if g > best_gap:
            best_gap, best_thr = g, (logs[i] + logs[i + 1]) / 2
    thr = 10 ** best_thr if best_gap > 0.5 else med(vs) / 3.0
    ta = [t for t, v in zip(ts, vs) if v > thr]
    va = [v for v in vs if v > thr]
    na = len(ta)
    # ---- rules A / B ----
    if na < 15 or ta[-1] - ta[0] < 14.0:
        return "insufficient_data", None
    # ---- smoothed baseline: rolling median, 4 back + self + 2 ahead ----
    s = [med(va[max(0, i - 4):i + 3]) for i in range(na)]
    span = ta[-1] - ta[0]
    early = [s[i] for i in range(na) if ta[i] - ta[0] <= 0.15 * span]
    if len(early) < 6:
        early = s[:6]
    b0 = med(early)
    mad = med([abs(x - b0) for x in early]) or b0 * 0.05
    dep = b0 + max(0.12 * b0, 2.5 * mad)

    def spike_from(i):
        """Elevated run starting near i, then recovery. Onset or None."""
        j = i
        while j < na and s[j] <= b0 * 1.3:
            j += 1
        if j >= na or j - i > 5:
            return None
        k, peak = j, s[j]
        while k < na and s[k] > b0 * 1.3:
            peak = max(peak, s[k])
            k += 1
        if k - j < 4 or ta[k - 1] - ta[j] < 2.0 or peak <= b0 * 1.5:
            return None
        # Recovered if the post level is near the old baseline, or if it
        # has fallen far below the excursion peak: a step stays up at its
        # plateau level, a spike drops back (its recovered level may still
        # sit above 1.45x the early baseline after a long inactive gap).
        after = s[k:]
        rec = med(after) if len(after) >= 3 else med(s[-6:])
        if rec < b0 * 1.45 or rec < peak * 0.8:
            return ta[j]
        return None

    def shape(i):
        """step_stable vs sustained_rise for a confirmed departure at i."""
        mid = s[i + (na - i) // 3: i + 2 * (na - i) // 3] or s[i:]
        late = [s[k] for k in range(na)
                if ta[k] >= ta[-1] - 0.15 * span] or s[-6:]
        if med(late) > med(mid) * 1.10:
            return "sustained_rise", round(ta[i], 4)
        return "step_stable", round(ta[i], 4)

    # ---- scan for the first confirmed departure ----
    for i in range(na):
        if s[i] <= dep:
            continue
        if i < 6 or ta[i - 1] - ta[0] < 10.0:
            continue
        if na - i < 7 or ta[-1] - ta[i] < 14.0:
            break
        onset = spike_from(i)
        if onset is not None:
            return "spike_recovery", round(onset, 4)
        if med(s[i:i + 15]) > dep:
            return shape(i)
    # ---- rule C: clear upward departure only at the very end ----
    tail = na - 1
    while tail >= 0 and s[tail] > dep:
        tail -= 1
    tail_n = na - 1 - tail
    if 2 <= tail_n <= 5 and tail >= 0:
        if ta[-1] - (ta[tail] + ta[tail + 1]) / 2 < 7.0:
            pre = sorted(s[:tail + 1])
            earlier_hi = pre[min(len(pre) - 1, int(0.9 * len(pre)))]
            if med(s[tail + 1:]) > 1.2 * earlier_hi:
                return "insufficient_data", None
    # ---- fallback: change-point scan for small steps the threshold
    # scan missed (a step just under dep: the early MAD was inflated by
    # a brief restart transient). Compares a 7-reading post median with
    # the preceding 15-reading pre median; a genuine step jumps >15% and
    # >3*pre-MAD and stays up, while drift/noise in no_change series
    # does not. Same pre/post confirmation gates as the main scan.
    for m in range(na):
        if m < 6 or ta[m - 1] - ta[0] < 10.0:
            continue
        if na - m < 7 or ta[-1] - ta[m] < 14.0:
            break
        pre = s[max(0, m - 15):m]
        pre_med = med(pre)
        mad_pre = med([abs(x - pre_med) for x in pre]) or pre_med * 0.05
        if med(s[m:m + 7]) > pre_med * 1.15 \
                and med(s[m:m + 7]) > pre_med + 3 * mad_pre \
                and med(s[m:m + 15]) > pre_med * 1.10:
            return shape(m)
    return "no_change", None


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    for name in sorted(os.listdir(in_dir)):
        if not name.endswith(".in"):
            continue
        with open(os.path.join(in_dir, name), encoding="utf-8") as f:
            d = json.load(f)
        label, onset = classify(d["timestamps"], d["values"])
        stem = name[:-3]
        with open(os.path.join(out_dir, stem + ".out"), "w",
                  encoding="utf-8") as f:
            f.write(json.dumps({"label": label, "onset_time": onset}) + "\n")


if __name__ == "__main__":
    main()
