export type SkyMotion = 'system' | 'on' | 'off';
let memory: SkyMotion = 'system';
export function readSkyMotion(): SkyMotion {
  try {
    const value = localStorage.getItem('frameforge:sky-motion');
    if (value === 'system' || value === 'on' || value === 'off') memory = value;
  } catch { /* A disabled preference store must not crash the home or workspace. */ }
  return memory;
}
export function writeSkyMotion(value: SkyMotion): boolean {
  memory = value;
  let saved = true;
  try { localStorage.setItem('frameforge:sky-motion', value); } catch { saved = false; }
  window.dispatchEvent(new Event('frameforge:sky-motion'));
  return saved;
}
