import * as THREE from 'three';
import { DEFAULT_NIGHT_SKY, NightSkySimulation, type StarfieldOptions } from './simulation';
import { flareAngle, selectFlareStars } from './appearance';

type Backend = { canvas: HTMLCanvasElement; resize: (w: number, h: number, dpr: number) => void;
  draw: () => void; dispose: () => void; kind: 'webgl' | 'canvas' };
export type StarfieldController = { dispose: () => void; snapshot: () => object };

const VERTEX = /* glsl */ `
  attribute float aSeed; attribute float aSize; attribute float aAlpha; attribute vec3 aColor; attribute float aFlare;
  uniform float uTime; uniform float uPixelRatio; uniform float uBrightness;
  varying vec3 vColor; varying float vAlpha; varying float vFlare; varying float vAngle;
  void main() {
    vColor = aColor;
    vFlare = aFlare;
    vAngle = (fract(aSeed * 137.5) - 0.5) * 0.48;
    float amplitude = aSeed > 0.985 ? 0.12 : 0.025;
    float pulse = 1.0 - amplitude + amplitude * sin(uTime * (0.35 + aSeed * 0.2) + aSeed * 110.0);
    vAlpha = aAlpha * pulse * uBrightness;
    gl_PointSize = max(1.0, aSize * uPixelRatio);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;
const FRAGMENT = /* glsl */ `
  varying vec3 vColor; varying float vAlpha; varying float vFlare; varying float vAngle;
  void main() {
    vec2 p = gl_PointCoord * 2.0 - 1.0;
    float r = length(p);
    if (r > 1.0) discard;
    float profile = 1.0 - smoothstep(0.1, 1.0, r);
    if (vFlare > 0.5) {
      float c = cos(vAngle), s = sin(vAngle);
      vec2 q = vec2(c*p.x-s*p.y, s*p.x+c*p.y);
      float core = exp(-r*r / 0.0064);
      float halo = exp(-r*r / 0.055) * 0.065;
      float vertical = exp(-abs(q.x) * 155.0) * exp(-abs(q.y) * 4.5);
      float horizontal = exp(-abs(q.y) * 155.0) * exp(-abs(q.x) * 5.7);
      profile = core + halo + (vertical + horizontal) * 0.3;
    }
    gl_FragColor = vec4(vColor, profile * vAlpha);
    #include <colorspace_fragment>
  }
