import { Download, RotateCcw } from 'lucide-react';

import { Badge, Button, Meter } from '@/components/ui';
import { useModelDownloads, type SetupModel } from '@/lib/api';

import { gb } from './format';

/** Every model: what it does, how big it is, what its licence allows and where it stands. */
export function ModelsTable({ models }: { models: SetupModel[] }) {
  const { start } = useModelDownloads();
  return (
    <>
      <ul className="divide-y divide-border">
        {models.map((m) => (
          <li
            key={m.id}
            className="grid items-center gap-x-6 gap-y-2 py-3 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_200px]"
          >
            <div className="min-w-0">
              <p className="flex flex-wrap items-baseline gap-x-2 text-sm font-medium text-ink">
                {m.title}
                <span className="tabular font-mono text-xs font-normal text-ink-subtle">
                  {gb(m.size_mb)}
                </span>
              </p>
              <p className="text-sm text-ink-muted">{m.used_for}</p>
              <p className={m.commercial ? 'text-xs text-ink-subtle' : 'text-xs text-warn'}>
                Licence: {m.licence}
              </p>
            </div>
            <div className="sm:justify-self-end">
              <ModelState
                model={m}
                onDownload={() => start.mutate({ ids: [m.id] })}
                busy={start.isPending}
              />
            </div>
          </li>
        ))}
      </ul>
      {start.error && (
        <p role="alert" className="mt-3 text-sm text-bad">
          {start.error.message}
        </p>
      )}
    </>
  );
}

function ModelState({
  model: m,
  onDownload,
  busy,
}: {
  model: SetupModel;
  onDownload: () => void;
  busy: boolean;
}) {
  if (m.status === 'ready') return <Badge tone="ok">On this machine</Badge>;
  if (m.status === 'queued') return <Badge tone="outline">Waiting</Badge>;
  if (m.status === 'downloading')
    return (
      <Meter
        className="w-48"
        value={(m.progress ?? 0) * 100}
        label="Downloading"
        showLabel
        size="sm"
      />
    );
  const failed = m.status === 'failed';
  return (
    <div className="space-y-1 sm:text-right">
      <Button size="sm" onClick={onDownload} disabled={busy} aria-label={`Download ${m.title}`}>
        {failed ? <RotateCcw aria-hidden /> : <Download aria-hidden />}
        {failed ? 'Try again' : 'Download'}
      </Button>
      {failed && <p className="max-w-48 break-words text-xs text-bad">{m.error}</p>}
    </div>
  );
}
