/**
 * @fileoverview User-selectable color theme (`system` | `light` | `dark`),
 * persisted in localStorage and applied as `.theme-light` / `.theme-dark` on
 * `<html>` so CSS variables in `index.css` update immediately.
 */
import {useEffect, useState} from 'react';

export type ThemeMode = 'system' | 'light' | 'dark';

const STORAGE_KEY = 'team-bot-theme';
const ORDER: ThemeMode[] = ['system', 'light', 'dark'];
const listeners = new Set<(mode: ThemeMode) => void>();

/** Reads the saved preference, falling back to `system`. */
export function loadTheme(): ThemeMode {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw === 'light' || raw === 'dark' || raw === 'system') return raw;
  } catch {
    // Ignore storage access failures (e.g. private browsing).
  }
  return 'system';
}

/** Applies `mode` to the document root and updates meta theme-color. */
export function applyTheme(mode: ThemeMode): void {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  root.classList.toggle('theme-dark', mode === 'dark');
  root.classList.toggle('theme-light', mode === 'light');
}

/** Saves, applies and broadcasts a new theme mode. */
export function setThemeMode(mode: ThemeMode): void {
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // Ignore storage failures.
  }
  applyTheme(mode);
  for (const fn of listeners) fn(mode);
}

/** Cycles `system → light → dark → system`. */
export function cycleTheme(current: ThemeMode): ThemeMode {
  return ORDER[(ORDER.indexOf(current) + 1) % ORDER.length];
}

/** Human-readable Chinese label for a theme mode. */
export function themeLabel(mode: ThemeMode): string {
  if (mode === 'light') return '浅色外观';
  if (mode === 'dark') return '深色外观';
  return '跟随系统';
}

/** React hook staying in sync with the active theme preference. */
export function useTheme(): {mode: ThemeMode; setMode(m: ThemeMode): void; cycle(): void} {
  const [mode, setModeState] = useState<ThemeMode>(() => loadTheme());
  useEffect(() => {
    const onChange = (next: ThemeMode) => setModeState(next);
    listeners.add(onChange);
    return () => {
      listeners.delete(onChange);
    };
  }, []);
  return {
    mode,
    setMode: setThemeMode,
    cycle: () => setThemeMode(cycleTheme(mode)),
  };
}
