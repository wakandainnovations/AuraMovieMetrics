import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { Command } from 'cmdk';
import {
  Film,
  Keyboard,
  Moon,
  PanelLeft,
  Plus,
  Search,
  Sun,
  Accessibility,
  Component,
  HeartPulse,
} from 'lucide-react';
import { Dialog as D } from 'radix-ui';
import type { ReactNode } from 'react';

import { NAV_ITEMS } from '@/app/nav';
import { Kbd, MOD } from '@/components/ui';
import type { MovieList, MovieSummary } from '@/lib/api';
import { useUiStore } from '@/lib/store';

function useCachedMovies(): MovieSummary[] {
  const qc = useQueryClient();
  const seen = new Map<number, MovieSummary>();
  for (const [, data] of qc.getQueriesData<MovieList>({ queryKey: ['movies', 'list'] }))
    for (const m of data?.items ?? []) seen.set(m.id, m);
  return [...seen.values()];
}

/** ⌘K command palette: navigate, jump to a movie, run actions. */
export function CommandPalette() {
  const open = useUiStore((s) => s.commandOpen);
  const setOpen = useUiStore((s) => s.setCommandOpen);
  const ui = useUiStore();
  const navigate = useNavigate();
  const movies = useCachedMovies();

  const run = (fn: () => void) => () => {
    setOpen(false);
    fn();
  };

  return (
    <D.Root open={open} onOpenChange={setOpen}>
      <D.Portal>
        <D.Overlay className="fixed inset-0 z-overlay bg-scrim/60 backdrop-blur-sm data-[state=open]:animate-fade-in" />
        <D.Content
          aria-describedby={undefined}
          className="glass fixed left-1/2 top-[14vh] z-modal w-[min(640px,calc(100vw-2rem))] -translate-x-1/2 overflow-hidden rounded-2xl shadow-3 ring-1 ring-border data-[state=open]:animate-pop-in"
        >
          <D.Title className="sr-only">Command palette</D.Title>
          <Command label="Command palette" loop className="flex max-h-[min(70vh,520px)] flex-col">
            <div className="flex items-center gap-3 border-b border-border px-4">
              <Search className="size-4 text-ink-subtle" aria-hidden />
              <Command.Input
                autoFocus
                placeholder="Search pages, movies and actions…"
                className="h-14 flex-1 bg-transparent text-[15px] text-ink placeholder:text-ink-subtle focus:outline-none"
              />
              <Kbd>Esc</Kbd>
            </div>
            <Command.List className="overflow-y-auto p-2 [&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-3 [&_[cmdk-group-heading]]:text-2xs [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-ink-subtle">
              <Command.Empty className="px-3 py-10 text-center text-sm text-ink-muted">
                No results.
              </Command.Empty>
              <Command.Group heading="Go to">
                {NAV_ITEMS.map((n) => (
                  <Item
                    key={n.to}
                    icon={<n.icon />}
                    onSelect={run(() => void navigate({ to: n.to }))}
                    hint={
                      <>
                        <Kbd>G</Kbd>
                        <Kbd>{n.goKey.toUpperCase()}</Kbd>
                      </>
                    }
                    keywords={[n.description]}
                  >
                    {n.label}
                  </Item>
                ))}
              </Command.Group>
              {movies.length > 0 && (
                <Command.Group heading="Movies">
                  {movies.slice(0, 50).map((m) => (
                    <Item
                      key={m.id}
                      icon={<Film />}
                      value={`movie ${m.title} ${m.original_title ?? ''} ${m.id}`}
                      onSelect={run(
                        () =>
                          void navigate({
                            to:
                              m.status === 'analyzed'
                                ? '/movies/$movieId/report'
                                : '/movies/$movieId/analysis',
                            params: { movieId: String(m.id) },
                          }),
                      )}
                      hint={<span className="text-xs text-ink-subtle">{m.year ?? ''}</span>}
                    >
                      {m.title}
                    </Item>
                  ))}
                </Command.Group>
              )}
              <Command.Group heading="Actions">
                <Item
                  icon={<Plus />}
                  onSelect={run(() => ui.setAnalyzeOpen(true))}
                  hint={<Kbd>N</Kbd>}
                >
                  Analyze new movie…
                </Item>
                <Item
                  icon={ui.theme === 'dark' ? <Sun /> : <Moon />}
                  onSelect={run(ui.toggleTheme)}
                  keywords={['theme', 'dark', 'light']}
                >
                  Switch to {ui.theme === 'dark' ? 'light' : 'dark'} theme
                </Item>
                <Item icon={<PanelLeft />} onSelect={run(ui.toggleNav)} hint={<Kbd>{MOD}B</Kbd>}>
                  {ui.navCollapsed ? 'Expand' : 'Collapse'} navigation
                </Item>
                <Item
                  icon={<Accessibility />}
                  onSelect={run(() => ui.setMotion(ui.motion === 'reduced' ? 'system' : 'reduced'))}
                  keywords={['motion', 'animation']}
                >
                  {ui.motion === 'reduced' ? 'Use system motion setting' : 'Reduce motion'}
                </Item>
                <Item
                  icon={<Keyboard />}
                  onSelect={run(() => ui.setShortcutsOpen(true))}
                  hint={<Kbd>?</Kbd>}
                >
                  Keyboard shortcuts
                </Item>
                <Item
                  icon={<HeartPulse />}
                  onSelect={run(() => void navigate({ to: '/settings/health' }))}
                >
                  System health
                </Item>
                <Item
                  icon={<Component />}
                  onSelect={run(() => void navigate({ to: '/dev/ui' }))}
                  keywords={['storybook', 'design system', 'gallery']}
                >
                  Component gallery
                </Item>
              </Command.Group>
            </Command.List>
          </Command>
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}

function Item({
  children,
  icon,
  hint,
  onSelect,
  value,
  keywords,
}: {
  children: ReactNode;
  icon: ReactNode;
  hint?: ReactNode;
  onSelect: () => void;
  value?: string;
  keywords?: string[];
}) {
  return (
    <Command.Item
      {...(value ? { value } : {})}
      {...(keywords ? { keywords } : {})}
      onSelect={onSelect}
      className="flex h-11 cursor-default items-center gap-3 rounded-lg px-3 text-sm text-ink-muted data-[selected=true]:bg-surface-2 data-[selected=true]:text-ink [&_svg]:size-4"
    >
      <span className="text-ink-subtle">{icon}</span>
      <span className="flex-1 truncate">{children}</span>
      {hint && <span className="flex items-center gap-1">{hint}</span>}
    </Command.Item>
  );
}
