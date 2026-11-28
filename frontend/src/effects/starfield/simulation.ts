/** Deterministic central-gravity approximation. No DOM, React or renderer dependency. */
export type StarfieldOptions = {
  motion?: 'system' | 'on' | 'off';
  starCount?: number;
  radius?: number;
  followSeconds?: number;
  gravity?: number;
  brightness?: number;
  seed?: number;
  parallax?: number;
  driftSpeed?: number;
};

export const DEFAULT_STARFIELD = {
  starCount: 2200, radius: 0.78, followSeconds: 0.7,
  gravity: 0.032, brightness: 1.18, seed: 7319,
} as const;

export class StarfieldSimulation {
  readonly count: number;
  readonly radius: number;
  readonly positions: Float32Array;
  readonly velocities: Float32Array;
  readonly radii: Float32Array;
  readonly seeds: Float32Array;
  readonly center = { x: 0, y: 0, vx: 0, vy: 0 };
  readonly target = { x: 0, y: 0 };
  readonly gravity: number;
  readonly followSeconds: number;
  time = 0;
  private accumulator = 0;

  constructor(options: StarfieldOptions = {}) {
    this.count = Math.round(Math.min(6000, Math.max(100, options.starCount ?? DEFAULT_STARFIELD.starCount)));
    this.radius = Math.min(1.4, Math.max(0.25, options.radius ?? DEFAULT_STARFIELD.radius));
    this.gravity = Math.min(0.15, Math.max(0.001, options.gravity ?? DEFAULT_STARFIELD.gravity));
    this.followSeconds = Math.min(3, Math.max(0.15, options.followSeconds ?? DEFAULT_STARFIELD.followSeconds));
    this.positions = new Float32Array(this.count * 3);
    this.velocities = new Float32Array(this.count * 3);
    this.radii = new Float32Array(this.count);
    this.seeds = new Float32Array(this.count);
    let seed = (options.seed ?? DEFAULT_STARFIELD.seed) >>> 0;
    const random = () => {
      seed += 0x6D2B79F5;
      let t = seed;
      t = Math.imul(t ^ t >>> 15, t | 1);
      t ^= t + Math.imul(t ^ t >>> 7, t | 61);
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
    for (let i = 0; i < this.count; i++) {
      const z = random() * 2 - 1;
      const theta = random() * Math.PI * 2;
      const radial = Math.sqrt(1 - z * z);
      const r = this.radius * (0.16 + 0.84 * Math.pow(random(), 0.52));
      const x = radial * Math.cos(theta), y = radial * Math.sin(theta);
      this.positions.set([x * r, y * r, z * r], i * 3);
      // Random orbital planes avoid flattening the sphere into one disc.
      const ax = random() * 2 - 1, ay = random() * 2 - 1, az = random() * 2 - 1;
      let tx = y * az - z * ay, ty = z * ax - x * az, tz = x * ay - y * ax;
      const length = Math.hypot(tx, ty, tz);
      if (length < 1e-5) { tx = -y; ty = x; tz = 0.01; }
      const speed = Math.sqrt(this.gravity * r * r / Math.pow(r * r + 0.018, 1.5));
      const scale = speed / Math.hypot(tx, ty, tz);
      this.velocities.set([tx * scale, ty * scale, tz * scale], i * 3);
      this.radii[i] = r;
      this.seeds[i] = random();
    }
  }

  setTarget(x: number, y: number) {
    if (Number.isFinite(x) && Number.isFinite(y)) {
      this.target.x = x;
      this.target.y = y;
    }
  }

  advance(seconds: number) {
    if (!Number.isFinite(seconds) || seconds <= 0) return;
    // Catch-up is bounded when a hidden tab resumes. Simulation is independent of FPS.
    this.accumulator += Math.min(seconds, 0.1);
    const dt = 1 / 120;
    while (this.accumulator >= dt) {
      this.step(dt);
      this.accumulator -= dt;
    }
  }

  private step(dt: number) {
    this.time += dt;
    const omega = 4 / this.followSeconds;
    const spring = (position: number, velocity: number, target: number) =>
      velocity + ((target - position) * omega * omega - 2 * omega * velocity) * dt;
    this.center.vx = spring(this.center.x, this.center.vx, this.target.x);
    this.center.vy = spring(this.center.y, this.center.vy, this.target.y);
    this.center.x += this.center.vx * dt;
    this.center.y += this.center.vy * dt;
    for (let i = 0; i < this.count; i++) {
      const k = i * 3;
      const x = this.positions[k], y = this.positions[k + 1], z = this.positions[k + 2];
      const r = Math.max(0.001, Math.hypot(x, y, z));
      const radialV = (x * this.velocities[k] + y * this.velocities[k + 1] + z * this.velocities[k + 2]) / r;
      const force = -this.gravity / Math.pow(r * r + 0.018, 1.5);
      // A weak shell spring prevents long-run collapse while preserving individual orbits.
      const confinement = (-(r - this.radii[i]) * 0.9 - radialV * 0.22) / r;
      const coefficient = force + confinement;
      const flutter = Math.sin(this.time * 0.19 + this.seeds[i] * 30) * 0.0007;
      this.velocities[k] += (x * coefficient + flutter * y) * dt;
      this.velocities[k + 1] += (y * coefficient - flutter * x) * dt;
      this.velocities[k + 2] += z * coefficient * dt;
      this.positions[k] += this.velocities[k] * dt;
      this.positions[k + 1] += this.velocities[k + 1] * dt;
      this.positions[k + 2] += this.velocities[k + 2] * dt;
    }
  }

  /** Perspective projection shared by WebGL/Canvas; sphere stays round at any aspect ratio. */
  project(index: number) {
    const k = index * 3;
    const z = this.positions[k + 2];
    const depth = 3.4 / (3.4 - z);
    const follow = 1 + z * 0.1;
    return { x: this.positions[k] * depth + this.center.x * follow,
      y: this.positions[k + 1] * depth + this.center.y * follow, z, depth };
  }
}

/** Sky-dome view: a broad star distribution, never a visible spherical cluster.
 * Retains the legacy orbital model above for backwards compatibility and regression tests.
 */
export const DEFAULT_NIGHT_SKY = {
  starCount: 1050, followSeconds: 1.1, brightness: 0.95,
  parallax: 0.035, driftSpeed: 0.00032, seed: 7319,
} as const;

export class NightSkySimulation {
  readonly count: number;
  readonly stars: Float32Array;
  readonly center = { x: 0, y: 0, vx: 0, vy: 0 };
  readonly target = { x: 0, y: 0 };
  readonly followSeconds: number;
  readonly parallax: number;
  readonly driftSpeed: number;
  time = 0;
  private accumulator = 0;

