const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const source = ts.createSourceFile('client.ts', fs.readFileSync(path.join(__dirname, '../src/api/client.ts'), 'utf8'), ts.ScriptTarget.Latest);
const mapping = source.statements.find(node => ts.isFunctionDeclaration(node) && node.name.text === 'normalizeSessionUser');
const mapped = {};
const js = ts.transpileModule('export ' + mapping.getText(source), { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;
new Function('exports', 'normalizeGlobalRole', js)(mapped, input => input.global_role || 'user');
const policy = {};
const policySource = fs.readFileSync(path.join(__dirname, '../src/auth/trainingAccess.ts'), 'utf8');
new Function('exports', ts.transpileModule(policySource, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText)(policy);

test('preserves training capabilities returned by the server', () => {
  const user = mapped.normalizeSessionUser({ user_id: 1, global_role: 'admin', training_actions: ['view', 'collect'] });
  assert.deepEqual(user.training_actions, ['view', 'collect']);
  assert.equal(policy.canUseTraining(user), true);
});

test('an admin-shaped technical profile without actions cannot expose training navigation', () => {
  const user = mapped.normalizeSessionUser({ user_id: 1, global_role: 'admin', training_actions: [] });
  assert.equal(policy.canUseTraining(user), false);
});

test('old or incomplete session data waits for server capabilities', () => {
  const user = mapped.normalizeSessionUser({ user_id: 1, global_role: 'admin' });
  assert.deepEqual(user.training_actions, []);
  assert.equal(policy.canUseTraining(user), false);
});

const accessSource = ts.createSourceFile('access.ts',
  fs.readFileSync(path.join(__dirname, '../src/auth/access.ts'), 'utf8'), ts.ScriptTarget.Latest);
const auditPolicy = accessSource.statements.find(node => ts.isFunctionDeclaration(node) && node.name.text === 'canViewUpdates');
const auditAccess = {};
new Function('exports', ts.transpileModule(auditPolicy.getText(accessSource),
  { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText)(auditAccess);

test('updates navigation requires a server capability on a global administrator profile', () => {
  for (const [global_role, can_view_updates, expected] of [
    ['admin', true, true], ['admin', false, false], ['admin', undefined, false],
    ['reviewer', true, false], ['user', true, false]
  ]) {
    const profile = mapped.normalizeSessionUser({ user_id: 1, global_role, can_view_updates });
    assert.equal(auditAccess.canViewUpdates(profile), expected);
  }
  assert.equal(auditAccess.canViewUpdates(undefined), false);
});
