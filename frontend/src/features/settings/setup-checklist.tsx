import { Check, CircleAlert, Copy, Minus } from 'lucide-react';

import { Badge, Button, IconButton, toast } from '@/components/ui';
import { useModelDownloads, type Setup, type SetupItem } from '@/lib/api';
import { cn } from '@/lib/cn';

import { gb } from './format';

/** First-run checklist: what is in place, what is missing and the one thing that fixes it. */
export function SetupChecklist({ setup }: { setup: Setup }) {
  return (
    <ul className="divide-y divide-border">
      {setup.items.map((i) => (
        <li key={i.id} className="flex gap-3 py-3 first:pt-0 last:pb-0">
          <StatusMark item={i} />
          <div className="min-w-0 flex-1">
            <p className="flex flex-wrap items-center gap-2 text-sm font-medium text-ink">
              {i.title}
              {!i.ok && i.required && <Badge tone="bad">Needed</Badge>}
            </p>
            <p className="break-words text-sm text-ink-muted">{i.detail}</p>
            {i.fix && <Fix text={i.fix} />}
            {i.id === 'models' && <ModelsAction setup={setup} />}
          </div>
        </li>
      ))}
    </ul>
  );
}

function StatusMark({ item }: { item: SetupItem }) {
  const [Icon, cls, label] = item.ok
    ? [Check, 'bg-ok/15 text-ok', 'Done']
    : item.required
      ? [CircleAlert, 'bg-bad/15 text-bad', 'Needed']
      : [Minus, 'bg-surface-3 text-ink-muted', 'Not set up'];
  return (
    <span
      role="img"
      aria-label={label}
      className={cn('mt-0.5 grid size-5 shrink-0 place-items-center rounded-full', cls)}
    >
      <Icon className="size-3" aria-hidden />
    </span>
  );
}

const isCommand = (s: string) => /^(brew|make|uv) /.test(s);

function Fix({ text }: { text: string }) {
  if (!isCommand(text)) return <p className="mt-1 text-sm text-ink">{text}</p>;
  return (
    <span className="mt-1.5 inline-flex items-center gap-1 rounded-lg bg-surface-2 py-0.5 pl-2.5 pr-0.5">
      <code className="font-mono text-xs text-ink">{text}</code>
      <IconButton
        size="sm"
        label={`Copy “${text}”`}
        onClick={() =>
          void navigator.clipboard.writeText(text).then(
            () => toast.success('Copied'),
            () => toast.error('Could not copy'),
          )
        }
      >
        <Copy />
      </IconButton>
    </span>
  );
}

function ModelsAction({ setup }: { setup: Setup }) {
  const { start, stop } = useModelDownloads();
  const missing = setup.models.filter(
    (m) => m.profiles.includes('standard') && m.status !== 'ready',
  );
  if (setup.downloading) {
    const now = setup.models.find((m) => m.status === 'downloading');
    const queued = setup.models.filter((m) => m.status === 'queued').length;
    return (
      <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-ink" aria-live="polite">
        <span>
          {now
            ? `Downloading ${now.title}: ${Math.round((now.progress ?? 0) * 100)}%`
            : 'Starting…'}
          {queued > 0 && <span className="text-ink-muted"> · {queued} waiting</span>}
        </span>
        <Button size="sm" onClick={() => stop.mutate()} loading={stop.isPending}>
          Stop
        </Button>
      </div>
    );
  }
  if (!missing.length) return null;
  const size = missing.reduce((n, m) => n + m.size_mb, 0);
  return (
    <div className="mt-2 space-y-1">
      <Button
        size="sm"
        variant="primary"
        loading={start.isPending}
        onClick={() => start.mutate({ profile: 'standard' })}
      >
        Download {gb(size)}
      </Button>
      {start.error && (
        <p role="alert" className="text-sm text-bad">
          {start.error.message}
        </p>
      )}
    </div>
  );
}
