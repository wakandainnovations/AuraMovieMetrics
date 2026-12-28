import { Link } from '@tanstack/react-router';
import { Clapperboard, Music2, TriangleAlert } from 'lucide-react';

import { Badge, Card, Meter } from '@/components/ui';
import { isBusy, type ClipCard } from '@/lib/api';
import { formatSpan } from '@/lib/format';

import { CONTENT_LABEL, ordinal } from './labels';

export function ClipTile({
  clip: c,
  typeLabel,
  picked,
  canPick,
  onPick,
}: {
  clip: ClipCard;
  typeLabel: string;
  picked: boolean;
  canPick: boolean;
  onPick: () => void;
}) {
  const name = `${c.scene_name}, take ${c.take}`;
  return (
    <li>
      <Card className="flex h-full flex-col overflow-hidden">
        <Link
          to="/studio/clips/$clipId"
          params={{ clipId: String(c.id) }}
          aria-label={name}
          className="relative block aspect-video bg-surface-2"
        >
          {c.poster_url ? (
            <img src={c.poster_url} alt="" className="size-full object-cover" />
          ) : (
            <span className="grid size-full place-items-center text-ink-subtle">
              {c.media === 'audio' ? (
                <Music2 className="size-8" aria-hidden />
              ) : (
                <Clapperboard className="size-8" aria-hidden />
              )}
            </span>
          )}
          {c.score != null && (
            <span className="glass absolute right-2 top-2 rounded-lg px-2 py-1 text-ink">
              <span className="tabular font-mono text-lg font-semibold">{Math.round(c.score)}</span>
              <span className="text-xs text-ink-muted"> / 100</span>
            </span>
          )}
        </Link>
        <div className="flex flex-1 flex-col gap-2 p-4">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-semibold text-ink">Take {c.take}</p>
            <span className="tabular font-mono text-xs text-ink-subtle">
              {c.duration_s != null && formatSpan(c.duration_s)}
            </span>
          </div>
          <p className="flex flex-wrap gap-1.5">
            <Badge size="sm">{typeLabel}</Badge>
            {c.content !== 'scene' && CONTENT_LABEL[c.content] !== typeLabel && (
              <Badge size="sm" tone="outline">
                {CONTENT_LABEL[c.content]}
              </Badge>
            )}
          </p>
          {isBusy(c) ? (
            <Meter
              label={c.job?.stage ? c.job.stage.replace(/_/g, ' ') : 'Waiting for a worker'}
              showLabel
              value={(c.job?.progress ?? 0) * 100}
            />
          ) : c.status === 'failed' ? (
            <p className="flex items-center gap-1.5 text-sm text-bad">
              <TriangleAlert className="size-4 shrink-0" aria-hidden />
              Analysis failed
            </p>
          ) : (
            <p className="text-sm text-ink-muted">
              {c.top_fix ? `Fix first: ${c.top_fix}` : c.score != null && 'Nothing to fix first'}
              {c.percentile != null && (
                <span className="block text-xs text-ink-subtle">
                  {ordinal(c.percentile)} percentile of the reference scenes
                </span>
              )}
            </p>
          )}
          {c.score != null && (
            <label className="mt-auto flex items-center gap-2 pt-1 text-sm text-ink-muted">
              <input
                type="checkbox"
                checked={picked}
                disabled={!canPick}
                onChange={onPick}
                aria-label={`Compare ${name}`}
                className="size-4 accent-[rgb(var(--accent))]"
              />
              Compare
            </label>
          )}
        </div>
      </Card>
    </li>
  );
}