`;

/** A full-viewport sky, with one active renderer and a common motion model. */
export function mountStarfield(host: HTMLElement, options: StarfieldOptions = {}): StarfieldController {
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const motionStopped = () => options.motion === 'off' || (options.motion !== 'on' && reducedMotion.matches);
  const mobile = window.matchMedia('(max-width: 720px)').matches;
  const simulation = new NightSkySimulation({ ...options,
    starCount: Math.min(options.starCount ?? DEFAULT_NIGHT_SKY.starCount, mobile ? 470 : 4000) });
  const brightness = Math.min(1.6, Math.max(0.2, options.brightness ?? DEFAULT_NIGHT_SKY.brightness));
  const count = simulation.count;
  const positions = new Float32Array(count * 3), seeds = new Float32Array(count);
  const sizes = new Float32Array(count), alphas = new Float32Array(count), colors = new Float32Array(count * 3);
  const palette = ['#d5deeb', '#b4c7df', '#ebe3d7'];
  const colorIndex = new Uint8Array(count);
  const flares = new Float32Array(count);
  let width = 1, height = 1, aspect = 1;
  let frame = 0, frames = 0, last = 0, frameMs = 0, sampleStart = 0, samples = 0;
  let disposed = false;
  let backend: Backend;

  for (let i = 0; i < count; i++) {
    const star = simulation.project(i);
    seeds[i] = star.seed;
    // Most stars stay pinpoints; diffraction is restricted to a separate, sparse selection.
    const rank = star.seed;
    sizes[i] = rank > 0.99 ? 3.7 : rank > 0.90 ? 2.6 : 1.45 + rank * 0.8;
    alphas[i] = rank > 0.99 ? 0.92 : rank > 0.9 ? 0.73 : 0.35 + rank * 0.35;
    colorIndex[i] = star.colorSeed > 0.985 ? 2 : star.colorSeed > 0.76 ? 1 : 0;
    new THREE.Color(palette[colorIndex[i]]).toArray(colors, i * 3);
  }
  const flareStars = selectFlareStars(seeds);
  for (const index of flareStars) {
    flares[index] = 1;
    sizes[index] = 24 + (seeds[index] * 39 % 1) * 8;
  }
  const syncPositions = () => {
    for (let i = 0; i < count; i++) {
      const star = simulation.project(i);
      positions[i * 3] = (star.x * 2 - 1) * aspect;
      positions[i * 3 + 1] = 1 - star.y * 2;
      positions[i * 3 + 2] = 0;
    }
  };

  const createWebGL = (): Backend => {
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: false, powerPreference: 'default' });
    const geometry = new THREE.BufferGeometry();
    const material = new THREE.ShaderMaterial({ uniforms: {
      uTime: { value: 0 }, uPixelRatio: { value: 1 }, uBrightness: { value: brightness },
    }, vertexShader: VERTEX, fragmentShader: FRAGMENT, transparent: true, depthWrite: false, depthTest: false });
    try {
      renderer.setClearColor(0x000000, 0);
      const scene = new THREE.Scene();
      const camera = new THREE.OrthographicCamera(-aspect, aspect, 1, -1, 0.1, 10); camera.position.z = 3;
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3).setUsage(THREE.DynamicDrawUsage));
      geometry.setAttribute('aSeed', new THREE.BufferAttribute(seeds, 1));
      geometry.setAttribute('aSize', new THREE.BufferAttribute(sizes, 1));
      geometry.setAttribute('aAlpha', new THREE.BufferAttribute(alphas, 1));
      geometry.setAttribute('aColor', new THREE.BufferAttribute(colors, 3));
      geometry.setAttribute('aFlare', new THREE.BufferAttribute(flares, 1));
      const points = new THREE.Points(geometry, material); points.frustumCulled = false; scene.add(points);
      let shaderError = false;
      renderer.debug.onShaderError = () => { shaderError = true; };
      renderer.compile(scene, camera);
      if (shaderError) throw new Error('Night-sky shader compilation failed');
      return {
        kind: 'webgl', canvas: renderer.domElement,
        resize(w, h, dpr) {
          renderer.setPixelRatio(dpr); renderer.setSize(w, h, false);
          camera.left = -w / h; camera.right = w / h; camera.updateProjectionMatrix();
          material.uniforms.uPixelRatio.value = dpr;
        },
        draw() {
          geometry.attributes.position.needsUpdate = true;
          material.uniforms.uTime.value = simulation.time;
          renderer.render(scene, camera);
        },
        dispose() { geometry.dispose(); material.dispose(); renderer.dispose(); renderer.domElement.remove(); },
      };
    } catch (error) {
      geometry.dispose(); material.dispose(); renderer.dispose(); throw error;
    }
  };

  const createCanvas = (): Backend => {
    const canvas = document.createElement('canvas'); const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('A canvas context is required for the night sky');
    return {
      kind: 'canvas', canvas,
      resize(w, h, dpr) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); },
      draw() {
        ctx.clearRect(0, 0, width, height);
        for (let i = 0; i < count; i++) {
          const x = width / 2 + positions[i * 3] * height / 2;
          const y = height / 2 - positions[i * 3 + 1] * height / 2;
          const amplitude = seeds[i] > 0.985 ? 0.12 : 0.025;
          const pulse = 1 - amplitude + amplitude * Math.sin(simulation.time * (0.35 + seeds[i] * 0.2) + seeds[i] * 110);
          ctx.globalAlpha = Math.min(1, alphas[i] * pulse * brightness);
          ctx.fillStyle = palette[colorIndex[i]];
          if (flares[i]) {
            ctx.save(); ctx.translate(x, y); ctx.rotate(flareAngle(seeds[i]));
            const length = sizes[i] * 0.5;
            const arm = (vertical: boolean) => {
              const extent = length * (vertical ? 1 : 0.8);
              const gradient = ctx.createLinearGradient(vertical ? 0 : -extent, vertical ? -extent : 0, vertical ? 0 : extent, vertical ? extent : 0);
              gradient.addColorStop(0, 'rgba(213,222,235,0)');
              gradient.addColorStop(0.45, 'rgba(213,222,235,0.25)');
              gradient.addColorStop(0.5, 'rgba(235,242,255,0.75)');
              gradient.addColorStop(0.55, 'rgba(213,222,235,0.25)');
              gradient.addColorStop(1, 'rgba(213,222,235,0)');
              ctx.strokeStyle = gradient; ctx.lineWidth = 0.45;
              ctx.beginPath(); ctx.moveTo(vertical ? 0 : -extent, vertical ? -extent : 0);
              ctx.lineTo(vertical ? 0 : extent, vertical ? extent : 0); ctx.stroke();
            };
            arm(true); arm(false);
            const halo = ctx.createRadialGradient(0, 0, 0, 0, 0, 4);
            halo.addColorStop(0, 'rgba(213,222,235,0.28)'); halo.addColorStop(1, 'rgba(213,222,235,0)');
            ctx.fillStyle = halo; ctx.beginPath(); ctx.arc(0, 0, 4, 0, Math.PI*2); ctx.fill();
            ctx.fillStyle = palette[colorIndex[i]]; ctx.beginPath(); ctx.arc(0, 0, 0.85, 0, Math.PI*2); ctx.fill();
            ctx.restore();
          } else {
            ctx.beginPath(); ctx.arc(x, y, sizes[i] * 0.28, 0, Math.PI * 2); ctx.fill();
          }
        }
        ctx.globalAlpha = 1;
      }, dispose() { canvas.remove(); },
    };
  };
  const forcedCanvas = new URLSearchParams(window.location.search).get('starfieldRenderer') === 'canvas';
  try { backend = forcedCanvas ? createCanvas() : createWebGL(); }
  catch (error) { console.warn('[Starfield] Using Canvas compatibility renderer.', error); backend = createCanvas(); }
  host.appendChild(backend.canvas);
  const resize = () => {
    width = Math.max(1, host.clientWidth); height = Math.max(1, host.clientHeight); aspect = width / height;
    backend.resize(width, height, Math.min(window.devicePixelRatio || 1, mobile ? 1.5 : 2));
    syncPositions(); backend.draw(); host.dataset.renderer = backend.kind;
  };
  const observer = new ResizeObserver(resize); observer.observe(host);
  const move = (event: PointerEvent) => {
    if (event.pointerType === 'touch' || motionStopped()) return;
    const rect = host.getBoundingClientRect();
    simulation.setTarget((event.clientX - rect.left) / width * 2 - 1, (event.clientY - rect.top) / height * 2 - 1);
  };
  const leave = () => simulation.setTarget(0, 0);
  const visibility = () => { last = 0; sampleStart = 0; samples = 0; };
  const motionChange = () => { leave(); syncPositions(); backend.draw(); };
  const contextLost = (event: Event) => {
    event.preventDefault(); backend.dispose(); backend = createCanvas(); host.appendChild(backend.canvas); resize();
  };
  if (backend.kind === 'webgl') backend.canvas.addEventListener('webglcontextlost', contextLost, { once: true });
  window.addEventListener('pointermove', move, { passive: true });
  document.documentElement.addEventListener('pointerleave', leave);
  window.addEventListener('blur', leave); document.addEventListener('visibilitychange', visibility);
  reducedMotion.addEventListener('change', motionChange); resize();
  const animate = (now: number) => {
    if (disposed) return;
    frame = requestAnimationFrame(animate);
    if (document.hidden) { last = 0; return; }
    const delta = last ? Math.min((now - last) / 1000, 0.1) : 1 / 60; last = now;
    host.dataset.motion = motionStopped() ? 'paused' : 'running';
    if (motionStopped()) return;
    simulation.advance(delta); syncPositions(); backend.draw(); frames++; samples++;
    host.dataset.centerX = simulation.center.x.toFixed(4);
    host.dataset.centerY = simulation.center.y.toFixed(4);
    host.style.setProperty('--nebula-x', `${(simulation.center.x * 8).toFixed(2)}px`);
    host.style.setProperty('--nebula-y', `${(simulation.center.y * 5).toFixed(2)}px`);
    if (!sampleStart) sampleStart = now;
    if (now - sampleStart > 1000) {
      frameMs = (now - sampleStart) / samples;
      host.dataset.frames = String(frames); sampleStart = now; samples = 0;
    }
  };
  frame = requestAnimationFrame(animate);
  return {
    snapshot: () => ({ renderer: backend.kind, stars: count, frames, frameMs, reducedMotion: reducedMotion.matches,
      center: { ...simulation.center }, profile: 'night-sky', flareStars: flareStars.size }),
    dispose() {
      disposed = true; cancelAnimationFrame(frame); observer.disconnect(); backend.dispose();
      window.removeEventListener('pointermove', move); window.removeEventListener('blur', leave);
      document.documentElement.removeEventListener('pointerleave', leave);
      document.removeEventListener('visibilitychange', visibility); reducedMotion.removeEventListener('change', motionChange);
    },
  };
}
