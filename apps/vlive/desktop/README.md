# vLive desktop bridge and AppKit demo

This experiment connects the [Web preview's JobScreen](https://github.com/lisawocado/vllm-omni/blob/b0bbd7e13eb1876116bb8cebf12f2bee48e18778/apps/vlive/web/tasks/job/task.mjs)
to a native AppKit order form. It exercises the desktop adapter proposed in
[#12492](https://github.com/vllm-project/vllm-omni/issues/12492) without a model or microphone.

The loopback server lives in [serve.py](serve.py) and injects [bridge.js](bridge.js).
The [demo](demo/) contains the AppKit form and its executor. For a separate
read-only TextEdit provider, see [#13129](https://github.com/vllm-project/vllm-omni/pull/13129).

The demo owns exactly one test window with two editable fields and no submit
button. It renders its own content view and changes its own controls. It never
requests Screen Recording or Accessibility permission. Selecting another app,
global input monitoring, speech interruption and streaming inference are outside
this experiment.

## Run the scripted example

On a Mac with a graphical session, start in the repository root. Use Python
3.12, Node 22 and a trusted copy of the Web preview. The Web code runs with
access to the test form. Only use sample data.

```bash
python3 -m venv .venv-desktop
source .venv-desktop/bin/activate
python -m pip install -r apps/vlive/desktop/requirements.txt pytest
git fetch --no-tags https://github.com/lisawocado/vllm-omni.git b0bbd7e13eb1876116bb8cebf12f2bee48e18778
git worktree add --detach ../vlive-preview FETCH_HEAD
export WEB_ROOT=../vlive-preview/apps/vlive/web

npm install --prefix "$VIRTUAL_ENV" playwright
export NODE_PATH="$VIRTUAL_ENV/node_modules"
"$NODE_PATH/.bin/playwright" install chromium
node tests/apps/vlive/smoke.cjs "$WEB_ROOT"
```

Leave the form alone while the script runs. Chromium selects **Browser job**
and uses the preview's unmodified `JobScreen` with scripted steps. It focuses
City by coordinates, rejects a second action without a fresh observation,
writes Ada and Rome, checks the changed image and reads both values back.
It clears City, checks that Ada remains and verifies rejection of Enter and
further actions after closing the session.

## Check takeover manually

```bash
python -m apps.vlive.desktop.serve --web-root "$WEB_ROOT"
```

Open the printed loopback URL once. Keep it private. The server inserts
`bridge.js` before the Web entry point in the served response only. The
bridge removes the one-time key from the URL fragment and pairs over a
same-origin WebSocket. The Web checkout stays unchanged. In the browser
console, run the following commands one at a time.

```js
await tabCall('open', [])
await tabCall('look')
await tabCall('act', {do: 'type', on: 1, text: 'Ada'})
await tabCall('look')
```

Click the native form. Its title should change to **Control revoked**.
Return to the console and try the pending write.

```js
await tabCall('act', {do: 'type', on: 2, text: 'Paris'})
```

City should remain blank. Close the form and restart the agent to pair again.
A key or mouse press delivered to the form, loss of key-window status,
window closure, client close or detected disconnect ends the grant. Escape
in another application is outside the agent's event queue.

## Interface and tests

- `look` returns a PNG data URL, pixels per point, content bounds and
  numbered controls in top-left window coordinates. Web handles view scaling.
- `act` accepts `click` by control number or point, or `type` by number
  to replace a value with up to 80 printable characters. It checks focus
  and reads back the field after dispatch.
- Use a single sequential caller. Every action attempt consumes the latest
  observation. A changed field, focus, geometry or age over 15 seconds
  requires another look. The preview sends no observation ID, so concurrent
  plans spanning multiple observations cannot be distinguished.

```bash
python -m pytest --noconftest -o addopts='' -q tests/apps/vlive/test_desktop.py
VLIVE_TEST_APPKIT=1 python -m pytest --noconftest -o addopts='' -q tests/apps/vlive/test_desktop.py
```

The first command uses a fake window and a local socket. The second also
opens native windows, queues synthetic input, posts a focus-loss notification
and checks window closure. Both commands omit the engine fixtures.

### Interruptible providers

The injected bridge keeps the four tab operations. It adds a monotonic request
ID to the private socket envelope so a control reply can precede an outstanding
look. The interrupt signal advances the provider's revision. A close invalidates
authority before asynchronous capture cleanup. At most one capture and one
action can be in flight. Excess work is refused, never queued for later replay.
An external provider has separate stop and cleanup methods. The AppKit demo
stays on the main thread and still supports the sequential preview above.

With the companion Web changes, keep `screen.planSource` when planning and pass
it as the second argument to `screen.take(step, source)`. The smoke test also
holds a plan across an interruption, refreshes the picture, then verifies the
late edit was refused. Legacy form calls without a source retain the original
sequential limitations. Do not use them for external edits.
