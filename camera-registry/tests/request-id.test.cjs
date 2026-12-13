const { test } = require('node:test');
const assert = require('node:assert/strict');
const { webcrypto } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../app/static/index.html'), 'utf8');
const source = html.match(/function newCameraRequestId\(\) \{[\s\S]*?\n\}/)[0];

test('creates valid, distinct request IDs with HTTP-compatible crypto', () => {
  const context = vm.createContext({ crypto: { getRandomValues: webcrypto.getRandomValues.bind(webcrypto) } });
  vm.runInContext(source, context);
  const ids = Array.from({ length: 100 }, () => vm.runInContext('newCameraRequestId()', context));
  for (const id of ids) assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.equal(new Set(ids).size, ids.length);
});

test('uses native randomUUID when supported', () => {
  const context = vm.createContext({ crypto: { randomUUID: () => 'native-id' } });
  vm.runInContext(source, context);
  assert.equal(vm.runInContext('newCameraRequestId()', context), 'native-id');
});
