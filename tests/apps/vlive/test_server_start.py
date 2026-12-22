# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
"""Check that the launchers only parameterize the upstream CLI."""

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = [pytest.mark.cpu, pytest.mark.core_model]
ROOT = Path(__file__).resolve().parents[3]
LIVE = ROOT / "apps/vlive"


def launch(tmp_path: Path, launcher="serve.sh", **overrides):
    deploy = LIVE / "backends" / ("single_model" if launcher == "backend.sh" else "native_duplex") / "deploy"
    cli = tmp_path / "vllm"
    cli.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    cli.chmod(0o700)
    env = {"PATH": f"{tmp_path}:/bin:/usr/bin", "MODEL": "/models/test with spaces", **overrides}
    return subprocess.run(
        ["bash", str(deploy / launcher), "--served-model-name", "test model"],
        check=False,
        env=env,
        cwd=tmp_path,
        text=True,
        capture_output=True,
    )


def test_native_server_requires_deployment_config(tmp_path: Path):
    run = launch(tmp_path)
    assert run.returncode != 0 and not run.stdout
    assert "VLIVE_DEPLOY_CONFIG" in run.stderr


def test_portable_server(tmp_path: Path):
    config = tmp_path / "model.yaml"
    config.touch()
    run = launch(tmp_path, VLIVE_DEPLOY_CONFIG=str(config))
    assert run.returncode == 0, run.stderr
    args = run.stdout.splitlines()
    assert args[:3] == ["serve", "/models/test with spaces", "--omni"]
    assert args[-6:] == ["--host", "127.0.0.1", "--port", "18391", "--served-model-name", "test model"]
    assert "--trust-remote-code" not in args


def test_custom_deploy(tmp_path: Path):
    config = tmp_path / "other deployment.yaml"
    config.write_text("session_mode: duplex\n")
    opts = {"VLIVE_DEPLOY_CONFIG": str(config), "VLIVE_PORT": "9123", "VLIVE_HOST": "::1"}
    host = launch(tmp_path, **opts)
    assert host.returncode == 0
    assert host.stdout.splitlines()[4:9] == [str(config), "--host", "::1", "--port", "9123"]


@pytest.mark.parametrize(
    "bad", [{"VLIVE_DEPLOY_CONFIG": "missing"}, {"VLIVE_PORT": "0"}, {"VLIVE_PORT": "65536"}, {"MODEL": ""}]
)
def test_invalid_server_settings(tmp_path: Path, bad: dict[str, str]):
    config = tmp_path / "model.yaml"
    config.touch()
    run = launch(tmp_path, **{"VLIVE_DEPLOY_CONFIG": str(config), **bad})
    assert run.returncode != 0
    assert not run.stdout


def test_qwen38_planner_profile(tmp_path: Path):
    run = launch(tmp_path, "planner.sh", MODEL="/models/Qwen3.8-27B")
    assert run.returncode == 0, run.stderr
    args = run.stdout.splitlines()
    assert args[args.index("--tool-call-parser") + 1] == "qwen3_coder"
    assert args[args.index("--reasoning-parser") + 1] == "qwen3"
    assert json.loads(args[args.index("--default-chat-template-kwargs") + 1]) == {"reasoning_effort": "low"}
    assert "--enforce-eager" not in args


def test_planner_uses_upstream_tool_parser(tmp_path: Path):
    run = launch(tmp_path, "planner.sh", VLIVE_PLANNER_PORT="18594", VLIVE_TOOL_PARSER="hermes")
    assert run.returncode == 0, run.stderr
    args = run.stdout.splitlines()
    assert args[:2] == ["serve", "/models/test with spaces"]
    assert args[args.index("--port") + 1] == "18594"
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert args[args.index("--tool-call-parser") + 1] == "hermes"
    assert "--enable-auto-tool-choice" in args and "--omni" not in args
    assert launch(tmp_path, "planner.sh", VLIVE_PLANNER_PORT="0", VLIVE_TOOL_PARSER="hermes").returncode != 0
    assert launch(tmp_path, "planner.sh").returncode != 0


def test_mac_launcher_can_open_while_services_are_offline(tmp_path: Path):
    """No macOS permissions, server or actual launch needed."""
    home = tmp_path / "home"
    (home / "Applications/vLive.app").mkdir(parents=True)
    (home / "Library/Logs/vLive").mkdir(parents=True)
    for name, command in {
        "codesign": "exit 0",
        "plutil": "echo org.vllm.vlive.prototype",
        "pgrep": "exit 1",
        "curl": "exit 1",
        "open": """printf '%s\\n' "$@"
while [ "$#" -gt 0 ]; do
    if [ "$1" = "--stdout" ]; then echo '{"event":"idle"}' > "$2"; exit 0; fi
    shift
done
exit 1""",
    }.items():
        stub = tmp_path / name
        stub.write_text("#!/bin/sh\n" + command + "\n")
        stub.chmod(0o700)

    root = tmp_path / "repo/apps/vlive"
    (root / "client").mkdir(parents=True)
    script = root / "run.sh"
    script.write_bytes((LIVE / "run.sh").read_bytes())
    build = tmp_path / "repo/.local_private/vlive"
    build.mkdir(parents=True)
    (build / "apple-development.sha1").write_text("A" * 40)
    run = subprocess.run(
        ["bash", str(script)],
        env={
            "HOME": str(home),
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "VLIVE_PLANNER_PORT": "18594",
            "VLIVE_STREAM_PORT": "18635",
            "VLIVE_MODEL_LABEL": "Example Model",
        },
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert run.returncode == 0, run.stderr
    assert "VLIVE_PLANNER_PORT=18594" in run.stdout.splitlines()
    assert "VLIVE_STREAM_PORT=18635" in run.stdout.splitlines()
    assert "VLIVE_MODEL_LABEL=Example Model" in run.stdout.splitlines()


def test_configurable_chat_backend(tmp_path: Path):
    template = tmp_path / "my template.jinja"
    template.write_text("{{ messages }}")
    env = dict(
        MODEL="org/compatible",
        VLIVE_MODEL_NAME="custom model",
        VLIVE_CHAT_TEMPLATE=str(template),
        VLIVE_MODEL_PORT="9101",
        VLIVE_TOOL_PARSER="other_parser",
        VLIVE_MAX_NUM_SEQS="4",
    )
    run = launch(tmp_path, "backend.sh", **env)
    assert run.returncode == 0, run.stderr
    args = run.stdout.splitlines()
    assert args[:4] == ["serve", "org/compatible", "--served-model-name", "custom model"]
    assert args[args.index("--port") + 1] == "9101"
    assert args[args.index("--chat-template") + 1] == str(template)
    assert args[args.index("--tool-call-parser") + 1] == "other_parser"
    assert args[args.index("--max-num-seqs") + 1] == "4"
    assert args[-2:] == ["--served-model-name", "test model"]
    for bad in ("0", "70000", "not-a-port"):
        assert launch(tmp_path, "backend.sh", VLIVE_MODEL_PORT=bad).returncode != 0
    assert launch(tmp_path, "backend.sh", VLIVE_CHAT_TEMPLATE="missing").returncode != 0
