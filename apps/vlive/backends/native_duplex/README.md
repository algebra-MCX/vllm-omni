# Native Duplex and optional visual planner

Connect the Mac directly to the upstream Realtime Duplex service.
The service owns turn decisions and KV state. No Python gateway is required.

| Component | Responsibility |
| --- | --- |
| [deploy/serve.sh](deploy/serve.sh) | Start the native service |
| [deploy/planner.sh](deploy/planner.sh) | Start an optional visual model |
| [tools.py](tools.py) | Declare and decode the delegated vocabulary |
| [planner.py](planner.py) | Run the visual planning loop on the client |

Device control requires the consumed video event ID in `response.created.frame_id`.
Without this extension only text responses are usable.

Without a planner the service receives [direct tools](../../core/actions.py).
With a planner it receives `computer_use` and `delegate`. Only a completed
`delegate` call starts a planner request. The [client](../../client/session.py)
provides fresh frames and the same guarded dispatch used for direct actions.
See [Mac settings](../../README.md#native-tools) for connection options.

## Any supported host

For an optional native service, provide a trusted checkpoint and its deployment
YAML. The service must support independent audio and video, text responses
and declared tools. Configure the Mac with `VLIVE_DECLARED_PORT` pointing
to the forwarded port. Use these commands from the repository root.

```bash
export MODEL=/path/to/checkpoint
export VLIVE_DEPLOY_CONFIG=/path/to/deployment.yaml
bash apps/vlive/backends/native_duplex/deploy/serve.sh
```

The command replaces the shell with `vllm serve "$MODEL" --omni` and passes
additional CLI arguments unchanged. The defaults listen on loopback port
18391. Check `curl --fail http://127.0.0.1:18391/health` on the serving host.
For a remote client use a private forward, for example
`ssh -NT -L 127.0.0.1:18391:127.0.0.1:18391 HOST`. If you already run a
compatible endpoint, connect to it directly and skip the launch command.

| Setting | Effect |
| --- | --- |
| `MODEL` | Model ID or checkpoint path passed to the upstream CLI |
| `VLIVE_HOST`, `VLIVE_PORT` | Bind address and port. Keep the service private. |
| `VLIVE_DEPLOY_CONFIG` | Required deployment YAML for local hardware or concurrency settings |

## Optional visual planner

Run on the planner device in a vLLM environment. The default checkpoint is
[Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B). Its launch profile
selects the Qwen reasoning parser, the qwen3_coder tool parser and low
reasoning effort for the first latency comparison. Override with
`--default-chat-template-kwargs '{"reasoning_effort":"medium"}'` for a
separate quality comparison. Check both task success and time to first
correct action. The client retains a 15-second HTTP timeout per step.

```bash
bash apps/vlive/backends/native_duplex/deploy/planner.sh --max-model-len 32768 --max-num-seqs 2
```

For an offline checkpoint set `MODEL` to the local directory ending in
`Qwen3.8-27B`. Other models require their own tool parser. The previous
Qwen3-VL baseline is still available for comparisons.

```bash
MODEL=Qwen/Qwen3-VL-8B-Instruct VLIVE_TOOL_PARSER=hermes VLIVE_PLANNER_PORT=18594 \
    bash apps/vlive/backends/native_duplex/deploy/planner.sh --max-model-len 8192 --max-num-seqs 2
```

Forward this private port separately and pass the same local port to the
Mac launcher via `VLIVE_PLANNER_PORT`. The served name defaults to
`vlive-planner`. Direct tools and conversation do not use this endpoint.
The planner receives text and the latest submitted image on each step.

## Continuous observation

A text-only native Duplex deployment can observe the live desktop even
when the server advertises no tool support. For example, use the upstream
`vllm_omni/deploy/minicpmo_4_5_duplex_thinker_only.yaml` with a compatible
checkpoint, using the deployment command above. Forward the loopback port
privately. On the Mac, after building a candidate with the current requirements:

```bash
VLIVE_APP_PATH=/path/to/candidate/vLive.app VLIVE_STREAM_PORT=18635 bash apps/vlive/run.sh
```

The observer sends independent audio and visual appends through DuplexClient.
The model owns the live KV state and turn decisions. This mode never declares
desktop tools, never enables control, and does not route model text to an
executor. The gateway remains a separate option for desktop actions.
