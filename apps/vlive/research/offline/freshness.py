# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Reproducible synthetic V3 study. All times are milliseconds."""

import json
import math
import random
from pathlib import Path

H = 60_000
TICK = 20
SEEDS = range(12)
POLICIES = ("fifo", "latest", "detected_latest", "latched")


def scenario(seed, hz, mean, cv, burst):
    frames = [i * 1000 / hz for i in range(math.ceil(H * hz / 1000))]
    # Clustered event onsets; duration is short relative to overload.
    er = random.Random(seed + 100000)
    events = []
    t = er.expovariate(1 / burst)
    while t < H:
        for k in range(er.randint(1, 3)):
            start = t + k * er.uniform(12, 35)
            end = min(H, start + er.uniform(35, 110))
            if start < end:
                events.append((start, end, min(H, end + 150)))
        t += er.expovariate(1 / burst)
    events.sort()
    # Shared per-frame service variates across policies.
    sr = random.Random(seed + 200000)
    sigma = math.sqrt(math.log1p(cv * cv))
    costs = [mean * math.exp(sr.gauss(-sigma * sigma / 2, sigma)) for _ in frames]
    visible = [[] for _ in frames]
    for e, (start, end, deadline) in enumerate(events):
        lo = max(0, math.ceil(start * hz / 1000))
        for i in range(lo, min(len(frames), math.ceil(end * hz / 1000))):
            if start <= frames[i] < end:
                visible[i].append(e)
    return frames, events, costs, visible


def simulate(data, policy, detector=3.0, event_cost=12.0):
    frames, events, costs, visible = data
    # Matched pair with and without event retention.
    with_detector = policy in ("latched", "detected_latest")
    arrival = []
    detector_end = 0.0
    for t in frames:
        if with_detector:
            detector_end = max(t, detector_end) + detector
            arrival.append(detector_end)
        else:
            arrival.append(t)
    queue = []
    pending = set()
    done_events = set()
    completed = []
    busy = False
    i = 0
    finish = math.inf
    job = None
    charged_events = set()
    while True:
        a = arrival[i] if i < len(arrival) else math.inf
        now = min(a, finish)
        if now > H or not math.isfinite(now):
            break
        if a <= finish:
            if with_detector:
                if policy == "detected_latest":
                    pending.clear()
                pending.update(e for e in visible[i] if e not in charged_events)
            if policy == "fifo":
                queue.append(i)
            else:
                queue[:] = [i]
            i += 1
        else:
            idx, es = job
            completed.append((now, frames[idx]))
            done_events.update(e for e in es if now <= events[e][2])
            busy = False
            finish = math.inf
        if not busy and queue:
            idx = queue.pop(0)
            if with_detector:
                es = {e for e in pending if now < events[e][2]}
                pending.clear()
                charged_events.update(es)
            else:
                es = set(visible[idx])
            finish = now + costs[idx] + (event_cost * len(es) if with_detector else 0)
            job = idx, es
            busy = True
    # Time-sampled age of information, including time before the first result.
    ages = []
    j = 0
    freshest = None
    for t in range(TICK, H + 1, TICK):
        while j < len(completed) and completed[j][0] <= t:
            freshest = completed[j][1] if freshest is None else max(freshest, completed[j][1])
            j += 1
        ages.append(math.inf if freshest is None else t - freshest)
    return dict(
        completed=len(completed),
        inputs=len(frames),
        events=len(events),
        reacted=len(done_events),
        ages=ages,
        detected=len(set(e for v in visible for e in v)),
        detector_ms=(len(frames) * detector if with_detector else 0),
    )


def quantile(values, q):
    return sorted(values)[max(0, math.ceil(q * len(values)) - 1)]


def aggregate(rows):
    ages = [a for r in rows for a in r["ages"]]

    def total(key):
        return sum(r[key] for r in rows)

    p95 = quantile(ages, 0.95)
    return dict(
        runs=len(rows),
        inputs=total("inputs"),
        completed=total("completed"),
        completed_per_s=total("completed") / (len(rows) * H / 1000),
        completion_fraction=total("completed") / total("inputs"),
        age_p95_ms=None if math.isinf(p95) else round(p95, 2),
        no_result_fraction=sum(math.isinf(a) for a in ages) / len(ages),
        events=total("events"),
        sampled_events=total("detected"),
        reacted=total("reacted"),
        reaction_fraction=total("reacted") / total("events"),
        detector_work_ms=total("detector_ms"),
        by_seed_reacted=[r["reacted"] for r in rows],
    )


def selftest():
    global H, TICK
    old_h, old_tick = H, TICK
    try:
        H, TICK = 100, 10
        data = ([0, 10, 20], [(10, 19, 19)], [25, 25, 25], [[], [0], []])
        f = simulate(data, "fifo")
        latest = simulate(data, "latest")
        s = simulate(data, "latched", detector=0, event_cost=0)
        assert f["completed"] == 3 and latest["completed"] == 2
        assert f["reacted"] == latest["reacted"] == s["reacted"] == 0
        data = ([0, 10, 20], [(10, 60, 60)], [25, 25, 25], [[], [0], [0]])
        assert simulate(data, "latest")["reacted"] == 1
        assert simulate(data, "latched", detector=0, event_cost=0)["reacted"] == 1
        assert simulate(data, "latched", detector=0, event_cost=100)["reacted"] == 0
        assert simulate(data, "detected_latest", detector=0, event_cost=100)["reacted"] == 0
        data = ([0, 10, 20], [(10, 19, 60)], [25, 25, 25], [[], [0], []])
        assert simulate(data, "detected_latest", detector=0, event_cost=0)["reacted"] == 0
        assert simulate(data, "latched", detector=0, event_cost=0)["reacted"] == 1
        assert math.isinf(f["ages"][0])
    finally:
        H, TICK = old_h, old_tick


def main():
    selftest()
    results = []
    from itertools import product

    for hz, mean, cv, burst, event_cost, grace in product(
        (5, 15, 30), (30, 80, 160), (0, 0.6), (1500, 5000), (1, 12, 30), (0, 150)
    ):
        rows = {p: [] for p in POLICIES}
        for seed in SEEDS:
            frames, events, costs, visible = scenario(seed, hz, mean, cv, burst)
            data = frames, [(a, b, min(H, b + grace)) for a, b, _ in events], costs, visible
            for p in POLICIES:
                rows[p].append(simulate(data, p, event_cost=event_cost))
        results.append(
            dict(
                hz=hz,
                mean_ms=mean,
                cv=cv,
                burst_mean_ms=burst,
                event_cost_ms=event_cost,
                grace_ms=grace,
                policies={p: aggregate(rows[p]) for p in POLICIES},
            )
        )
    out = dict(horizon_ms=H, age_sample_ms=TICK, seeds=list(SEEDS), detector_ms_per_frame=3, scenarios=results)
    path = Path(__file__).parent / "data" / "freshness.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    print("Self-tests passed; wrote", path)


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "data").mkdir(exist_ok=True)
    main()
