// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { spawn } = require('node:child_process');

async function run() {
  const [document, webRoot] = process.argv.slice(2);
  assert.ok(document && webRoot);
  const browser = await chromium.launch();
  const server = spawn(process.env.PYTHON || 'python3',
    ['-m', 'apps.vlive.desktop.macos.preview', document, '--web-root', webRoot],
    { stdio: ['ignore', 'pipe', 'inherit'] });
  const timeout = setTimeout(() => server.kill(), 20000);
  try {
    const url = await new Promise((resolve, reject) => {
      server.once('error', reject);
      server.once('exit', code => reject(new Error('Preview exited ' + code)));
      server.stdout.once('data', data => resolve(data.toString().trim()));
    });
    const page = await browser.newPage();
    await page.goto(url);
    await page.selectOption('#task', 'job');
    const wave = readFileSync('tests/assets/minicpmo_4_5/response_required_16k.wav');
    assert.equal(wave.readUInt32LE(24), 16000);
    const audio = wave.subarray(wave.indexOf('data') + 8, wave.indexOf('data') + 8 + 4 * 32000);
    const integrated = await page.locator('#task option[value="video"]').count();
    if (integrated) await page.selectOption('#task', 'video');
    const result = await page.evaluate(async (encoded) => {
      const { JobScreen } = await import('./tasks/job/task.mjs');
      const screen = new JobScreen();
      await screen.attach();
      const field = screen.controls[0];
      if (screen.planSource) {
        const { job } = await import('./tasks/job/task.mjs');
        const agent = new job.loop.Agent({ screen, task: job });
        const old = screen.planSource;
        agent.interrupt();
        await screen.look();
        if (screen.planSource.binding.task_revision !== old.binding.task_revision + 1) throw Error('missing interruption');
        const { VideoUnits } = await import('./tasks/job/video.mjs');
        const units = new VideoUnits(1000);
        const pcm = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
        const revision = screen.planSource.binding.task_revision;
        const image = screen.shown();
        const boundaries = [];
        for (let offset = 0; offset < pcm.length; offset += 1024) {
          const chunk = pcm.subarray(offset, offset + 1024);
          agent.hearPcm(chunk.slice().buffer);
          const frame = units.append(chunk.length / 2, image);
          if (!frame) continue;
          const bitmap = await createImageBitmap(await (await fetch('data:image/png;base64,' + frame)).blob());
          if (!bitmap.width || !bitmap.height) throw Error('invalid frame');
          bitmap.close();
          boundaries.push(offset / 1024 + 1);
        }
        if (screen.planSource) throw Error('speech did not invalidate the pending source');
        await screen.look();
        if (screen.planSource.binding.task_revision !== revision + 1) throw Error('local interruption did not reach Mac');
        agent.stop();
        if (String(boundaries) !== '32,63,94,125') throw Error('incorrect frame boundaries: ' + boundaries);
      }
      const reply = await screen.take({ do: 'type', on: field.n, text: 'Rome' }, screen.planSource);
      await screen.look();
      const seen = screen.shown().startsWith('data:image/');
      await globalThis.tabCall('close');
      return { seen, field: field.name, result: reply.result };
    }, audio.toString('base64'));
    assert.deepEqual(result, { seen: true, field: 'Document', result: 'nothing was done: read-only session' });
    console.log({ ...result, testedVideo: Boolean(integrated) });
  } finally {
    clearTimeout(timeout);
    server.kill();
    await browser.close();
  }
}
run().catch(err => { console.error(err); process.exitCode = 1; });
