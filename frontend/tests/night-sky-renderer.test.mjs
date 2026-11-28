import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const ts = require('typescript');

// Exercise the real Canvas renderer with a minimal DOM and Three.Color test adapter.
// This validates integration/lifecycle, not aesthetics or GPU shader compilation.
const rendererSource = await readFile(new URL('../src/effects/starfield/renderer.ts', import.meta.url), 'utf8');
const modelSource = await readFile(new URL('../src/effects/starfield/simulation.ts', import.meta.url), 'utf8');
const appearanceSource = await readFile(new URL('../src/effects/starfield/appearance.ts', import.meta.url), 'utf8');
const transpile = source => ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
const modelModule = { exports: {} };
new Function('exports', 'require', 'module', transpile(modelSource))(modelModule.exports, require, modelModule);
const appearanceModule = { exports: {} };
new Function('exports', 'require', 'module', transpile(appearanceSource))(appearanceModule.exports, require, appearanceModule);
const rendererModule = { exports: {} };
class Color { constructor(color) { this.color = color; } toArray(buffer, offset) { buffer.set([0.8, 0.85, 0.9], offset); } }
new Function('exports', 'require', 'module', transpile(rendererSource))(rendererModule.exports,
  name => name === 'three' ? { Color } : name === './simulation' ? modelModule.exports : name === './appearance' ? appearanceModule.exports : require(name), rendererModule);

function environment({ reduced = false } = {}) {
  const original = new Map();
  const install = (key, value) => { original.set(key, Object.getOwnPropertyDescriptor(globalThis, key)); Object.defineProperty(globalThis, key, { configurable: true, writable: true, value }); };
  const events = new Map(), docEvents = new Map();
  let rafId = 0, callback, pointCount = 0, strokeCount = 0;
  const gradient = { addColorStop() {} };
  const canvas = {
    width: 0, height: 0,
    getContext() { return { setTransform() {}, clearRect() {}, beginPath() {}, arc() { pointCount++; }, fill() {}, globalAlpha: 1,
      save() {}, restore() {}, translate() {}, rotate() {}, createLinearGradient: () => gradient, createRadialGradient: () => gradient,
      moveTo() {}, lineTo() {}, stroke() { strokeCount++; } }; },
    remove() { host.children = host.children.filter(c => c !== canvas); },
  };
  const host = { clientWidth: 1440, clientHeight: 900, dataset: {}, children: [],
    style: { setProperty() {} },
    appendChild(c) { this.children.push(c); }, getBoundingClientRect: () => ({ left: 0, top: 0, right: 1440, bottom: 900 }) };
  const motion = { matches: reduced, addEventListener() {}, removeEventListener() {} };
  install('window', { devicePixelRatio: 1, location: { search: '?starfieldRenderer=canvas' },
    matchMedia: q => q.includes('reduced-motion') ? motion : { matches: false },
    addEventListener(name, fn) { events.set(name, fn); }, removeEventListener(name) { events.delete(name); } });
  install('document', { hidden: false, createElement: () => canvas,
    addEventListener(name, fn) { docEvents.set(name, fn); }, removeEventListener(name) { docEvents.delete(name); },
    documentElement: { addEventListener() {}, removeEventListener() {} } });
  install('ResizeObserver', class { observe() {} disconnect() {} });
  install('requestAnimationFrame', fn => { callback = fn; return ++rafId; });
  install('cancelAnimationFrame', () => { callback = undefined; });
  return { host, events, tick: time => callback?.(time), points: () => pointCount, strokes: () => strokeCount,
    restore() { for (const [key, descriptor] of original) { if (descriptor) Object.defineProperty(globalThis, key, descriptor); else delete globalThis[key]; } } };
}

test('compatibility renderer draws once, follows pointer and removes all resources', () => {
  const env = environment();
  try {
    const controller = rendererModule.exports.mountStarfield(env.host, { starCount: 300 });
    assert.equal(env.host.children.length, 1);
    assert.equal(env.host.dataset.renderer, 'canvas');
    assert.ok(env.points() >= 300);
    env.events.get('pointermove')({ pointerType: 'mouse', clientX: 1400, clientY: 90 });
    for (let i = 1; i <= 180; i++) env.tick(i * 1000 / 60);
    const state = controller.snapshot();
    assert.ok(state.center.x > 0.9 && state.center.y < -0.79);
    assert.ok(state.frames >= 179);
    controller.dispose();
    assert.equal(env.host.children.length, 0);
    assert.equal(env.events.size, 0);
  } finally { env.restore(); }
});

test('only the selected bright stars receive diffraction arms in the fallback renderer', () => {
  const env = environment();
  try {
    const controller = rendererModule.exports.mountStarfield(env.host, { starCount: 1000 });
    assert.equal(controller.snapshot().flareStars, 6);
    // Each selected star draws two arms; there is just one initial frame.
    assert.equal(env.strokes(), 12);
    controller.dispose();
  } finally { env.restore(); }
});

test('reduced motion draws a static sky and ignores pointer movement', () => {
  const env = environment({ reduced: true });
  try {
    const controller = rendererModule.exports.mountStarfield(env.host, { starCount: 300 });
    const initial = env.points();
    env.events.get('pointermove')({ pointerType: 'mouse', clientX: 1400, clientY: 90 });
    for (let i = 1; i <= 60; i++) env.tick(i * 1000 / 60);
    assert.equal(env.points(), initial);
    assert.equal(controller.snapshot().center.x, 0);
    controller.dispose();
  } finally { env.restore(); }
});
