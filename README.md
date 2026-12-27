# Generated outputs for MAGI-2 Preview and Lance

These are AI-generated test outputs for the [community roadmap](https://github.com/vllm-project/vllm-omni/issues/9536#issuecomment-6627895771) and [integration proposal](https://github.com/vllm-project/vllm-omni/issues/13127). They are not ground truth. Download each file with GitHub's raw button. The MP4 files use H.264 and, for MAGI-2, AAC. The corresponding float WAV files retain the original audio samples.

The input is [rabbit.png](https://github.com/vllm-project/vllm-omni/blob/99214dfcfe1a280762f4753ac4cfaa8d80b43e79/tests/assets/wan22_i2v/rabbit.png), SHA-256 `fbacd067bb5b59616fc3dc389b0770a1320e11ad3e4645d1faa36c20b2f4e596`. The edit prompt was “Turn the scene into a watercolor painting.” Video prompts used “The rabbit hops forward.” Seed 42, one request at a time, eager mode. The two backends ran sequentially in separate engines. The table links each original comparison and the saved results. Video previews are lossy. Comparisons in the tests and independent array comparisons during export ran before encoding.

| Case | Legacy | Unified | Second unified request | Frame and audio checks |
| --- | --- | --- | --- | --- |
| image_edit | [PNG](image_edit/legacy-0.png) | [PNG](image_edit/unified-0.png) | — | [checks](image_edit/comparison.json) |
| image_to_video | [MP4](image_to_video/legacy-0.mp4) | [MP4](image_to_video/unified-0.mp4) | — | [checks](image_to_video/comparison.json) |
| resident | [MP4](resident/legacy-0.mp4) [WAV](resident/legacy-0.wav) | [MP4](resident/unified-0.mp4) [WAV](resident/unified-0.wav) | — | [checks](resident/comparison.json) |
| module | [MP4](module/legacy-0.mp4) [WAV](module/legacy-0.wav) | [MP4](module/unified-0.mp4) [WAV](module/unified-0.wav) | [MP4](module/unified-1.mp4) [WAV](module/unified-1.wav) | [checks](module/comparison.json) |
| layer | [MP4](layer/legacy-0.mp4) [WAV](layer/legacy-0.wav) | [MP4](layer/unified-0.mp4) [WAV](layer/unified-0.wav) | [MP4](layer/unified-1.mp4) [WAV](layer/unified-1.wav) | [checks](layer/comparison.json) |
| allgather | [MP4](allgather/legacy-0.mp4) [WAV](allgather/legacy-0.wav) | [MP4](allgather/unified-0.mp4) [WAV](allgather/unified-0.wav) | [MP4](allgather/unified-1.mp4) [WAV](allgather/unified-1.wav) | [checks](allgather/comparison.json) |
| vae_parallel | [MP4](vae_parallel/legacy-0.mp4) [WAV](vae_parallel/legacy-0.wav) | [MP4](vae_parallel/unified-0.mp4) [WAV](vae_parallel/unified-0.wav) | [MP4](vae_parallel/unified-1.mp4) [WAV](vae_parallel/unified-1.wav) | [checks](vae_parallel/comparison.json) |

## Reproduction and limitations

- CUDA 13.2, PyTorch 2.14.0+cu132, vLLM 0.35.0, Transformers 5.25.1. NVIDIA H20-3e. Tests ran on the [M12 reference](https://github.com/specture724/vllm-omni/tree/0a311b3f44d6a91331390aa8743e25f0a56a6fab) with MAGI-2 and Lance sources based on `99214dfc`, family changes and additional support for reader fingerprints, import trap restoration, module alignment, the offload-enabled flag and lazy slicing. These runs do not establish that unmodified upstream main supports the unified runtime. They are correctness checks with no speed or quality improvement claim.
- [Lance](https://huggingface.co/bytedance-research/Lance/tree/7395315758865e6f56ab87ad06a88c7ac172f056) on one GPU, two steps. Image edit uses Lance_3B. Image-to-video uses Lance_3B_Video and 5 frames at 12 fps for playback. Each Lance test compared 2,949 logical tensors. The separate W13 packing test uses layer 10 from the actual MAGI-2 checkpoint.
- [MAGI-2 Preview](https://huggingface.co/sand-ai/MAGI-2-preview/tree/2dea51b64db47ee5b4402d36fd90829a0c58913b) on four GPUs, BF16, deterministic mode, 256×448, 125 frames, 12.5 fps, 44.1 kHz stereo, one step. The resident comparison uses SP4 and text TP4. It checks 9,354 logical tensors. Default fused CUDA execution is outside this evidence.
- A local Python 3.12 monitoring callback saved the returned image and audio arrays on return from the test helper. It did not change the tested source, runner, weights or outputs. For each case, comparison.json records the source dtype, shape and SHA-256 over C-order bytes before encoding. All images and video frames were decoded again, and the original WAV samples were read back. For audio/video we checked presentation timestamps, sample continuity, start offsets and end-time differences. These checks address timeline alignment only.
- Reproduction requires a compatible integrated runtime, the checkpoints above and the corresponding model/test code. Set `VLLM_OMNI_MAGI2_MODEL` and `VLLM_OMNI_LANCE_MODEL` to the local snapshot directories. Use `MAGI2_DETERMINISTIC=1`. The test file is `tests/e2e/offline_inference/test_magi2_lance_weight_parity.py`. Each test runs with `python -m pytest -svx --run-level=full_model` followed by the file and selection below.
- [SHA-256 checksums](SHA256SUMS) cover the exported files. No model parameters or private cluster logs are included. Generated and checked with assistance from OpenAI Codex.

### Loader

[Candidate 8787ad97](https://github.com/algebra-MCX/vllm-omni/commit/8787ad97031219733a3556661ea1730e0773eae8), tested model and end-to-end sources in integrated Git tree `81447a3847c794733ec12d385cae1e76185fbae9`. Three tests passed in job 37398 with `-k 'test_lance_weight_parity or test_magi2_w13'`. One passed in job 37399 with `-k test_magi2_weight_parity`.

### Offloader

[Candidate cdf3328f](https://github.com/algebra-MCX/vllm-omni/commit/cdf3328f124da4cea34abaef74c9fcc2faf77043), tested model and end-to-end sources in integrated Git tree `a638f5d19d0cf88d6d8edc115f21b293adc82914`. Four tests passed in job 37402 with `-k 'test_magi2_weight_parity and not resident'`. Module, layer and parallel VAE use SP4 with text TP1. AllGather uses TP2 / SP2 with text TP2. The VAE case also distributes five actual decoder tiles across four ranks. In each case a worker RPC sends the first real audio latent with transposed axes to trigger a channel error between the two unified requests. This checks component recovery.
