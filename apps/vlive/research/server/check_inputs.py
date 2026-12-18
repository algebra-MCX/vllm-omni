# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Check the A1 wire schedule, sample pairing and scoring before reserving a GPU."""

import sys
from collections import Counter
from pathlib import Path

from av_cases import COLORS, cases, read_audio, side
from av_probe import SECOND, classify, packets, summarize


def check(folder):
    audio = {color: read_audio(folder / f"{color}.wav") for color in COLORS}
    assert audio["blue"] != audio["orange"]
    full = list(cases(continuous=True))
    assert len(full) == 8
    for (mode, color, frames, expected), (_, _, reference, answer) in zip(full, cases()):
        assert frames[:2] == reference and expected == answer
        stream = list(packets(mode, frames, audio[color]))
        assert len(stream) == 306 and len(set(frames)) == 6
        assert [ms for ms, _, frame in stream if frame] == list(range(0, 6000, 1000))
        assert all(side(frame, color) == expected for frame in frames[1:])
    rows = []
    for mode, color, frames, expected in cases():
        assert frames[0] != frames[1], "need distinct frame identifiers even for static pixels"
        stream = list(packets(mode, frames, audio[color]))
        video = [(t, image, bool(chunk)) for t, chunk, image in stream if image]
        assert video == [(0, frames[0], mode == "joint"), (1000, frames[1], mode == "joint")]
        assert [t for t, chunk, _ in stream if chunk] == list(range(0, 6000, 20))
        pcm = b"".join(chunk for _, chunk, _ in stream)
        assert pcm == (bytes(SECOND // 2) + audio[color]).ljust(6 * SECOND, b"\0")
        assert len(stream) == (302 if mode == "separate" else 300)
        initial, final = (side(frame, "blue") for frame in frames)
        assert (expected == final) == (color == "blue")
        rows.append(dict(mode=mode, color=color, initial=initial, final=final, expected=expected, status="correct"))
    assert Counter(r["mode"] for r in rows) == {"separate": 8, "joint": 4}
    for mode, n in (("separate", 4), ("joint", 2)):
        report = summarize(rows)[mode]
        assert all(pair == {"passed": n, "total": n} for pair in report["pairs"].values())
    for answer, early, status in [
        ("", False, "no_answer"),
        ("R", True, "early"),
        ("R", False, "wrong"),
        ("LR", False, "invalid"),
    ]:
        assert classify(dict(answer=answer, early=early, expected="L")) == status
    rows[0]["status"] = "no_answer"
    assert all(pair == {"passed": 3, "total": 4} for pair in summarize(rows)["separate"]["pairs"].values())
    print("12 A1 and 8 continuous schedules OK. Scoring rejects partial pairs. Model calls: 0")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
