import { test } from 'node:test';
import assert from 'node:assert/strict';
import { NightSkySimulation } from '../src/effects/starfield/simulation.ts';

test('the sky covers all screen quadrants, with no central cluster', () => {
  const sim = new NightSkySimulation();
  const quadrants = [0, 0, 0, 0]; let center = 0, nearEdge = 0;
  for (let i = 0; i < sim.count; i++) {
    const { x, y } = sim.project(i);
    quadrants[(x > 0.5 ? 1 : 0) + (y > 0.5 ? 2 : 0)]++;
    if (x > 0.25 && x < 0.75 && y > 0.25 && y < 0.75) center++;
    if (x < 0.1 || x > 0.9 || y < 0.1 || y > 0.9) nearEdge++;
  }
  assert.ok(quadrants.every(n => n > sim.count * 0.2 && n < sim.count * 0.3), JSON.stringify(quadrants));
  assert.ok(center < sim.count * 0.3 && center > sim.count * 0.2);
  assert.ok(nearEdge > sim.count * 0.3);
});

test('stationary pointer retains slow coherent sky motion without swarm movement', () => {
  const sim = new NightSkySimulation(); const initial = Array.from({ length: sim.count }, (_, i) => sim.project(i));
  for (let i = 0; i < 180; i++) sim.advance(1 / 60);
  for (let i = 0; i < sim.count; i++) {
    const p = sim.project(i); const dx = (p.x - initial[i].x + 1) % 1;
    assert.ok(dx > 0.0004 && dx < 0.0011, `unexpected drift ${dx}`);
  }
});

test('pointer parallax is bounded, gradual and stronger on near stars', () => {
  const sim = new NightSkySimulation();
  sim.setTarget(1000, -1000); sim.advance(1 / 60);
  assert.ok(sim.center.x > 0 && sim.center.x < 0.02);
  for (let i = 0; i < 180; i++) sim.advance(1 / 60);
  assert.ok(Math.abs(sim.center.x - 1) < 0.001);
  assert.ok(Math.abs(sim.center.y + 1) < 0.001);
  for (let i = 0; i < sim.count; i++) {
    const k = i * 5; const p = sim.project(i);
    const expectedX = (sim.stars[k] + sim.time * sim.driftSpeed * (0.65 + p.depth * 0.35) + sim.center.x * sim.parallax * p.depth) % 1;
    assert.ok(Math.abs(p.x - expectedX) < 1e-10);
    assert.ok(sim.parallax * p.depth <= 0.035);
  }
});

test('30/60/120Hz and seed produce repeatable sky positions', () => {
  const run = hz => {
    const sim = new NightSkySimulation({ seed: 42 }); sim.setTarget(0.8, -0.6);
    for (let i = 0; i < hz * 10; i++) sim.advance(1 / hz);
    return Array.from({ length: sim.count }, (_, i) => sim.project(i));
  };
  assert.deepEqual(run(30), run(60)); assert.deepEqual(run(60), run(120));
});

test('sky remains distributed after ten minutes; no collapse or out-of-view accumulation', () => {
  const sim = new NightSkySimulation();
  for (let i = 0; i < 60 * 600; i++) sim.advance(1 / 60);
  const quadrants = [0, 0, 0, 0];
  for (let i = 0; i < sim.count; i++) {
    const p = sim.project(i);
    assert.ok(p.x >= 0 && p.x < 1 && p.y >= 0 && p.y < 1);
    quadrants[(p.x > 0.5 ? 1 : 0) + (p.y > 0.5 ? 2 : 0)]++;
  }
  assert.ok(quadrants.every(n => n > sim.count * 0.18));
});

test('invalid events and suspended tabs cannot destabilize the sky', () => {
  const sim = new NightSkySimulation();
  sim.setTarget(NaN, Infinity); sim.advance(NaN); sim.advance(-10); sim.advance(500);
  assert.equal(sim.target.x, 0); assert.ok(sim.time < 0.101);
  assert.ok(Number.isFinite(sim.project(0).x));
});
