import { useLayoutEffect, useState } from 'react';

export type ThemeChoice = 'auto' | 'dark' | 'light' | 'bright';
type Scope = 'home' | 'workspace';
const choices = new Set(['auto', 'dark', 'light', 'bright']);
const read = (scope: Scope): ThemeChoice => {
  try { const value = localStorage.getItem(`frameforge:theme:${scope}`); return choices.has(value || '') ? value as ThemeChoice : 'auto'; }
  catch { return 'auto'; }
};

/** The landing page and production workspace keep independent appearance preferences. */
export function useAppearance(scope: Scope) {
  const [preferences, setPreferences] = useState(() => ({ home: read('home'), workspace: read('workspace') }));
  const choice = preferences[scope];
  const theme = choice === 'auto' ? scope === 'home' ? 'dark' : 'light' : choice;
  useLayoutEffect(() => {
    document.documentElement.dataset.uiTheme = theme;
    document.documentElement.dataset.surface = theme === 'dark' ? 'dark' : 'light';
  }, [theme]);
  useLayoutEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === null || event.key?.startsWith('frameforge:theme:')) setPreferences({ home: read('home'), workspace: read('workspace') });
    };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, []);
  const select = (value: ThemeChoice) => {
    if (!choices.has(value)) return;
    setPreferences(previous => ({ ...previous, [scope]: value }));
    try { localStorage.setItem(`frameforge:theme:${scope}`, value); } catch { /* Theme still works in memory. */ }
  };
  return { theme, choice, select };
}
