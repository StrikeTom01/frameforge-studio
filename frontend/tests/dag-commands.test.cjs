const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const ts = require('typescript');
const source = fs.readFileSync(path.join(__dirname, '../src/features/canvas/commands.ts'), 'utf8');
const mod = { exports: {} };
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: mod, exports: mod.exports, structuredClone });
const c = mod.exports;
const n = (id) => ({ id, type: 'script', type_version: 1, config: {}, position: { x: 0, y: 0 } });
const e = (id, source, target) => ({ id, source, target, source_port: 'out', target_port: 'in', order: 0 });
const graph = { nodes: [n('a'), n('b'), n('c')], edges: [e('ab', 'a', 'b'), e('bc', 'b', 'c')] };
test('server JSON key order never marks a saved graph dirty', () => {
  const reordered = { nodes: graph.nodes.map(n=>({config:n.config,position:n.position,type_version:n.type_version,type:n.type,id:n.id})), edges: graph.edges.map(e=>({order:e.order,target_port:e.target_port,source_port:e.source_port,target:e.target,source:e.source,id:e.id})) };
  assert.equal(c.definitionFingerprint(graph), c.definitionFingerprint(reordered));
});
test('delete removes only selected node and incident edges; original is intact', () => {
  const next = c.removeNode(graph, 'b');
  assert.equal(next.nodes.length, 2); assert.equal(next.edges.length, 0); assert.equal(graph.edges.length, 2);
});
test('duplicate gets fresh identity and never inherits task/output fields', () => {
  const original = { ...n('a'), task_id: 'paid-order', outputs: ['old'], status: 'succeeded' };
  const next = c.duplicateNode({ nodes: [original], edges: [] }, 'a', 'copy');
  assert.equal(next.nodes[1].id, 'copy'); assert.equal(next.nodes[1].task_id, undefined);
  assert.equal(next.nodes[1].outputs, undefined); assert.equal(next.nodes[1].status, undefined);
  assert.equal(next.edges.length, 0);
});
test('connection rejects cycles, self-loop, duplicates and wrong port type', () => {
  const registry = [{ type: 'script', inputs: [{ id: 'in', type: 'text', multiple: false }], outputs: [{ id: 'out', type: 'text' }] }];
  assert.match(c.connectionError(graph, e('ca', 'c', 'a'), registry), /循环/);
  assert.match(c.connectionError(graph, e('aa', 'a', 'a'), registry), /自身/);
  assert.match(c.connectionError(graph, e('ab2', 'a', 'b'), registry), /重复/);
  const bad = [{ ...registry[0], inputs: [{ id: 'in', type: 'image', multiple: false }] }];
  assert.match(c.connectionError({ ...graph, edges: [] }, e('ab', 'a', 'b'), bad), /类型/);
});
test('undo and redo restore exact structure and clear future after a new edit', () => {
  const h = c.recordChange({ past: [], present: graph, future: [] }, c.removeNode(graph, 'b'));
  const back = c.undo(h); assert.equal(back.present.nodes.length, 3);
  assert.equal(c.redo(back).present.nodes.length, 2);
  assert.equal(c.recordChange(back, c.removeNode(graph, 'a')).future.length, 0);
});
test('invalid import is rejected atomically and strict limits apply', () => {
  assert.throws(() => c.parseGraphImport(JSON.stringify({ schema_version: 99, ...graph })), /版本/);
  assert.throws(() => c.parseGraphImport(JSON.stringify({ schema_version: 1, nodes: Array.from({ length: 101 }, (_, i) => n(String(i))), edges: [] })), /100/);
  assert.throws(() => c.parseGraphImport('{bad'), /JSON/);
  assert.equal(graph.nodes.length, 3);
});
