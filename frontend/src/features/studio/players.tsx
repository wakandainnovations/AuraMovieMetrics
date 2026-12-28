import { Music2, Pause, Play } from 'lucide-react';
import { useState } from 'react';

import { Button, Select } from '@/components/ui';
import { seriesDash, seriesVar } from '@/design/series';
import type { ClipMediaKind } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';

import { useSyncedPlayers, type SyncItem } from './sync';

export interface PlayerItem extends SyncItem {
  label: string;
  note?: string;
  src: string | null;
  media: ClipMediaKind;
}

/** Two to four clips on one clock, with one shared play button and seek bar. One is heard at a time. */
export function SyncedPlayers({ items, label }: { items: PlayerItem[]; label: string }) {
  const sync = useSyncedPlayers(items);
  const [heard, setHeard] = useState(items[0]?.id ?? '');
  const audible = items.some((i) => i.id === heard) ? heard : items[0]?.id;
  const rel = sync.t;
  return (
    <section aria-label={label}>
      <ul
        className={cn(
          'grid gap-4',
          items.length > 2 ? 'md:grid-cols-2 xl:grid-cols-4' : 'md:grid-cols-2',
        )}
      >
        {items.map((i, slot) => (
          <li key={i.id} className="min-w-0">
            {!i.src ? (
              <p className="grid aspect-video place-items-center rounded-xl bg-surface-2 text-sm text-ink-muted">
                Not playable yet
              </p>
            ) : i.media === 'video' ? (
              <video
                ref={sync.ref(i.id)}
                src={i.src}
                muted={audible !== i.id}
                playsInline
                preload="auto"
                aria-label={i.label}
                className="aspect-video w-full rounded-xl bg-black object-contain"
              />
            ) : (
              <div className="grid aspect-[3/1] place-items-center rounded-xl bg-surface-2 text-ink-subtle">
                <Music2 className="size-8" aria-hidden />
                <audio
                  ref={sync.ref(i.id)}
                  src={i.src}
                  muted={audible !== i.id}
                  preload="auto"
                  aria-label={i.label}
                />
              </div>
            )}
            <p className="mt-2 flex items-center gap-2 text-sm font-medium text-ink">
              <svg width="22" height="8" aria-hidden className="shrink-0">
                <line
                  x2="22"
                  y1="4"
                  y2="4"
                  stroke={seriesVar(slot)}
                  strokeWidth="3"
                  strokeDasharray={seriesDash(slot)}
                />
              </svg>
              <span className="truncate">{i.label}</span>
            </p>
            {i.note && <p className="mt-0.5 text-xs text-ink-muted">{i.note}</p>}
          </li>
        ))}
      </ul>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button variant="primary" onClick={sync.toggle}>
          {sync.playing ? <Pause aria-hidden /> : <Play aria-hidden />}
          {sync.playing ? 'Pause all' : 'Play all'}
        </Button>
        <input
          type="range"
          aria-label="Position"
          aria-valuetext={`${rel < 0 ? 'minus ' : ''}${formatTimecode(Math.abs(rel))}`}
          min={sync.lo}
          max={sync.hi}
          step={0.1}
          value={rel}
          onChange={(e) => sync.seek(Number(e.target.value))}
          className="h-2 min-w-40 flex-1 accent-[rgb(var(--accent))]"
        />
        <span className="tabular font-mono text-xs text-ink-muted">
          {rel < 0 ? '−' : ''}
          {formatTimecode(Math.abs(rel))}
        </span>
        <Select
          size="sm"
          label="Sound from"
          value={audible ?? ''}
          onValueChange={setHeard}
          options={items.map((i) => ({ value: i.id, label: `Sound: ${i.label}` }))}
        />
      </div>
    </section>
  );
}
