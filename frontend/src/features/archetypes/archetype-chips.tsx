import { Pencil } from 'lucide-react';
import { useState } from 'react';

import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Select,
  toast,
} from '@/components/ui';
import {
  ApiError,
  useMovieArchetypes,
  useSetArchetypes,
  type MovieArchetype,
  type MovieArchetypes,
} from '@/lib/api';

import { FreshnessBadge } from './freshness-status';

/* The film's archetypes (P24) on the movie page: a chip each, opening its reason, confidence and
 * how fresh the type is for each persona; and a small editor to correct them by hand. */

const pct = (v: number) => `${Math.round(v * 100)}%`;

export function ArchetypeChips({ movieId }: { movieId: number }) {
  const q = useMovieArchetypes(movieId);
  const [editing, setEditing] = useState(false);
  const d = q.data;
  if (!d) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-ink-muted">Archetypes</span>
      {d.archetypes.length === 0 ? (
        <span className="text-xs text-ink-subtle">
          {d.status === 'not_tagged' ? `Not tagged. ${d.why ?? ''}` : 'None of the types fits.'}
        </span>
      ) : (
        <ul className="flex flex-wrap gap-2" aria-label="Archetypes">
          {d.archetypes.map((a) => (
            <li key={a.id}>
              <Chip a={a} d={d} />
            </li>
          ))}
        </ul>
      )}
      {d.status === 'override' && (
        <Badge size="sm" tone="outline" title={d.note ?? undefined}>
          Set by hand
        </Badge>
      )}
      <Button
        size="sm"
        variant="ghost"
        className="print:hidden"
        aria-label="Edit archetypes"
        onClick={() => setEditing(true)}
      >
        <Pencil aria-hidden /> Edit
      </Button>
      <Dialog open={editing} onOpenChange={setEditing}>
        {editing && <Editor d={d} onDone={() => setEditing(false)} />}
      </Dialog>
    </div>
  );
}

function Chip({ a, d }: { a: MovieArchetype; d: MovieArchetypes }) {
  const fresh = d.freshness.flatMap((p) =>
    p.archetypes.filter((x) => x.id === a.id).map((x) => ({ ...x, persona: p })),
  );
  return (
    <Popover>
      <PopoverTrigger className="inline-flex h-7 items-center gap-1.5 rounded-full bg-accent/15 px-3 text-xs font-medium text-accent-fg transition-colors duration-fast hover:bg-accent/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg">
        {a.label} <span className="tabular opacity-80">{pct(a.weight)}</span>
      </PopoverTrigger>
      <PopoverContent className="w-80 space-y-3" aria-label={`Why ${a.label}`}>
        <div>
          <p className="font-medium text-ink">{a.label}</p>
          <p className="mt-1 text-sm text-ink-muted">{a.reason}</p>
          <p className="tabular mt-1 text-xs text-ink-subtle">
            {pct(a.weight)} of the film · {pct(a.confidence)} confident
            {!a.used && ' · too unsure to be used for freshness'}
          </p>
        </div>
        {fresh.length > 0 && (
          <div>
            <p className="mb-1 text-xs font-medium text-ink">For each audience today</p>
            <ul className="space-y-1.5" aria-label={`${a.label} freshness by audience`}>
              {fresh.map((x) => (
                <li key={x.persona.persona} className="text-xs text-ink-muted" title={x.rationale}>
                  <span className="flex items-center justify-between gap-2">
                    {x.persona.label}
                    <FreshnessBadge status={x.status} />
                  </span>
                  {!x.persona.active && (
                    <span className="text-2xs text-ink-subtle">information only: weight 0</span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}

const NONE = 'none';

function Editor({ d, onDone }: { d: MovieArchetypes; onDone: () => void }) {
  const save = useSetArchetypes(d.movie_id);
  const [rows, setRows] = useState(() =>
    Array.from({ length: d.max_archetypes }, (_, i) => ({
      id: d.archetypes[i]?.id ?? NONE,
      weight: d.archetypes[i] ? Math.round(d.archetypes[i].weight * 100) : 0,
    })),
  );
  const [note, setNote] = useState(d.note ?? '');
  const picked = rows.filter((r) => r.id !== NONE);
  const problem =
    new Set(picked.map((r) => r.id)).size !== picked.length
      ? 'Each archetype can be picked once.'
      : picked.some((r) => !(r.weight > 0 && r.weight <= 100))
        ? 'Weights must be between 1 and 100.'
        : null;
  const set = (i: number, p: Partial<(typeof rows)[number]>) =>
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...p } : r)));
  const send = (archetypes: typeof rows | null) =>
    save.mutate(
      { archetypes, note: archetypes ? note.trim() || null : null },
      {
        onSuccess: () => {
          toast.success(archetypes ? 'Archetypes saved' : 'Back to the automatic archetypes');
          onDone();
        },
        onError: (e) => toast.error(e instanceof ApiError ? e.message : 'Could not save'),
      },
    );
  return (
    <DialogContent
      title="Edit archetypes"
      description={`Up to ${d.max_archetypes}. Weights are scaled to add up to 100%. Yours replace the automatic ones and survive a re-run.`}
      footer={
        <>
          {d.status === 'override' && (
            <Button variant="ghost" onClick={() => send(null)} disabled={save.isPending}>
              Use automatic
            </Button>
          )}
          <Button
            variant="primary"
            onClick={() => send(picked)}
            disabled={problem != null}
            loading={save.isPending}
          >
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {rows.map((r, i) => (
          <div key={i} className="flex items-center gap-2">
            <Select
              label={`Archetype ${i + 1}`}
              className="flex-1"
              value={r.id}
              onValueChange={(id) =>
                set(i, { id, weight: id === NONE ? 0 : r.weight || (i === 0 ? 60 : 20) })
              }
              options={[
                { value: NONE, label: 'None' },
                ...d.options.map((o) => ({ value: o.id, label: o.label })),
              ]}
            />
            <input
              type="number"
              min={1}
              max={100}
              aria-label={`Weight ${i + 1} (percent)`}
              disabled={r.id === NONE}
              value={r.weight}
              onChange={(e) => set(i, { weight: Number(e.target.value) })}
              className="tabular h-10 w-20 rounded-lg border border-border-strong bg-surface-2 px-3 text-sm text-ink disabled:opacity-50"
            />
          </div>
        ))}
        <label className="block text-xs text-ink-muted">
          Why (optional)
          <input
            value={note}
            maxLength={300}
            onChange={(e) => setNote(e.target.value)}
            className="mt-1 h-10 w-full rounded-lg border border-border-strong bg-surface-2 px-3 text-sm text-ink"
          />
        </label>
        {problem && (
          <p role="alert" className="text-xs text-bad">
            {problem}
          </p>
        )}
      </div>
    </DialogContent>
  );
}
