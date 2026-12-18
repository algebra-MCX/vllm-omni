# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Synthetic paired-frame sensitivity sweep. No network or OS interaction."""

import io
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SIZE = (512, 320)
ROOT = Path(__file__).resolve().parent


def thumbnail(image):
    # Match the clip experiment's JPEG quality and upstream resize.
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=85)
    buf.seek(0)
    with Image.open(buf) as decoded:
        return np.asarray(decoded.resize((64, 64), Image.Resampling.BILINEAR).convert("RGB"), dtype=np.float32)


def decisions(first, second):
    squared = (first - second) ** 2
    similarity = 1.0 - float(squared.mean()) / 255.0**2
    tile = float(np.sqrt(squared.reshape(16, 4, 16, 4, 3).mean((1, 3, 4))).max())
    return {"global": similarity < 0.95, "tile": tile >= 35}


def frame(size, contrast, position, noise, phase, target):
    # Fixed desktop with a target rectangle and an optional independent nuisance.
    image = Image.new("RGB", SIZE, (100, 100, 100))
    draw = ImageDraw.Draw(image)
    x, y = position
    if target:
        c = 100 + contrast
        draw.rectangle((x, y, x + size - 1, y + size - 1), fill=(c, c, c))
    if noise == "cursor":
        cx, cy = (360, 220) if phase == 0 else (385, 235)
        draw.polygon([(cx, cy), (cx + 12, cy + 20), (cx + 2, cy + 15)], fill=(255, 255, 255))
    elif noise == "large_cursor":
        cx, cy = (280, 220) if phase == 0 else (330, 230)
        draw.polygon([(cx, cy), (cx + 36, cy + 60), (cx + 6, cy + 45)], fill=(255, 255, 255))
    elif noise == "animation":
        left = 340 if phase == 0 else 372
        draw.rectangle((left, 30, left + 23, 53), fill=(220, 220, 220))
    elif noise == "background" and phase:
        # Uniform brightness drift, including the target.
        a = np.asarray(image).astype(np.int16)
        image = Image.fromarray(np.clip(a + 65, 0, 255).astype(np.uint8))
    return image


def main():
    sizes = [2, 4, 8, 16, 32, 64, 128]
    contrasts = [10, 25, 50, 100, 150]
    positions = [(32, 32), (35, 35), (190, 100), (380, 185)]
    noises = ["none", "cursor", "large_cursor", "animation", "background"]
    rows = []
    for noise in noises:
        for size in sizes:
            for contrast in contrasts:
                for position in positions:
                    # Positive means target appears. Negative has no target in either
                    # frame; nuisance motion is identical in both members of the pair.
                    first = thumbnail(frame(size, contrast, position, noise, 0, False))
                    positive = thumbnail(frame(size, contrast, position, noise, 1, True))
                    negative = thumbnail(frame(size, contrast, position, noise, 1, False))
                    rows.append(
                        dict(
                            noise=noise,
                            size=size,
                            contrast=contrast,
                            position=position,
                            positive=decisions(first, positive),
                            negative=decisions(first, negative),
                        )
                    )

    def summarize(subset):
        result = {}
        for method in ("global", "tile"):
            tp = sum(r["positive"][method] for r in subset)
            fp = sum(r["negative"][method] for r in subset)
            switches = sum(r["positive"][method] and not r["negative"][method] for r in subset)
            reverse = sum(not r["positive"][method] and r["negative"][method] for r in subset)
            result[method] = dict(
                tp=tp,
                fn=len(subset) - tp,
                fp=fp,
                tn=len(subset) - fp,
                positive_only=switches,
                negative_only=reverse,
                both=tp - switches,
            )
        return result

    by_noise = {n: summarize([r for r in rows if r["noise"] == n]) for n in noises}
    by_size = {str(s): summarize([r for r in rows if r["size"] == s]) for s in sizes}
    by_contrast = {str(c): summarize([r for r in rows if r["contrast"] == c]) for c in contrasts}
    by_position = {str(p): summarize([r for r in rows if r["position"] == p]) for p in positions}
    examples = {}
    for label, predicate in [
        ("tile_miss_without_noise", lambda r: r["noise"] == "none" and not r["positive"]["tile"]),
        ("tile_false_positive_with_cursor", lambda r: r["noise"] == "large_cursor" and r["negative"]["tile"]),
        (
            "global_miss_tile_hit",
            lambda r: r["noise"] == "none" and not r["positive"]["global"] and r["positive"]["tile"],
        ),
        ("global_false_positive_background", lambda r: r["noise"] == "background" and r["negative"]["global"]),
    ]:
        examples[label] = next((r for r in rows if predicate(r)), None)
    out = dict(
        description="Synthetic independent two-frame tests; counts are not real desktop rates.",
        settings=dict(
            size=SIZE,
            jpeg_quality=85,
            thumbnail=64,
            global_threshold=0.95,
            tile_edge=4,
            tile_rmse_threshold=35,
            sizes=sizes,
            contrasts=contrasts,
            positions=positions,
            noises=noises,
        ),
        total=summarize(rows),
        by_noise=by_noise,
        by_size=by_size,
        by_contrast=by_contrast,
        by_position=by_position,
        examples=examples,
    )
    assert len(rows) == len(sizes) * len(contrasts) * len(positions) * len(noises)
    assert all(not r["negative"]["global"] and not r["negative"]["tile"] for r in rows if r["noise"] == "none")
    (ROOT / "data" / "change_sweep.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(out["total"], indent=2))


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "data").mkdir(exist_ok=True)
    main()
