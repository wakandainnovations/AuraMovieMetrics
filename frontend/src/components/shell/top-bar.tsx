import { Plus, Search } from 'lucide-react';

import { Button, Kbd, MOD } from '@/components/ui';
import { useUiStore } from '@/lib/store';

import { Breadcrumbs } from './breadcrumbs';
import { JobIndicator } from './job-indicator';
import { ThemeToggle } from './theme-toggle';

export function TopBar() {
  const openCommand = useUiStore((s) => s.setCommandOpen);
  const openAnalyze = useUiStore((s) => s.setAnalyzeOpen);
  return (
    <header className="glass sticky top-0 z-sticky flex h-16 items-center gap-4 border-b border-border px-6 lg:px-10">
      <Breadcrumbs />
      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          onClick={() => openCommand(true)}
          className="hidden h-9 w-64 items-center gap-2 whitespace-nowrap rounded-lg border border-border-strong/40 bg-surface-2 px-3 text-sm text-ink-subtle transition-colors duration-fast hover:border-border-strong hover:text-ink-muted md:flex"
        >
          <Search className="size-4" aria-hidden />
          <span className="flex-1 truncate text-left">Search or jump to…</span>
          <Kbd>{MOD}K</Kbd>
        </button>
        <JobIndicator />
        <ThemeToggle />
        <Button variant="primary" size="sm" onClick={() => openAnalyze(true)}>
          <Plus aria-hidden /> Analyze movie
        </Button>
      </div>
    </header>
  );
}
