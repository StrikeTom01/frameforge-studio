/** A bounded number of diffraction stars. Rank by seed; never make every point flare. */
export function selectFlareStars(seeds: Float32Array): Set<number> {
  const count = Math.min(8, Math.floor(seeds.length * 0.006));
  return new Set(Array.from(seeds, (seed, index) => ({ seed, index }))
    .sort((a, b) => b.seed - a.seed).slice(0, count).map(item => item.index));
}

export function flareAngle(seed: number) {
  return (seed * 137.5 % 1 - 0.5) * 0.48;
}
