import { Link } from '@tanstack/react-router';
import { Wrench } from 'lucide-react';

import { Button, Card } from '@/components/ui';
import { useSetup } from '@/lib/api';
import { useUiStore } from '@/lib/store';

import { SetupChecklist } from './setup-checklist';

/**
 * Library: the checklist while the library is empty; afterwards one line, and only when something
 * is missing. Hiding it lasts until a *required* item breaks.
 */
export function SetupBanner({ firstRun }: { firstRun: boolean }) {
  const { data } = useSetup();
  const hidden = useUiStore((s) => s.setupHidden);
  const hide = useUiStore((s) => s.hideSetup);
  if (!data || data.complete || (hidden && data.ready)) return null;
  if (firstRun)
    return (
      <Card className="mt-6 p-5" role="region" aria-label="Set-up">
        <h2 className="font-display text-xl font-semibold text-ink">Before your first film</h2>
        <p className="mb-5 mt-1 text-sm text-ink-muted">
          {data.ready
            ? 'You can start now. The rest makes the analysis richer.'
            : 'The items marked “Needed” have to be in place first.'}
        </p>
        <SetupChecklist setup={data} />
        {data.ready && (
          <Button variant="ghost" className="mt-4" onClick={hide}>
            Hide this
          </Button>
        )}
      </Card>
    );
  const open = data.items.filter((i) => !i.ok && i.id !== 'hf');
  return (
    <div
      role="region"
      aria-label="Set-up"
      className="mt-6 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl bg-surface-1 px-4 py-3 text-sm ring-1 ring-border"
    >
      <Wrench className="size-4 shrink-0 text-warn" aria-hidden />
      <p className="min-w-0 flex-1 text-ink">
        {data.ready ? 'Set-up is not finished' : 'Films can’t be analysed yet'}
        <span className="text-ink-muted">: {open.map((i) => i.title).join(', ')}</span>
      </p>
      <Link
        to="/settings"
        className="font-medium text-accent-fg underline-offset-4 hover:underline"
      >
        Open Settings
      </Link>
      {data.ready && (
        <Button size="sm" variant="ghost" onClick={hide}>
          Hide
        </Button>
      )}
    </div>
  );
}
