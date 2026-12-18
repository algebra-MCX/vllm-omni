# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

"""Exercise real Chromium tab capture with prerecorded speech on the GPU server."""

import os
import sys
import tempfile
import wave
from pathlib import Path

import regex as re
from playwright.sync_api import sync_playwright

url = re.search(r"http://127.0.0.1:18910/\S+/", Path(sys.argv[1]).read_text())[0]
modes = sys.argv[2:] or ["swap", "fixed", "stop"]
with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
    options = []
    if modes[0] in ("blue", "orange"):
        assert len(modes) == 1, "run the file-backed microphone check separately"
        mic = Path(tmp) / "input.wav"
        voice = Path(os.environ["INPUTS"]) / f"{modes[0]}.wav"
        with wave.open(str(voice)) as src, wave.open(str(mic), "wb") as dst:
            dst.setparams(src.getparams())
            dst.writeframes(
                bytes(32 * int(os.environ.get("PREROLL_MS", "500")))
                + src.readframes(src.getnframes())
                + bytes(32000 * 8)
            )
        options = [
            "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-audio-capture={mic}%noloop",
        ]

    browser = p.chromium.launch(
        channel="chromium",
        args=[
            *options,
            "--enable-usermedia-screen-capturing",
            "--auto-accept-this-tab-capture",
            "--auto-select-tab-capture-source-by-title=vLive",
            "--autoplay-policy=no-user-gesture-required",
        ],
    )
    page = browser.new_page(viewport={"width": 1200, "height": 680})
    page.on("pageerror", lambda err: print(str(err).replace(url, "...")))
    page.on("console", lambda msg: print(msg.text.replace(url, "...")[:230]))
    page.context.grant_permissions(["microphone"])
    if options:
        audio = bytearray()

        def observe(packet):
            if packet[:1] == b"A":
                audio.extend(packet[1:])

        page.on("websocket", lambda ws: ws.on("framesent", observe))

    def seen(msg):
        if isinstance(msg, str) and ('"pick"' in msg or '"ready"' in msg):
            print(msg.strip())

    page.on("websocket", lambda ws: ws.on("framereceived", seen))
    page.goto(url)
    print(page.title())
    for mode in modes:
        page.locator("#swap").set_checked(mode != "fixed")
        page.click("#mic" if mode in ("blue", "orange") else "#sample")
        last = ""
        for _ in range(64):
            page.wait_for_timeout(400)
            now = page.locator("#status").inner_text() + " " + page.locator("#counts").inner_text()
            if now != last:
                print(now)
            last = now
            if page.is_disabled("#stop"):
                break
            if mode == "stop" and "送入模型 2" in now:
                page.keyboard.press("Escape")
                page.wait_for_timeout(5200)
        picked = page.locator(".chosen").evaluate_all("(els)=>els.map(e=>e.id)")
        print(mode, picked)
        if options:
            import numpy as np
            from scipy.signal import correlate

            with wave.open(str(voice)) as src:
                ref = np.frombuffer(src.readframes(src.getnframes()), dtype="<i2").astype(float)
            sent = np.frombuffer(audio, dtype="<i2").astype(float)
            corr = correlate(sent, ref) / (np.linalg.norm(ref) * np.linalg.norm(sent))
            print(
                "voice correlation",
                round(float(corr.max()), 3),
                "lag ms",
                round((corr.argmax() + 1 - len(ref)) / 16),
            )
        assert page.is_disabled("#stop")
        if mode == "stop":
            assert "已停止" in last and not picked
        else:
            assert "送入模型 6" in last
            assert picked == (["L"] if mode in ("swap", "orange") else ["R"])
        page.wait_for_timeout(1500)
    browser.close()
