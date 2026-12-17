// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
// Run with node --test tests/apps/vlive/pcm_worklet.test.cjs
const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");
const fs = require("node:fs");

const source = fs.readFileSync(require.resolve(
  "../../../examples/online_serving/realtime_web/app/static/pcm_worklet.js"
), "utf8");

function capture(sampleRate, processorOptions, samples) {
  const packets = [];
  let Capture;
  vm.runInNewContext(source, {
    sampleRate,
    AudioWorkletProcessor: class {
      port = {postMessage: data => packets.push(new Int16Array(data))};
    },
    registerProcessor(name, processor) {
      assert.equal(name, "fullduplex-pcm-capture");
      Capture = processor;
    }
  });
  const mic = new Capture({processorOptions});
  for (let i = 0; i < samples.length; i += 128) {
    mic.process([[samples.subarray(i, i + 128)]]);
  }
  return packets;
}

test("realtime_web keeps the browser block size and PCM16 conversion", () => {
  const packets = capture(48000, {}, Float32Array.of(-1, 0, 1));
  assert.deepEqual(Array.from(packets[0]), [-32768, 0, 32767]);
});

for (const rate of [16000, 44100, 48000]) {
  test("one second at " + rate + " Hz yields 50 complete vLive frames", () => {
    const packets = capture(rate, {targetRate: 16000, frameSamples: 320}, new Float32Array(rate).fill(0.5));
    assert.equal(packets.length, 50);
    for (const packet of packets) {
      assert.equal(packet.length, 320);
      assert.ok(packet.every(x => x === 16384));
    }
  });
}
