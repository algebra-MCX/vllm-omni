# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""A2. Finite verification of safe early actions for indistinguishable prefixes.
No model, audio, clock or real desktop. The possible futures are supplied, not inferred.
"""

import itertools
import json
from pathlib import Path


def main():
    labels = ["point", "select", "draft", "set_left", "set_right"]
    effects = range(len(labels))
    policies = [frozenset(i for i in effects if mask & (1 << i)) for mask in range(1, 1 << len(labels))]
    # An ON-time action must be admissible under both futures.
    counts = dict(pairs=0, nonempty=0, forced_wait=0, safe_intersection_errors=0, naive_errors=0, naive_cases=0)
    for a, b in itertools.product(policies, repeat=2):
        counts["pairs"] += 1
        safe = a & b
        # Independent definition. Enumerate all choices allowed by both continuations.
        ref = [i for i in effects if all(i in possible for possible in (a, b))]
        assert safe == set(ref)
        counts["nonempty" if ref else "forced_wait"] += 1
        if safe:
            x = min(safe)
            counts["safe_intersection_errors"] += int(x not in a or x not in b)
        # Control: act according to the first interpretation, then check both worlds.
        for world in (a, b):
            counts["naive_cases"] += 1
            counts["naive_errors"] += int(min(a) not in world)
    # There are 3 choices per effect for disjoint sets. Exclude either set empty.
    n = len(labels)
    assert counts["pairs"] == (2**n - 1) ** 2
    assert counts["forced_wait"] == 3**n - 2 * 2**n + 1
    assert counts["safe_intersection_errors"] == 0
    assert counts["naive_errors"] == (2**n - 1) * (2 ** (n - 1) - 1)
    # Real task examples; no claim that these sets are learned.
    examples = [
        dict(
            prefix="帮我把这张图变成柱状图，图例放到…",
            branches=[["select", "make_bar", "set_left"], ["select", "make_bar", "set_right"]],
        ),
        dict(prefix="我只想知道图例选项在…", branches=[["point"], ["point", "explain"]]),
        dict(prefix="我念标题，大家先听我讲…", branches=[["type"], ["observe_only"]]),
        dict(prefix="现在可以…", branches=[["send"], ["cancel"]]),
    ]
    for e in examples:
        e["shared"] = sorted(set.intersection(*(set(c) for c in e["branches"])))
        if not e["shared"]:
            e["choice"] = "wait"
    result = dict(
        scope="A2 finite support only. Counts are not frequencies of real utterances.",
        actions=labels,
        counts=counts,
        examples=examples,
    )
    (Path(__file__).parent / "data" / "prefix.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(counts))


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "data").mkdir(exist_ok=True)
    main()
