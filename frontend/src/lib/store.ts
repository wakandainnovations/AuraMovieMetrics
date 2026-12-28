import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

import type { Theme } from '@/design/emotions';

export type MotionPref = 'system' | 'reduced';

/** App-wide UI state, persisted to localStorage (`amm-ui`). */
interface UiState {
  theme: Theme;
  motion: MotionPref;
  navCollapsed: boolean;
  commandOpen: boolean;
  analyzeOpen: boolean;
  shortcutsOpen: boolean;
  /** The phone menu (below the `md` width the side navigation is a sheet). */
  menuOpen: boolean;
  /** The Library set-up reminder was hidden. */
  setupHidden: boolean;
  /** The Outlook tab's audience: a persona id, `general` (no persona), or null = the film's own
   * language (until the user picks one). */
  audience: string | null;
  setAudience: (id: string | null) => void;
  setTheme: (t: Theme) => void;
  toggleTheme: () => void;
  setMotion: (m: MotionPref) => void;
  toggleNav: () => void;
  setCommandOpen: (open: boolean) => void;
  setAnalyzeOpen: (open: boolean) => void;
  setShortcutsOpen: (open: boolean) => void;
  setMenuOpen: (open: boolean) => void;
  hideSetup: () => void;
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      theme: 'dark',
      motion: 'system',
      navCollapsed: false,
      commandOpen: false,
      analyzeOpen: false,
      shortcutsOpen: false,
      menuOpen: false,
      setupHidden: false,
      audience: null,
      setAudience: (audience) => set({ audience }),
      setTheme: (theme) => set({ theme }),
      toggleTheme: () => set((s) => ({ theme: s.theme === 'dark' ? 'light' : 'dark' })),
      setMotion: (motion) => set({ motion }),
      toggleNav: () => set((s) => ({ navCollapsed: !s.navCollapsed })),
      setCommandOpen: (commandOpen) => set({ commandOpen }),
      setAnalyzeOpen: (analyzeOpen) => set({ analyzeOpen }),
      setShortcutsOpen: (shortcutsOpen) => set({ shortcutsOpen }),
      setMenuOpen: (menuOpen) => set({ menuOpen }),
      hideSetup: () => set({ setupHidden: true }),
    }),
    {
      name: 'amm-ui',
      partialize: ({ theme, motion, navCollapsed, audience, setupHidden }) => ({
        theme,
        motion,
        navCollapsed,
        audience,
        setupHidden,
      }),
    },
  ),
);

/** Mirror theme + motion preference onto <html> (index.html applies the theme pre-paint). */
export function useApplyUiPrefs(): void {
  const theme = useUiStore((s) => s.theme);
  const motion = useUiStore((s) => s.motion);
  useEffect(() => {
    const el = document.documentElement;
    el.classList.toggle('dark', theme === 'dark');
    el.classList.toggle('light', theme === 'light');
    if (motion === 'reduced') el.dataset.motion = 'reduced';
    else delete el.dataset.motion;
  }, [theme, motion]);
}

/** True when the OS or the in-app preference asks for reduced motion. */
export function useReducedMotion(): boolean {
  const pref = useUiStore((s) => s.motion);
  const [os, setOs] = useState(
    () =>
      typeof window !== 'undefined' &&
      !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches,
  );
  useEffect(() => {
    const mq = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    if (!mq) return;
    const on = () => setOs(mq.matches);
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return pref === 'reduced' || os;
}
