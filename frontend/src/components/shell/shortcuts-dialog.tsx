import { useRouterState } from '@tanstack/react-router';

import { Dialog, DialogContent, Kbd, MOD } from '@/components/ui';
import { NAV_ITEMS } from '@/app/nav';
import { SCREENING_SHORTCUT_GROUPS } from '@/features/screening-room/shortcuts';
import { useUiStore } from '@/lib/store';

type Group = { title: string; items: [string[], string][] };

const GLOBAL: Group[] = [
  {
    title: 'Global',
    items: [
      [[MOD, 'K'], 'Command palette'],
      [[MOD, 'B'], 'Toggle navigation'],
      [['N'], 'Analyze new movie'],
      [['/'], 'Search (Library)'],
      [['?'], 'This help'],
    ],
  },
  { title: 'Go to', items: NAV_ITEMS.map((n) => [['G', n.goKey.toUpperCase()], n.label]) },
];

/** The `?` overlay. In the Screening Room its keys come first, grouped; elsewhere they follow. */
export function ShortcutsDialog() {
  const open = useUiStore((s) => s.shortcutsOpen);
  const setOpen = useUiStore((s) => s.setShortcutsOpen);
  const inRoom = useRouterState({ select: (s) => s.location.pathname.endsWith('/screening') });
  const room = SCREENING_SHORTCUT_GROUPS.map((g) => ({ ...g, title: `Screening · ${g.title}` }));
  const groups = inRoom ? [...room, ...GLOBAL] : [...GLOBAL, ...room];
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        title="Keyboard shortcuts"
        description={
          inRoom
            ? 'Screening Room keys work whenever you are not typing in a field.'
            : 'Everything is reachable from the keyboard.'
        }
        size="lg"
        className="max-w-4xl"
      >
        <div className="grid max-h-[70vh] gap-x-8 gap-y-6 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
          {groups.map((g) => (
            <section key={g.title}>
              <h3 className="mb-2 text-xs font-medium uppercase tracking-wider text-ink-subtle">
                {g.title}
              </h3>
              <dl className="space-y-2">
                {g.items.map(([keys, label]) => (
                  <div key={label} className="flex items-center justify-between gap-3 text-sm">
                    <dt className="text-ink-muted">{label}</dt>
                    <dd className="flex shrink-0 gap-1">
                      {keys.map((k) => (
                        <Kbd key={k}>{k}</Kbd>
                      ))}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
