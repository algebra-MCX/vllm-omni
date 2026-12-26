// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { chromium } = require('playwright');

async function exercise() {
  const { JobScreen } = await import('./tasks/job/task.mjs');
  const screen = new JobScreen();
  await screen.attach();
  const initial = screen.shown();
  const take = step => screen.take(step, screen.planSource);
  const city = screen.controls.find(c => c.name === 'City');
  const click = await take({ do: 'click', x: city.x, y: city.y });
  const duplicate = await take({ do: 'type', on: city.n, text: 'Paris' });
  await screen.look();
  const focused = screen.controls.find(c => c.isFocused)?.name;
  const edits = [];
  for (const [on, text] of [[1, 'Ada'], [2, 'Rome']]) {
    edits.push(await take({ do: 'type', on, text }));
    await screen.look();
  }
  const held = screen.planSource;
  if (held) {
    await screen.interrupt();
    await screen.look();
    const late = await screen.take({ do: 'type', on: 2, text: 'Paris' }, held);
    if (!late.result.startsWith('nothing was done')) throw new Error('stale plan was accepted');
    await screen.look();
  }
  const fields = screen.controls.map(c => c.value);
  const changed = initial !== screen.shown();
  await take({ do: 'type', on: city.n, text: '' });
  await screen.look();
  const restored = screen.controls.map(c => c.value);
  const refused = await take({ do: 'key', key: 'Enter' });
  await globalThis.tabCall('close');
  let stopped;
  try {
    stopped = (await take({ do: 'type', on: 2, text: 'Paris' })).over;
  } catch (error) {
    stopped = error.message === 'Desktop session ended';
  }
  return { click, duplicate, focused, edits, fields, restored, changed, refused, stopped };
}

async function main(root) {
  assert.ok(root, 'Pass the path to apps/vlive/web');
  const child = spawn(process.env.PYTHON || 'python3',
    ['-m', 'apps.vlive.desktop.serve', '--web-root', root], { stdio: ['ignore', 'pipe', 'inherit'] });
  let browser;
  const timeout = setTimeout(() => child.kill(), 30000);
  try {
    const url = await new Promise((resolve, reject) => {
      child.once('error', reject);
      child.once('exit', code => reject(new Error('Agent exited before startup: ' + code)));
      child.stdout.once('data', chunk => resolve(chunk.toString().trim()));
    });
    browser = await chromium.launch();
    const page = await browser.newPage();
    await page.goto(url);
    assert.equal(new URL(page.url()).hash, '');
    await page.selectOption('#task', 'job', { timeout: 6000 });
    const result = await page.evaluate(exercise);
    assert.equal(result.click.result, 'focused City');
    assert.equal(result.focused, 'City');
    assert.match(result.duplicate.result, /look again/);
    assert.deepEqual(result.edits.map(edit => edit.result), ['updated Name', 'updated City']);
    assert.deepEqual(result.fields, ['Ada', 'Rome']);
    assert.ok(result.changed);
    assert.deepEqual(result.restored, ['Ada', '']);
    assert.match(result.refused.result, /only click and type/);
    assert.ok(result.stopped);
    console.log(result);
  } finally {
    clearTimeout(timeout);
    child.kill();
    await browser?.close();
  }
}

main(process.argv[2]).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
