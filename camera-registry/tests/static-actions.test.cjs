const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../app/static/index.html'), 'utf8');
const source = html.match(/function forwardCameraAction\(target, send\) \{[\s\S]*?\n\}/)[0];
const forward = new Function('return (' + source + ')')();
for (const kind of ['training', 'modules']) {
  test('forwards catalogue ' + kind + ' action to its parent', () => {
    const button = {
      dataset: { [kind]: '17' },
      hasAttribute: name => name === 'data-' + kind,
      closest: () => ({ querySelector: () => ({ textContent: 'Camera 17' }) })
    };
    const messages = [];
    assert.equal(forward({ closest: () => button }, message => messages.push(message)), true);
    assert.deepEqual(messages, [{ type: 'registry-' + kind, id: 17, title: 'Camera 17' }]);
  });
}
test('leaves other catalogue actions to the existing handler', () => {
  assert.equal(forward({ closest: () => null }, () => assert.fail('unexpected message')), false);
});