  constructor(options: StarfieldOptions = {}) {
    this.count = Math.round(Math.min(4000, Math.max(100, options.starCount ?? DEFAULT_NIGHT_SKY.starCount)));
    this.followSeconds = Math.min(3, Math.max(0.2, options.followSeconds ?? DEFAULT_NIGHT_SKY.followSeconds));
    this.parallax = Math.min(0.07, Math.max(0, options.parallax ?? DEFAULT_NIGHT_SKY.parallax));
    this.driftSpeed = Math.min(0.002, Math.max(0, options.driftSpeed ?? DEFAULT_NIGHT_SKY.driftSpeed));
    this.stars = new Float32Array(this.count * 5);
    let state = (options.seed ?? DEFAULT_NIGHT_SKY.seed) >>> 0;
    const random = () => {
      state += 0x6D2B79F5;
      let t = state;
      t = Math.imul(t ^ t >>> 15, t | 1);
      t ^= t + Math.imul(t ^ t >>> 7, t | 61);
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
    for (let i = 0; i < this.count; i++) {
      // Independent samples over the complete sky; no central density peak or hard globe edge.
      this.stars.set([random(), random(), 0.2 + random() * 0.8, random(), random()], i * 5);
    }
  }

  setTarget(x: number, y: number) {
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    this.target.x = Math.max(-1, Math.min(1, x));
    this.target.y = Math.max(-1, Math.min(1, y));
  }

  advance(seconds: number) {
    if (!Number.isFinite(seconds) || seconds <= 0) return;
    this.accumulator += Math.min(seconds, 0.1);
    const dt = 1 / 120;
    while (this.accumulator >= dt) {
      this.accumulator -= dt;
      this.time += dt;
      const omega = 4 / this.followSeconds;
      this.center.vx += ((this.target.x - this.center.x) * omega ** 2 - 2 * omega * this.center.vx) * dt;
      this.center.vy += ((this.target.y - this.center.y) * omega ** 2 - 2 * omega * this.center.vy) * dt;
      this.center.x += this.center.vx * dt;
      this.center.y += this.center.vy * dt;
    }
  }

  project(index: number) {
    const k = index * 5;
    const depth = this.stars[k + 2];
    const speed = this.driftSpeed * (0.65 + depth * 0.35);
    const wrap = (value: number) => value - Math.floor(value);
    // Coherent sidereal drift; parallax changes view direction, not the stars' distribution.
    const x = wrap(this.stars[k] + this.time * speed + this.center.x * this.parallax * depth);
    const y = wrap(this.stars[k + 1] - this.time * speed * 0.19 + this.center.y * this.parallax * depth * 0.8);
    return { x, y, depth, seed: this.stars[k + 3], colorSeed: this.stars[k + 4] };
  }
}
