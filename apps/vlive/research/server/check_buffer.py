# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Exercise native input grouping and a rollback on CPU, without a model."""

import sys
from pathlib import Path

import numpy as np
import pybase64 as base64
from av_cases import RATE, cases, read_audio
from av_probe import packets


def encode(pcm):
    return (np.frombuffer(pcm, dtype="<i2").astype("<f4") / 32768).tobytes()


def check(folder):
    from vllm_omni.model_executor.models.minicpmo_4_5.duplex.input import MiniCPMO45PcmAppendBuffer

    for mode, color, frames, _ in cases():
        audio = read_audio(folder / f"{color}.wav")
        buffer = MiniCPMO45PcmAppendBuffer()
        seen, sound = [], bytearray()
        retried = False
        for i, (_, pcm, frame) in enumerate(packets(mode, frames, audio)):
            payload = dict(format="pcm_f32le", sample_rate_hz=RATE, audio=base64.b64encode(encode(pcm)).decode())
            if frame:
                payload["video_frames"] = [base64.b64encode(frame).decode()]
            reservation = buffer.prepare_append(payload, operation_id=str(i), chunk_period_ms=1000)
            if reservation is None:
                continue
            if not retried and reservation.payload.get("video_frames"):
                reservation.rollback()
                retried = True
                reservation = buffer.prepare_backlog(operation_id="retry", chunk_period_ms=1000)
                assert reservation is not None
            seen.extend(base64.b64decode(v) for v in reservation.payload.get("video_frames", []))
            sound.extend(base64.b64decode(reservation.payload.get("audio", "")))
            reservation.commit()
        assert retried and not buffer.has_pending() and not buffer.has_reserved()
        assert tuple(seen) == frames
        assert sound == encode(b"".join(pcm for _, pcm, _ in packets(mode, frames, audio)))
    print("12 schedules retained exact PCM and frame order after rollback. No GPU or model execution.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
