import { Dialog, DialogContent, Kbd, MOD } from '@/components/ui';
import { NAV_ITEMS } from '@/app/nav';
import { useUiStore } from '@/lib/store';

const GROUPS: { title: string; items: [string[], string][] }[] = [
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
  {
    title: 'Screening Room (P04)',
    items: [
      [['Space'], 'Play / pause'],
      [['J', 'K', 'L'], 'Shuttle'],
      [['←', '→'], 'Previous / next shot'],
      [['⇧', '←/→'], 'Previous / next scene'],
      [['[', ']'], 'Timeline zoom'],
      [['T'], 'Transcript'],
      [['F'], 'Face overlay'],
      [['M'], 'Metrics rail'],
    ],
  },
];

export function ShortcutsDialog() {
  const open = useUiStore((s) => s.shortcutsOpen);
  const setOpen = useUiStore((s) => s.setShortcutsOpen);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        title="Keyboard shortcuts"
        description="Everything is reachable from the keyboard."
        size="lg"
      >
        <div className="grid gap-6 sm:grid-cols-3">
          {GROUPS.map((g) => (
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
