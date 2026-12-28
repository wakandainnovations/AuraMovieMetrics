import { Outlet, useNavigate } from '@tanstack/react-router';
import { useEffect, useRef } from 'react';

import { NAV_ITEMS } from '@/app/nav';
import { Toaster, TooltipProvider } from '@/components/ui';
import { AnalyzeDialog } from '@/features/library/analyze-dialog';
import { useApplyUiPrefs, useUiStore } from '@/lib/store';

import { CommandPalette } from './command-palette';
import { ShortcutsDialog } from './shortcuts-dialog';
import { MobileNav, SideNav } from './side-nav';
import { TopBar } from './top-bar';

const isTyping = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));

/** Global keyboard map: ⌘K, ⌘B, ?, N, and "G then X" navigation. */
function useGlobalShortcuts() {
  const navigate = useNavigate();
  const pendingG = useRef<number | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const ui = useUiStore.getState();
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        ui.setCommandOpen(!ui.commandOpen);
        return;
      }
      if (mod && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        ui.toggleNav();
        return;
      }
      if (mod || e.altKey || isTyping(e.target) || document.querySelector('[role="dialog"]'))
        return;
      if (pendingG.current !== null) {
        window.clearTimeout(pendingG.current);
        pendingG.current = null;
        const item = NAV_ITEMS.find((n) => n.goKey === e.key.toLowerCase());
        if (item) {
          e.preventDefault();
          void navigate({ to: item.to });
        }
        return;
      }
      if (e.key === 'g') {
        pendingG.current = window.setTimeout(() => (pendingG.current = null), 1200);
      } else if (e.key === '?') {
        ui.setShortcutsOpen(true);
      } else if (e.key === 'n') {
        e.preventDefault();
        ui.setAnalyzeOpen(true);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [navigate]);
}

export function AppShell() {
  useApplyUiPrefs();
  useGlobalShortcuts();
  return (
    <TooltipProvider delayDuration={300}>
      <a
        href="#main"
        className="sr-only z-tooltip rounded-lg bg-accent px-4 py-2 text-accent-ink focus:not-sr-only focus:fixed focus:left-4 focus:top-4"
      >
        Skip to content
      </a>
      <div className="flex min-h-screen">
        <div className="contents print:hidden">
          <SideNav />
        </div>
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="contents print:hidden">
            <TopBar />
          </div>
          <main id="main" tabIndex={-1} className="flex-1 focus:outline-none">
            <Outlet />
          </main>
        </div>
      </div>
      <MobileNav />
      <CommandPalette />
      <ShortcutsDialog />
      <AnalyzeDialog />
      <Toaster />
    </TooltipProvider>
  );
}
