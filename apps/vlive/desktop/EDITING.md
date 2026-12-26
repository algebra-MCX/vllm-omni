# Local TextEdit trials

This module is only for controlled trials with disposable, short plain text
documents under the system temporary directory. It does not expose a write
endpoint. The Web preview always uses the read-only Observer.

## Protocol

The trusted local caller constructs an EditTrial with a path, opens it and
separately calls grant with the same path. A new observation is required
after granting. Save the original observation_id, window_id, window_generation
and task_revision with each planning request. Send these with a unique
action_id, do=type, on=1 and the new text. This replaces the entire short
document. Both the original and replacement must contain at most 256 printable
characters on a single line. A tab or trailing newline in the original blocks
the edit so that the same text rules allow explicit restoration.
AX writes are limited to the selected foreground editor.
There is no keyboard injection, submit, save, retry or automatic undo.

Each observation authorizes at most one step. Up to 48 source records (no
images) survive newer looks. Interrupt and write admission discard all of them.
A second writer is refused immediately. The bridge forwards interruptions to
`advance_turn` and calls `stop` before native cleanup. Direct callers must do
the same, discard pending work and never retry on an unknown result.
Missing or stale bindings, ambiguous targets, lost focus, changes to the
original text, and frames older than three seconds block writes. A granted
observation requires an actual sample after the first AX read and unchanged
text at a second AX read. A write requires a new observation after readback.

The trial polls macOS HID counters every 10 ms and checks again immediately
before dispatch. It reads no key contents. Counter changes can also come
from other system activity. Revocation and final write admission share a lock.
Admission is counted immediately before the AX setter, which can block. An
admitted operation cannot be recalled. Input can arrive before detection or
during an in-flight request. An
uncertain result ends the trial. Never attempt automatic restoration after
takeover. Always call revoke in a finally block.

## Real macOS tests

Follow [the observation setup](OBSERVATION.md) and grant Input Monitoring.
The initial run keeps the documents in the background. An independent AX
edit tests stale input rejection. The external edit is performed by the
test driver. This case does not test an accepted agent write.

```sh
export VLIVE_TEST_TEXTEDIT=1
python -m pytest --confcutdir=tests/apps/vlive -o addopts='' -q tests/apps/vlive/test_edit.py
```

Set VLIVE_TEST_TAKEOVER=1 and run with -s -k test_takeover to exercise
revocation with a pending request. After the prompt, click or scroll.
The check records a counter change and a blocked request. It does not
identify who generated the event or measure physical onset latency.

For a dedicated foreground trial, pause typing and use the following command.
It brings one disposable document to the front, requests a correction, verifies
it and explicitly submits a separate restoration while the grant is valid.

```sh
VLIVE_TEST_WRITE=1 python -m pytest --confcutdir=tests/apps/vlive -o addopts='' -q tests/apps/vlive/test_edit.py -k test_reversible_edit
```

For an interactive takeover check, also set up the numbered bridge and Web
checkout from [OBSERVATION.md](OBSERVATION.md). Run in a dedicated Mac
session with system alert sounds enabled. Wait for the beep before pressing
Shift once. The driver holds a proposal in an asyncio task, requires focus
and a modifier change within the three-second source lifetime, then releases
it directly to the executor. The timer uses the last modifier event reported
by Quartz. It estimates software detection delay, not hardware onset. An early
event invalidates the run. There is no write fallback on timeout.

```sh
VLIVE_TEST_WRITE=1 VLIVE_TEST_TAKEOVER=1 python -m pytest --confcutdir=tests/apps/vlive -o addopts='' -s tests/apps/vlive/test_edit.py -k test_foreground_takeover
```
