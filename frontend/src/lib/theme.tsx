import { createContext, useContext, type ReactNode } from 'react';

import type { Theme } from '@/design/emotions';
import { cn } from '@/lib/cn';

import { useUiStore } from './store';

const ScopeContext = createContext<Theme | null>(null);

/** Active theme: the nearest <ThemeScope>, else the app theme. Use for colors computed in JS. */
export function useTheme(): Theme {
  const scoped = useContext(ScopeContext);
  const app = useUiStore((s) => s.theme);
  return scoped ?? app;
}

/** Re-themes a subtree (CSS variables are scoped to `.dark` / `.light`), e.g. the /dev/ui gallery. */
export function ThemeScope({
  theme,
  children,
  className,
}: {
  theme: Theme;
  children: ReactNode;
  className?: string;
}) {
  return (
    <ScopeContext.Provider value={theme}>
      <div className={cn(theme, 'bg-base text-ink', className)} data-theme-scope={theme}>
        {children}
      </div>
    </ScopeContext.Provider>
  );
}
