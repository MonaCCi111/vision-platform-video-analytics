const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../app/static/index.html'), 'utf8');
const source = html.match(/async function openSession\(\) \{[\s\S]*?\n\}/)[0];

test('aborts a stalled session request and releases its timer', async () => {
  let cleared = false;
  const context = vm.createContext({
    localStorage: { getItem: () => JSON.stringify({ accessToken: 'unit-test-token' }) },
    AbortController,
    setTimeout: fn => { queueMicrotask(fn); return 1; },
    clearTimeout: () => { cleared = true; },
    fetch: (_, { signal }) => new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' })));
    })
  });
  vm.runInContext(source, context);
  await assert.rejects(vm.runInContext('openSession()', context), /12 секунд/);
  assert.equal(cleared, true);
});

test('opens a session without waiting for the timer when the server responds', async () => {
  let cleared = false;
  const context = vm.createContext({
    localStorage: { getItem: () => JSON.stringify({ accessToken: 'unit-test-token' }) },
    AbortController,
    setTimeout: () => 1,
    clearTimeout: () => { cleared = true; },
    fetch: async () => ({ ok: true, status: 204 })
  });
  vm.runInContext(source, context);
  await vm.runInContext('openSession()', context);
  assert.equal(cleared, true);
});
