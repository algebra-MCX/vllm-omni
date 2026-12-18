# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""O2. Correlate single-host synthetic probes with an isolated eager worker."""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def inspect_frame(row, frame, events):
    # Repeated prefill, an aborted request or multiple slices need an explicit
    # replay ledger. Never select the latest match to paper over ambiguity.
    digest = frame["sha256"]
    found = [e for e in events if digest in e["frames"]]
    trace = dict(session=row["session"], event_id=frame["event_id"], ms=frame["ms"], state="unknown")
    if [e["op"] for e in found] != ["buffer_input", "prepared", "forward_returned"]:
        return trace
    received, prepared, forwarded = found
    if received["event_id"] != frame["event_id"] or prepared["seq"] is None:
        return trace
    if any(prepared[k] != forwarded[k] for k in ("request", "seq", "epoch", "offset", "rows", "length")):
        return trace
    if row.get("error") or forwarded["offset"] + forwarded["rows"] != forwarded["length"]:
        return trace
    times = [
        row["origin_ns"] + t * 1e6
        for t, e in row["events"]
        if e["type"] == "response.output_text.delta" and e["delta"].strip()
    ]
    if not times:
        state = "forward_without_answer"
    elif forwarded["t"] <= min(times):
        state = "forward_before_text_received"
    else:
        state = "text_received_before_forward_return"
    trace.update(state=state, seq=forwarded["seq"], epoch=forwarded["epoch"], request=forwarded["request"])
    return trace


def audit(folder):
    sessions = defaultdict(list)
    for path in folder.glob("worker-*.jsonl"):
        for line in path.read_text().splitlines():
            event = json.loads(line)
            sessions[event["sid"]].append(event)
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    traces = []
    audio = []
    for row in rows:
        events = sorted(sessions.get(row.get("session"), []), key=lambda e: e["t"])
        units = [e for e in events if e["op"] == "forward_returned" and e["audio_bytes"]]
        # Equal silent chunks alone never identify an utterance. Require the
        # whole ordered stream to match, including the non-silent units.
        exact = bool(row.get("units")) and [e["audio"] for e in units] == row.get("units")
        audio.append(dict(session=row.get("session"), exact=exact, seq=[e["seq"] for e in units]))
        for ms in range(0, 6000 if row.get("continuous") else 2000, 1000):
            candidates = [f for f in row["frames"] if f["ms"] == ms]
            if len(candidates) == 1 and row.get("session"):
                traces.append(inspect_frame(row, candidates[0], events))
            else:
                traces.append(dict(session=row.get("session"), ms=ms, state="unknown"))
    print(
        json.dumps(
            dict(trials=len(rows), audio=audio, counts=Counter(r["state"] for r in traces), frames=traces), indent=2
        )
    )
    replay = bool(rows) and all(row.get("replay") for row in rows)
    continuous = bool(rows) and all(row.get("continuous") for row in rows)
    if (
        len(rows) != (4 if replay else 8 if continuous else 12)
        or not all(a["exact"] for a in audio)
        or any(r["state"] == "unknown" for r in traces)
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
