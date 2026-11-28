import { useEffect, useRef, useState } from 'react';
import { readSkyMotion } from '../state/skyMotion';
import { createPortal } from 'react-dom';
import type { StarfieldOptions } from '../effects/starfield/simulation';
import '../effects/starfield/starfield.css';

export type AntigravityParticlesConfig = StarfieldOptions;
const EMPTY_CONFIG: StarfieldOptions = {};

/** Full-viewport background. The rendering core also works without React. */
export function NightSkyBackground({ config = EMPTY_CONFIG }: { config?: StarfieldOptions }) {
  const [motion, setMotion] = useState<StarfieldOptions['motion']>(readSkyMotion);
  useEffect(() => {
    const update = () => setMotion(readSkyMotion());
    window.addEventListener('frameforge:sky-motion', update);
    return () => window.removeEventListener('frameforge:sky-motion', update);
  }, []);
  const hostRef = useRef<HTMLDivElement>(null);
  const { starCount, radius, followSeconds, gravity, brightness, seed, parallax, driftSpeed } = config;
  useEffect(() => {
    let stopped = false;
    let dispose: (() => void) | undefined;
    void import('../effects/starfield/renderer').then(({ mountStarfield }) => {
      if (stopped || !hostRef.current) return;
      const controller = mountStarfield(hostRef.current, { starCount, radius, followSeconds, gravity, brightness, seed, parallax, driftSpeed, motion: config.motion ?? motion });
      dispose = controller.dispose;
    }).catch(error => console.error('[Starfield] Could not start background.', error));
    return () => { stopped = true; dispose?.(); };
  }, [starCount, radius, followSeconds, gravity, brightness, seed, parallax, driftSpeed, motion, config.motion]);
  return createPortal(<div ref={hostRef} className="frameforge-starfield" aria-hidden="true" />, document.body);
}

/** Kept as an alias for existing imports. */
export const AntigravityParticles = NightSkyBackground;
