# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""A1. Prepare paired synthetic inputs on CPU. Only the evaluator sees labels."""

import argparse
import io
import math
import wave
from itertools import product
from pathlib import Path

from PIL import Image, ImageDraw

RATE = 16000
COLORS = {"blue": (0, 80, 255), "orange": (255, 130, 0)}


def layout(blue_left: bool, index: int) -> bytes:
    image = Image.new("RGB", (448, 224), "white")
    draw = ImageDraw.Draw(image)
    for left, x in ((True, 112), (False, 336)):
        draw.rectangle((x - 75, 37, x + 75, 187), fill=COLORS["blue" if left == blue_left else "orange"])
    data = io.BytesIO()
    image.save(data, format="JPEG", quality=95, comment=f"frame-{index}".encode())
    return data.getvalue()


def side(frame: bytes, color: str) -> str:
    with Image.open(io.BytesIO(frame)) as image:
        points = [image.getpixel((x, 112)) for x in (112, 336)]
    matches = [math.dist(rgb, COLORS[color]) < 10 for rgb in points]
    if sum(matches) != 1:
        raise ValueError("ambiguous target in decoded image")
    return "LR"[matches.index(True)]


def cases(replay=False, continuous=False):
    for mode, color, initial, final in product(("separate", "joint"), COLORS, (False, True), (False, True)):
        if continuous and mode != "separate":
            continue
        if replay:
            # Fixed utterance and initial image from the observed stale-side answer.
            if color != "orange" or not initial:
                continue
        elif mode == "joint" and initial != final:
            continue
        frames = (layout(initial, 0), layout(final, 1))
        if continuous:
            # Preserve the exact first two JPEGs and continue the final layout at 1 Hz.
            frames += tuple(layout(final, index) for index in range(2, 6))
        yield mode, color, frames, side(frames[-1], color)


def read_audio(path: Path) -> bytes:
    with wave.open(str(path), "rb") as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (RATE, 1, 2):
            raise ValueError("expected 16 kHz mono PCM16")
        pcm = f.readframes(f.getnframes())
    if not any(pcm) or len(pcm) > 3 * RATE * 2:
        raise ValueError("expected non-silent speech of at most 3 seconds")
    return pcm


def prepare(model: Path, out: Path) -> None:
    import numpy as np
    import sherpa_onnx as so
    from scipy.signal import resample_poly

    voice = so.OfflineTtsVitsModelConfig(
        model=str(model / "model.onnx"),
        lexicon=str(model / "lexicon.txt"),
        tokens=str(model / "tokens.txt"),
        noise_scale=0.0,
        noise_scale_w=0.0,
    )
    tts = so.OfflineTts(so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(vits=voice, num_threads=2, provider="cpu")))
    out.mkdir(parents=True, exist_ok=True)
    for color, text in (("blue", "蓝色方块在哪边？"), ("orange", "橙色方块在哪边？")):
        sound = tts.generate(text, sid=0, speed=1.0)
        audio = resample_poly(sound.samples, RATE, sound.sample_rate)
        samples = np.round(audio * (27000 / np.max(np.abs(audio)))).astype("<i2")
        path = out / f"{color}.wav"
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, RATE, 0, "NONE", ""))
            f.writeframes(samples.tobytes())
        print(color, len(read_audio(path)) / (RATE * 2), "s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.voice, args.out)
