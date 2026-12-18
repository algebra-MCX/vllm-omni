# Native audio and visual input checks

Run from this directory with Python 3.11 or later. The CPU checks use pybase64, Pillow, NumPy, SciPy, sherpa-onnx and the local vits-melo-tts-zh_en voice. The fixture builder writes two synthetic WAV files. You can substitute your own 16 kHz mono PCM16 blue.wav and orange.wav files up to three seconds long.

```bash
python av_cases.py --voice "$VOICE_DIR" --out "$INPUTS"
python check_inputs.py "$INPUTS"
```

Use a separate environment with vLLM-Omni 2a9492a57aae50b9c343a9a4bfb3084e9fab132d. The buffer check runs on CPU. The native probe needs an existing [Thinker-only duplex service](https://github.com/vllm-project/vllm-omni/blob/2a9492a57aae50b9c343a9a4bfb3084e9fab132d/examples/online_serving/minicpmo/README.md#thinker-only-full-duplex).

```bash
python check_buffer.py "$INPUTS"
python av_probe.py --url 'ws://127.0.0.1:8099/v1/realtime?duplex=1' \
  --model openbmb/MiniCPM-o-4_5 --inputs "$INPUTS" --out results.jsonl --seed 42
```

Use a fresh output path. The default run sends the supplied speech and two generated images per session. No screenshots, transcripts or expected answers are sent. The six-second input includes silence to allow native model decisions. Each run records packet times, client event IDs, response text and failures. Seed 42 sets trial order. Record the server seed separately.

The eight separate-frame cases cross two utterances from one synthetic speaker, two initial layouts and two final layouts. Four joint cases use static layouts with frames attached to audio at 0 and 1 s. Only separate-frame pairs hold the first frame fixed while varying the second. A pair passes only with two correct opposite answers. The probe exits nonzero for any incomplete or incorrect trial. Scoring cannot establish model consumption. The raw consumption field remains unknown pending independent engine traces. No actions are executed.

Use `--replay` with a new output path to repeat the orange case and its stationary control in both modes. These four trials reuse the same voice and initial layout. The replay is a diagnostic follow-up and stays separate from the initial twelve trials. The results and limitations are in [RESULTS.md](RESULTS.md).

The optional O2 audit reads local worker records from an instrumented, single-session, eager server on the same machine. Run `python audit_frames.py RUN_DIRECTORY` where the directory contains results.jsonl and worker-*.jsonl. Missing or ambiguous stages remain unknown. The stock server does not produce these worker files.

Use `--continuous` in a separate run to send six synthetic frames per session at 1 Hz for all eight independent-frame conditions. Frames at 0 and 1 s match the original test byte for byte. Subsequent frames hold the final layout, including after the voice ends. This tests repeated visual input with a generated scene. It does not measure desktop capture or action execution.

## Reproduce the optional trace

Use an isolated copy of the pinned engine on the same host as the probe, one session at a time. Use only the generated fixtures. Set `ENGINE` to the separate source checkout used to launch the server. Set `RUN` to a new directory on the same host. In the server shell, from this directory, prepare that copy before starting the service.

```bash
export VLIVE_TRACE="$RUN"
mkdir -m 700 "$VLIVE_TRACE"
patch --dry-run -p1 -d "$ENGINE" < trace.patch
patch -p1 -d "$ENGINE" < trace.patch
export PYTHONPATH="$ENGINE:$PWD${PYTHONPATH:+:$PYTHONPATH}"
```

Use the Thinker-only config with eager execution, one session, one sequence and stage 0 seed 42. The instrumented process must import this directory's `vlive_trace.py` and the patched source. In another shell, run the probe with `--out "$RUN/results.jsonl"`. Run `python audit_frames.py "$RUN"` after each experiment. Use a new trace directory and restart the service between configurations. Tracing adds CPU work and disk writes. Keep the unmodified server for the [live tab demo](tab/README.md).
