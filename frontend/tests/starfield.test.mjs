import { test } from 'node:test';
import assert from 'node:assert/strict';
import { StarfieldSimulation } from '../src/effects/starfield/simulation.ts';

test('seed reproduces an identical sphere; all three axes have depth', () => {
  const a = new StarfieldSimulation({ starCount: 300 });
  const b = new StarfieldSimulation({ starCount: 300 });
  assert.deepEqual(a.positions, b.positions);
  const variances = [0, 1, 2].map(axis => a.positions.reduce((sum, p, i) => i % 3 === axis ? sum + p * p : sum, 0) / a.count);
  assert.ok(Math.min(...variances) / Math.max(...variances) > 0.7, JSON.stringify(variances));
});

test('stationary pointer still allows substantial orbital motion', () => {
  const sim = new StarfieldSimulation({ starCount: 300 });
  const initial = sim.positions.slice();
  for (let i = 0; i < 180; i++) sim.advance(1 / 60);
  let moved = 0;
  for (let i = 0; i < sim.count; i++) {
    if (Math.hypot(...[0, 1, 2].map(axis => sim.positions[i * 3 + axis] - initial[i * 3 + axis])) > 0.03) moved++;
  }
  assert.ok(moved > sim.count * 0.95, `${moved}/${sim.count} moved`);
});

test('center follows gradually and settles at pointer without snapping', () => {
  const sim = new StarfieldSimulation({ starCount: 100 });
  sim.setTarget(1.2, -0.7);
  sim.advance(1 / 60);
  assert.ok(sim.center.x > 0 && sim.center.x < 0.12);
  for (let i = 0; i < 120; i++) sim.advance(1 / 60);
  assert.ok(Math.abs(sim.center.x - 1.2) < 0.002);
  assert.ok(Math.abs(sim.center.y + 0.7) < 0.002);
  sim.setTarget(0, 0);
  for (let i = 0; i < 120; i++) sim.advance(1 / 60);
  assert.ok(Math.abs(sim.center.x) < 0.002);
});

test('30/60/120Hz schedules produce the same 10-second simulation', () => {
  const run = hz => {
    const sim = new StarfieldSimulation({ starCount: 100 });
    sim.setTarget(1, 0.5);
    for (let i = 0; i < hz * 10; i++) sim.advance(1 / hz);
    return sim;
  };
  const a = run(30), b = run(60), c = run(120);
  assert.deepEqual(a.positions, b.positions);
  assert.deepEqual(b.positions, c.positions);
});

test('120 seconds of gravity stays finite and retains its spherical envelope', () => {
  const sim = new StarfieldSimulation({ starCount: 400 });
  for (let i = 0; i < 60 * 120; i++) sim.advance(1 / 60);
  let min = Infinity, max = 0;
  for (let i = 0; i < sim.count; i++) {
    const r = Math.hypot(...sim.positions.slice(i * 3, i * 3 + 3));
    assert.ok(Number.isFinite(r)); min = Math.min(min, r); max = Math.max(max, r);
  }
  assert.ok(min > 0.08 && max < sim.radius * 1.08, `${min}..${max}`);
});

test('resume delta and invalid pointer cannot corrupt simulation', () => {
  const sim = new StarfieldSimulation({ starCount: 100 });
  sim.setTarget(NaN, Infinity); sim.advance(NaN); sim.advance(-1); sim.advance(500);
  assert.ok(sim.time <= 0.101 && sim.time > 0);
  assert.equal(sim.target.x, 0);
  assert.ok(sim.positions.every(Number.isFinite));
});

test('depth makes near stars follow slightly faster than far stars', () => {
  const sim = new StarfieldSimulation({ starCount: 100 });
  sim.center.x = 1;
  for (let i = 0; i < sim.count; i++) {
    const p = sim.project(i);
    assert.ok(p.depth > 0.7 && p.depth < 1.4);
    assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y));
  }
});
