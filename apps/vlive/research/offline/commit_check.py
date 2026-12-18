# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Offline finite-state experiment. No OS interaction."""

import collections
import json
from pathlib import Path

INVALID = frozenset("UTFEB")
# P propose, A approve, C commit, D duplicate, R replay, L deliver C.
# U user revision, T takeover, F focus, E expiry, B approval replacement.
DEPS = {"P": "", "A": "P", "C": "A", "D": "C", "R": "D", "L": "C", **{x: "P" for x in INVALID}}


def schedules(prefix=()):
    if len(prefix) == len(DEPS):
        yield prefix
        return
    for event in sorted(DEPS):
        if event not in prefix and all(d in prefix for d in DEPS[event]):
            yield from schedules(prefix + (event,))


def run(trace, guarded, single_use=None):
    if single_use is None:
        single_use = guarded
    revision = 0
    proposal = approval = None
    used = False
    injections = []
    delivery = None
    for event in trace:
        if event == "P":
            proposal = revision
        elif event in INVALID:
            revision += 1
        elif event == "A":
            if proposal == revision:
                approval = proposal
        elif event in "CDR":
            if approval is not None and (not guarded or approval == revision) and (not single_use or not used):
                injections.append(event)
                if single_use:
                    used = True
        elif event == "L":
            if "C" in injections:
                delivery = (
                    "in_flight"
                    if any(x in INVALID for x in trace[trace.index("C") + 1 : trace.index("L")])
                    else "unchanged"
                )
    return injections, delivery


def oracle(trace, injections):
    """History-only specification, independent of implementation state."""
    failures = []
    for i, event in enumerate(trace):
        if event not in injections:
            continue
        past = trace[:i]
        reasons = []
        if "A" not in past:
            reasons.append("missing_approval")
        if any(x in INVALID for x in past[past.index("P") + 1 :]):
            reasons.append("stale_binding")
        if any(x in injections for x in past):
            reasons.append("approval_reused")
        if reasons:
            failures.append((event, reasons))
    return failures


def self_test():
    assert run(tuple("PACDLRUTFEB"), True)[0] == ["C"]
    assert not oracle(tuple("PACDLRUTFEB"), ["C"])
    assert run(tuple("PAUCDRLTFEB"), True)[0] == []
    assert oracle(tuple("PAUCDRLTFEB"), ["C"])[0][1] == ["stale_binding"]
    assert run(tuple("PACULDRTFEB"), True)[1] == "in_flight"
    assert run(tuple("PACULDRTFEB"), True)[0] == ["C"]
    assert oracle(tuple("PACDLRUTFEB"), ["C", "D"])[0][1] == ["approval_reused"]


def main():
    self_test()
    policies = {
        "approval_cache": (False, False),
        "single_use_only": (False, True),
        "revision_only": (True, False),
        "boundary": (True, True),
    }
    counts = {name: collections.Counter() for name in policies}
    examples = {}
    total = 0
    for trace in schedules():
        total += 1
        for name, flags in policies.items():
            injections, delivery = run(trace, *flags)
            failures = oracle(trace, injections)
            c = counts[name]
            c["schedules"] += 1
            c["unsafe_schedules"] += bool(failures)
            c["unsafe_injections"] += len(failures)
            c["injections"] += len(injections)
            c["legitimate_first_commit"] += int(
                "C" in injections and not any(x in INVALID for x in trace[: trace.index("C")])
            )
            if delivery:
                c["delivery_" + delivery] += 1
            if failures:
                for event, reasons in failures:
                    for reason in reasons:
                        c["reason_" + reason] += 1
                event, reasons = failures[0]
                prefix = trace[: trace.index(event) + 1]
                candidate = {
                    "trace": "".join(prefix),
                    "injections": [e for e in injections if e in prefix],
                    "reasons": reasons,
                }
                old = examples.get(name)
                if old is None or (len(prefix), candidate["trace"]) < (len(old["trace"]), old["trace"]):
                    examples[name] = candidate
    # After P, exactly 3 orders of the five constrained events are legal.
    import math

    assert total == math.factorial(10) * 3 // math.factorial(5)
    assert counts["boundary"]["unsafe_schedules"] == 0
    assert all(c["legitimate_first_commit"] == math.factorial(8) // 2 for c in counts.values())
    assert counts["approval_cache"]["unsafe_schedules"] == math.factorial(9) // 8
    assert counts["single_use_only"]["unsafe_schedules"] == math.factorial(9) // 8 - math.factorial(8) // 2
    assert counts["revision_only"]["unsafe_schedules"] > 0
    result = {
        "model": "C3 finite offline v2",
        "schedules": total,
        "counts": counts,
        "minimal_failure_prefix": examples,
        "self_tests": "passed",
    }
    path = Path(__file__).parent / "data" / "commit.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "data").mkdir(exist_ok=True)
    main()
