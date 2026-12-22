# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
"""Native Duplex tool vocabulary and the optional visual planner's extra actions."""

import json
import math

from apps.vlive.core.actions import Action, function, require, string
from apps.vlive.core.tool_protocol import parse_object

POINTER = {
    "mouse_move": "move",
    "left_click": "click",
    "left_click_drag": "drag_to",
    **{k: k for k in ("double_click", "right_click", "middle_click", "triple_click")},
}


def computer_use(planning=False):
    names = [*POINTER, "key", "type", "scroll", "hscroll"]
    props = dict(
        action=dict(type="string", enum=names),
        coordinate=dict(type="array", items=dict(type="integer", minimum=0, maximum=1000), minItems=2, maxItems=2),
        keys=dict(type="array", items=dict(type="string")),
        text=dict(type="string"),
        pixels=dict(type="integer", description="Positive up, negative down"),
    )
    if planning:
        names.extend(["answer", "terminate", "wait"])
        props.update(time=dict(type="number"), status=dict(type="string", enum=["success", "failure"]))
    return function(
        "computer_use",
        "Mouse and keyboard on a normalized 1000x1000 desktop. Check subsequent images.",
        props,
        ["action"],
    )


def declarations():
    return [
        computer_use(),
        function("delegate", "Delegate a task to the visual planner", {"query": {"type": "string"}}),
    ]


def decode(name, raw, *, planning=False):
    obj = parse_object(raw)
    if name == "delegate":
        require(not planning and set(obj) == {"query"})
        q = obj["query"]
        require(isinstance(q, str) and q.strip() and len(q) <= 6000)
        return Action(name, q)
    require(name == "computer_use" and len(obj) == 2 and "action" in obj)
    kind = obj.pop("action")
    require(isinstance(kind, str))
    if kind in POINTER:
        name = POINTER[kind]
        xy = obj["coordinate"]
        require(isinstance(xy, list) and len(xy) == 2 and all(type(i) is int and 0 <= i <= 1000 for i in xy))
        return Action(name, tuple(xy))
    if kind == "key":
        keys = obj["keys"]
        require(isinstance(keys, list) and keys)
        return Action("key", "+".join(map(string, keys)))
    if kind in ("scroll", "hscroll"):
        n = obj["pixels"]
        require(type(n) is int and n and -(2**31) <= n < 2**31)
        return Action(kind + "_pixels", n)
    if kind == "type":
        return Action("type_text", string(obj["text"]))
    require(planning)
    if kind == "wait":
        n = obj["time"]
        require(type(n) in (int, float) and 0 < n <= 60 and math.isfinite(n))
        return Action("wait", n)
    if kind == "terminate":
        require(obj["status"] in ("success", "failure"))
        return Action("finish", obj["status"])
    require(kind == "answer")
    return Action("finish", string(obj["text"]))


def planner_report(text):
    return json.dumps(
        dict(type="tool_result", status="ok", evidence="planner_report", content=text), ensure_ascii=False
    )
