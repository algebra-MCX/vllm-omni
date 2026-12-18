# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Single-host A3 diagnostic. Only load in an isolated eager engine on synthetic inputs."""

import hashlib
import json
import os
import time
from pathlib import Path

import pybase64 as base64


def media(payload):
    frames = [hashlib.sha256(base64.b64decode(f)).hexdigest() for f in payload.get("video_frames") or ()]
    audio = base64.b64decode(payload.get("audio") or "")
    return dict(
        frames=frames,
        audio_bytes=len(audio),
        audio=hashlib.sha256(audio).hexdigest() if audio else None,
    )


def record(op, **fields):
    path = Path(os.environ["VLIVE_TRACE"]) / f"worker-{os.getpid()}.jsonl"
    with path.open("a") as stream:
        print(json.dumps(dict(t=time.monotonic_ns(), op=op, **fields)), file=stream)
