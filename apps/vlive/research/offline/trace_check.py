# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""E3. Offline causal audit of a proposed trace format; no actual OS events.
The trusted host supplies an ordered sequence of events it has witnessed. No
host/GPU timestamp subtraction is performed. This is not a production guard.
"""

import json
from pathlib import Path

DIR = Path(__file__).resolve().parent


class TraceViolationError(Exception):
    pass


def require(ok, msg):
    if not ok:
        raise TraceViolationError(msg)


def audit(events):
    captured = {}
    received = set()
    used = set()
    proposals = {}
    released = set()
    approvals = {}
    verified = {}
    rev, focus, allowed = 0, 0, True
    results = []
    clocks = {}
    sid = None
    for e in events:
        if sid is None:
            sid = e["sid"]
        require(sid == e["sid"], "session_changed")
        clock = e["clock"]
        require(e["t"] >= clocks.get(clock, -1), "clock_regressed")
        clocks[clock] = e["t"]
        op = e["op"]
        obs = e.get("obs")
        a = e.get("act")
        if op == "capture":
            require(obs and obs not in captured, "bad_capture")
            # Late delivery or computation cannot refresh an old observation.
            captured[obs] = (rev, focus)
            if a:
                require(a in released, "before_injection")
                require(e["clock"] == "host", "untrusted_capture")
                verified[a] = (obs, e.get("effect"))
        elif op == "received":
            require(obs in captured and obs not in received, "bad_receive")
            received.add(obs)
        elif op == "consumed":
            require(obs in received and obs not in used, "bad_consumption")
            used.add(obs)
        elif op == "proposed":
            require(obs in used and captured[obs] == (rev, focus), "missing_current_consumption")
            require(a and a not in proposals, "repeated_proposal")
            proposals[a] = (rev, focus, e["target"], e["payload"], e["effect"])
        elif op == "approved":
            require(a in proposals and a not in approvals, "bad_approval")
            approvals[a] = proposals[a]
        elif op == "revision":
            rev += 1
        elif op == "focus":
            focus += 1
        elif op == "stop":
            allowed = False
            rev += 1
        elif op == "resume":
            allowed = True
            rev += 1
        elif op == "inject":
            require(e["clock"] == "host", "not_local")
            require(allowed, "stopped")
            require(a not in released, "duplicate")
            require(
                a in approvals and approvals[a] == (rev, focus, e["target"], e["payload"], e["effect"]),
                "invalid_approval",
            )
            released.add(a)
        elif op == "done":
            require(a in released, "not_injected")
            require(e.get("status") in ("unknown", "observed", "rejected"), "invalid_status")
            if e["status"] == "observed":
                require(a in verified and verified[a] == (obs, proposals[a][-1]), "unverified_success")
            results.append([a, e["status"]])
        else:
            raise TraceViolationError("unexpected_event")
    require(bool(results), "missing_result")
    return results


def suite():
    specs = [
        ("host", "capture", dict(obs="f1")),
        ("server", "received", dict(obs="f1")),
        ("server", "consumed", dict(obs="f1")),
        ("server", "proposed", dict(obs="f1", act="a", target="chart", payload="bar", effect="chart_is_bar")),
        ("host", "approved", dict(act="a")),
        ("host", "inject", dict(act="a", target="chart", payload="bar", effect="chart_is_bar")),
        ("host", "capture", dict(obs="f2", act="a", effect="chart_is_bar")),
        ("host", "done", dict(obs="f2", act="a", status="observed")),
    ]
    good = [
        dict(sid="mock", clock=c, t=i * 10 + (1000 if c == "server" else 0), op=k, **args)
        for i, (c, k, args) in enumerate(specs)
    ]

    def mark(k):
        return dict(sid="mock", clock="host", t=45, op=k)

    yield "positive", good, None
    yield "unknown", good[:6] + [dict(good[7], status="unknown", obs=None)], None
    yield "already_in_flight", good[:6] + [dict(mark("stop"), t=55)] + good[6:], None
    # A late frame can be processed for history, but cannot justify new input.
    for change in ("focus", "revision"):
        event = dict(mark(change), t=5)
        yield f"{change}_before_delivery", good[:1] + [event] + good[1:], "missing_current_consumption"
        yield f"{change}_before_consumption", good[:2] + [event] + good[2:], "missing_current_consumption"
        yield f"{change}_recapture", [dict(good[0], obs="old"), event, dict(good[0], t=6)] + good[1:], None
    yield "arrival_only", good[:2] + good[3:], "missing_current_consumption"
    yield "stale", good[:5] + [mark("revision")] + good[5:], "invalid_approval"
    yield "takeover", good[:5] + [mark("stop")] + good[5:], "stopped"
    yield "resumed_stale", good[:5] + [mark("stop"), mark("resume")] + good[5:], "invalid_approval"
    yield "focus_changed", good[:5] + [mark("focus")] + good[5:], "invalid_approval"
    yield "repeat", good[:6] + good[5:], "duplicate"
    yield "payload_changed", good[:5] + [dict(good[5], payload="pie")] + good[6:], "invalid_approval"
    yield "other_session", good[:4] + [dict(good[4], sid="x")] + good[5:], "session_changed"
    yield "no_verification", good[:6] + good[7:], "unverified_success"
    yield "wrong_effect", good[:6] + [dict(good[6], effect="chart_is_pie")] + good[7:], "unverified_success"
    yield "time_skew", good[:4] + [dict(good[4], t=-1)] + good[5:], "clock_regressed"


def main():
    records = []
    for name, events, expected in suite():
        try:
            audit(events)
            reason = None
        except TraceViolationError as err:
            reason = str(err)
        assert reason == expected, (name, expected, reason)
        records.append(dict(name=name, expected=expected, reason=reason, events=events))
    rows = dict(checks=len(records), valid=sum(r["reason"] is None for r in records), cases=records)
    (DIR / "data").mkdir(exist_ok=True)
    (DIR / "data" / "trace_check.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(len(records), "scenarios checked, including", rows["valid"], "legal examples")


if __name__ == "__main__":
    main()
