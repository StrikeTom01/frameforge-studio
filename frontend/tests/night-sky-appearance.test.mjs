import { test } from 'node:test';
import assert from 'node:assert/strict';
import { selectFlareStars, flareAngle } from '../src/effects/starfield/appearance.ts';
import { NightSkySimulation } from '../src/effects/starfield/simulation.ts';

test('flares are deterministic, sparse, bounded and restricted to the brightest seeds', () => {
  for (const count of [100, 470, 1050, 4000]) {
    const sim = new NightSkySimulation({ starCount: count });
    const seeds = Float32Array.from({ length: count }, (_, i) => sim.project(i).seed);
    const indices = selectFlareStars(seeds);
    assert.deepEqual(indices, selectFlareStars(seeds));
    assert.ok(indices.size <= Math.floor(count * 0.006));
    assert.ok(indices.size <= 8);
    const selected = Array.from(indices, i => seeds[i]);
    const unselected = Array.from(seeds).filter((_, i) => !indices.has(i));
    if (selected.length) assert.ok(Math.min(...selected) >= Math.max(...unselected));
  }
});

test('star flares have restrained, varied angles rather than identical cross stamps', () => {
  const angles = [0.994, 0.995, 0.997, 0.999].map(flareAngle);
  assert.ok(angles.every(angle => Math.abs(angle) <= 0.24));
  assert.ok(new Set(angles).size > 1);
});
