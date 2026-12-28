import {
  Combine,
  EyeOff,
  History,
  Pencil,
  ScanFace,
  Scissors,
  Star,
  Undo2,
  UserCheck,
} from 'lucide-react';
import { useMemo, useState, type FormEvent } from 'react';

import {
  Badge,
  Button,
  Card,
  Dialog,
  DialogContent,
  EmptyState,
  Input,
  Select,
  Skeleton,
  toast,
} from '@/components/ui';
import { characterColor, LEAD_ROLE_LABEL, shortLabelOf } from '@/design/characters';
import {
  ApiError,
  useCharacters,
  useCredits,
  useFaceCluster,
  useFaceClusters,
  useFaceEdits,
  useFaceEditing,
  type Character,
  type FaceCluster,
  type FaceEditBody,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatSpan, formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

/* Faces & characters on the Cast & Crew page (P09): the ranked characters, then the face
   clusters to review: who each one is (with the evidence), and merge / split / rename / assign /
   "not a person". Every correction is an annotation; the server re-derives identities and
   characters at once and keeps them through re-analysis. */

const SOURCE: Record<string, { label: string; tone: 'accent' | 'info' | 'ok' | 'neutral'; hint: string }> = {
  auto: { label: 'Photo match', tone: 'accent', hint: 'Matched to the actor’s TMDB photos' },
  mention: { label: 'Named in dialogue', tone: 'info', hint: 'Their character name is said while they are on screen' },
  manual: { label: 'Manual', tone: 'ok', hint: 'Set by an editor' },
  none: { label: 'Unmatched', tone: 'neutral', hint: 'No cast photo matched this face' },
}; // prettier-ignore

function useEditAction(movieId: number) {
  const { create } = useFaceEditing(movieId);
  return (body: FaceEditBody, done: string) =>
    create.mutate(body, {
      onSuccess: () => toast.success(done),
      onError: (e) =>
        toast.error('Could not save the correction', {
          description: e instanceof ApiError ? e.message : String(e),
        }),
    });
}

export function FacesSection({ movieId }: { movieId: number }) {
  const [extras, setExtras] = useState(false);
  const chars = useCharacters(movieId);
  const clusters = useFaceClusters(movieId, extras);
  const notReady = clusters.error instanceof ApiError && clusters.error.status === 409;

  return (
    <section aria-labelledby="faces-heading" className="mt-10">
      <h2
        id="faces-heading"
        className="mb-1 flex items-baseline gap-2 font-display text-lg font-semibold"
      >
        Faces & characters
        {chars.data && (
          <span className="tabular text-sm font-normal text-ink-subtle">
            {chars.data.characters.length}
          </span>
        )}
      </h2>
      <p className="mb-4 max-w-3xl text-sm text-ink-muted">
        People found on screen, matched to the cast’s TMDB photos and named from the credits and the
        dialogue. Leads are ranked by screen time, billing and dialogue (story roles are settled
        later). Correct any face group below; the characters update immediately and your corrections
        survive re-analysis.
      </p>
      {chars.isLoading || clusters.isLoading ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      ) : notReady || !clusters.data ? (
        <EmptyState
          icon={<ScanFace />}
          title="No faces yet"
          description="Faces and characters appear once the faces stages of the analysis have run."
        />
      ) : (
        <>
          <CharacterStrip characters={chars.data?.characters ?? []} />
          <ClusterGrid
            movieId={movieId}
            clusters={clusters.data.clusters}
            counts={clusters.data.counts}
            extras={extras}
            setExtras={setExtras}
          />
        </>
      )}
    </section>
  );
}

function CharacterStrip({ characters }: { characters: Character[] }) {
  const theme = useTheme();
  if (!characters.length) return null;
  return (
    <ol aria-label="Characters by lead rank" className="mb-6 flex gap-3 overflow-x-auto pb-2">
      {characters.slice(0, 12).map((c) => (
        <li key={c.id} className="w-36 shrink-0">
          <Card className="h-full p-3">
            <div className="relative">
              {c.thumb_url || c.person?.photo_url ? (
                <img
                  src={c.thumb_url ?? c.person?.photo_url ?? ''}
                  alt=""
                  className="aspect-square w-full rounded-lg object-cover"
                  style={{ boxShadow: `0 0 0 2px ${characterColor(c.lead_rank, theme)}` }}
                />
              ) : (
                <div className="grid aspect-square w-full place-items-center rounded-lg bg-surface-2">
                  <ScanFace aria-hidden className="size-6 text-ink-subtle" />
                </div>
              )}
              <span className="absolute left-1.5 top-1.5 rounded-full bg-base/85 px-1.5 font-mono text-2xs text-ink">
                #{c.lead_rank}
              </span>
            </div>
            <p className="mt-2 truncate text-sm font-medium text-ink" title={c.label}>
              {shortLabelOf(c)}
            </p>
            {c.person && c.person.name !== shortLabelOf(c) && (
              <p className="truncate text-2xs text-ink-subtle">{c.person.name}</p>
            )}
            <p
              className="mt-1 font-mono text-2xs tabular-nums text-ink-muted"
              title={c.rationale ?? ''}
            >
              <span className="sr-only">Face on screen </span>
              {formatSpan(c.screen_time_s)} · {(c.screen_share * 100).toFixed(1)}%
            </p>
            {c.shot_time_s != null && (
              <p
                className="font-mono text-2xs tabular-nums text-ink-subtle"
                title="In the shot: every shot their face is seen in, counted whole"
              >
                in shot {formatSpan(c.shot_time_s)}
              </p>
            )}
            {c.dialogue?.lines ? (
              <p
                className="font-mono text-2xs tabular-nums text-ink-subtle"
                data-testid="dialogue-stat"
                title={
                  `Dialogue: ${c.dialogue.lines} lines, ${Math.round(c.dialogue.wpm ?? 0)} words per minute` +
                  (c.dialogue.longest_monologue
                    ? `; longest monologue ${formatSpan(c.dialogue.longest_monologue.duration_s)}`
                    : '')
                }
              >
                <span className="sr-only">Dialogue </span>
                talks {formatSpan(c.dialogue_s ?? 0)} · {c.dialogue.lines}{' '}
                {c.dialogue.lines === 1 ? 'line' : 'lines'}
              </p>
            ) : null}
            {c.is_lead && (
              <Badge tone="accent" size="sm" className="mt-1">
                <Star aria-hidden /> {LEAD_ROLE_LABEL[c.lead_role ?? 'lead'] ?? 'Lead'}
              </Badge>
            )}
          </Card>
        </li>
      ))}
    </ol>
  );
}

function ClusterGrid({
  movieId,
  clusters,
  counts,
  extras,
  setExtras,
}: {
  movieId: number;
  clusters: FaceCluster[];
  counts: { clusters: number; extras: number; matched: number; edits: number; stale_edits: number };
  extras: boolean;
  setExtras: (v: boolean) => void;
}) {
  const [selected, setSelected] = useState<number[]>([]);
  const [splitting, setSplitting] = useState<number | null>(null);
  const run = useEditAction(movieId);
  const live = clusters.filter((c) => !c.discarded);
  const toggle = (id: number) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const byId = useMemo(() => new Map(clusters.map((c) => [c.id, c])), [clusters]);

  const mergeSelected = () => {
    const [keep, ...rest] = [...selected].sort(
      (a, b) => (byId.get(b)?.screen_s ?? 0) - (byId.get(a)?.screen_s ?? 0),
    );
    if (keep == null || !rest.length) return;
    run({ op: 'merge', cluster: keep, clusters: rest }, `Merged ${rest.length + 1} face groups`);
    setSelected([]);
  };

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <h3 className="font-display text-base font-semibold text-ink">Review face groups</h3>
        <span className="text-xs text-ink-subtle">
          {counts.matched} of {counts.clusters} matched to a person
          {counts.extras ? ` · ${counts.extras} small or low-quality groups hidden` : ''}
        </span>
        <label className="inline-flex items-center gap-2 text-sm text-ink-muted">
          <input
            type="checkbox"
            className="size-4 accent-[rgb(var(--accent))]"
            checked={extras}
            onChange={(e) => setExtras(e.target.checked)}
          />
          Show extras
        </label>
        <div className="ml-auto flex items-center gap-2">
          {selected.length > 0 && (
            <span className="text-xs text-ink-muted" aria-live="polite">
              {selected.length} selected
            </span>
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={selected.length < 2}
            onClick={mergeSelected}
            title="The selected groups become one person (kept under the one with most screen time)"
          >
            <Combine /> Merge selected
          </Button>
        </div>
      </div>
      <EditHistory movieId={movieId} stale={counts.stale_edits} />
      <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {live.map((c) => (
          <li key={c.id}>
            <ClusterCard
              movieId={movieId}
              c={c}
              selected={selected.includes(c.id)}
              onToggle={() => toggle(c.id)}
              onSplit={() => setSplitting(c.id)}
            />
          </li>
        ))}
      </ul>
      {splitting != null && (
        <SplitDialog
          movieId={movieId}
          clusterId={splitting}
          others={live.filter((c) => c.id !== splitting)}
          onClose={() => setSplitting(null)}
        />
      )}
    </>
  );
}

function ClusterCard({
  movieId,
  c,
  selected,
  onToggle,
  onSplit,
}: {
  movieId: number;
  c: FaceCluster;
  selected: boolean;
  onToggle: () => void;
  onSplit: () => void;
}) {
  const [mode, setMode] = useState<null | 'assign' | 'rename'>(null);
  const run = useEditAction(movieId);
  const src = SOURCE[c.source] ?? SOURCE.none!;
  const titleId = `cluster-${c.id}`;
  return (
    <Card
      aria-labelledby={titleId}
      className={cn('flex h-full flex-col gap-3 p-4', selected && 'ring-2 ring-accent')}
    >
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          aria-label={`Select ${c.label} for merging`}
          className="mt-1 size-4 accent-[rgb(var(--accent))]"
          checked={selected}
          onChange={onToggle}
        />
        <div className="min-w-0 flex-1">
          <p id={titleId} className="truncate font-medium text-ink" title={c.label}>
            {c.label}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <Badge tone={src.tone} size="sm" title={src.hint}>
              {src.label}
            </Badge>
            {c.confidence != null && c.source !== 'manual' && (
              <span className="font-mono text-2xs tabular-nums text-ink-subtle">
                {Math.round(c.confidence * 100)}%
              </span>
            )}
            {c.extra && (
              <Badge tone="neutral" size="sm">
                Extra
              </Badge>
            )}
          </div>
        </div>
        {c.person?.photo_url && (
          <img
            src={c.person.photo_url}
            alt={`TMDB photo of ${c.person.name}`}
            className="size-12 shrink-0 rounded-lg object-cover"
          />
        )}
      </div>
      <ul className="grid grid-cols-6 gap-1" aria-label={`Sample faces of ${c.label}`}>
        {c.samples.slice(0, 6).map((s) => (
          <li key={s.track_id}>
            <img
              src={s.thumb_url ?? ''}
              alt={`Face at ${formatTimecode(s.t)}`}
              title={`Track ${s.track_id} · ${formatTimecode(s.start_s)}`}
              loading="lazy"
              className="aspect-square w-full rounded-md object-cover"
            />
          </li>
        ))}
      </ul>
      <p className="font-mono text-2xs tabular-nums text-ink-muted">
        {formatSpan(c.screen_s)} on screen · {c.n_tracks} shots · first {formatTimecode(c.first_s)}
      </p>
      <p className="text-xs text-ink-muted">{c.rationale}</p>
      {mode === 'assign' && (
        <AssignForm movieId={movieId} c={c} onDone={() => setMode(null)} />
      )}
      {mode === 'rename' && (
        <RenameForm movieId={movieId} c={c} onDone={() => setMode(null)} />
      )}
      <div className="mt-auto flex flex-wrap gap-1.5">
        <Button size="sm" variant="ghost" onClick={() => setMode(mode === 'assign' ? null : 'assign')} aria-expanded={mode === 'assign'}>
          <UserCheck /> Who is this?
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setMode(mode === 'rename' ? null : 'rename')} aria-expanded={mode === 'rename'}>
          <Pencil /> Rename
        </Button>
        <Button size="sm" variant="ghost" onClick={onSplit}>
          <Scissors /> Split
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => run({ op: 'discard', cluster: c.id }, `${c.label}: marked as not a person`)}
        >
          <EyeOff /> Not a person
        </Button>
      </div>
    </Card>
  ); // prettier-ignore
}

const NOBODY = '__nobody__';
const NEW = '__new__';

function AssignForm({
  movieId,
  c,
  onDone,
}: {
  movieId: number;
  c: FaceCluster;
  onDone: () => void;
}) {
  const credits = useCredits(movieId).data;
  const run = useEditAction(movieId);
  const people = useMemo(() => {
    const out = new Map<number, string>();
    for (const g of credits?.groups ?? [])
      for (const cr of g.credits)
        if (cr.person && cr.status !== 'rejected' && !out.has(cr.person.id))
          out.set(
            cr.person.id,
            cr.character ? `${cr.person.name} (${cr.character})` : cr.person.name,
          );
    return out;
  }, [credits]);
  const first = c.candidates[0]?.person_id;
  const [value, setValue] = useState<string>(
    c.person ? String(c.person.id) : first != null ? String(first) : NOBODY,
  );
  const [name, setName] = useState('');
  const options = [
    ...c.candidates
      .filter((x) => people.has(x.person_id))
      .map((x) => ({ value: String(x.person_id), label: `${people.get(x.person_id)} · ${Math.round(x.score * 100)}` })),
    ...[...people.entries()]
      .filter(([id]) => !c.candidates.some((x) => x.person_id === id))
      .map(([id, label]) => ({ value: String(id), label })),
    { value: NOBODY, label: 'Nobody in the cast' },
    { value: NEW, label: 'Someone else…' },
  ]; // prettier-ignore
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body: FaceEditBody =
      value === NEW
        ? { op: 'assign', cluster: c.id, person_name: name.trim() }
        : { op: 'assign', cluster: c.id, person_id: value === NOBODY ? null : Number(value) };
    if (value === NEW && !name.trim()) return;
    run(body, 'Identity saved');
    onDone();
  };
  return (
    <form onSubmit={submit} className="space-y-2 rounded-lg bg-surface-2 p-2">
      <Select label={`Person for ${c.label}`} size="sm" value={value} onValueChange={setValue} options={options} className="w-full" />
      {value === NEW && (
        <Input aria-label="Person’s name" placeholder="Actor’s name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
      )}
      <div className="flex justify-end gap-2">
        <Button type="button" size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" size="sm" variant="primary">
          Save
        </Button>
      </div>
    </form>
  ); // prettier-ignore
}

function RenameForm({
  movieId,
  c,
  onDone,
}: {
  movieId: number;
  c: FaceCluster;
  onDone: () => void;
}) {
  const run = useEditAction(movieId);
  const [name, setName] = useState(c.character ?? '');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    run({ op: 'rename', cluster: c.id, name: name.trim() }, 'Character name saved');
    onDone();
  };
  return (
    <form onSubmit={submit} className="flex items-center gap-2 rounded-lg bg-surface-2 p-2">
      <Input
        aria-label={`Character name for ${c.label}`}
        placeholder="Character name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        autoFocus
        className="flex-1"
      />
      <Button type="submit" size="sm" variant="primary">
        Save
      </Button>
      <Button type="button" size="sm" variant="ghost" onClick={onDone}>
        Cancel
      </Button>
    </form>
  );
}

function SplitDialog({
  movieId,
  clusterId,
  others,
  onClose,
}: {
  movieId: number;
  clusterId: number;
  others: FaceCluster[];
  onClose: () => void;
}) {
  const q = useFaceCluster(movieId, clusterId);
  const run = useEditAction(movieId);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [into, setInto] = useState<string>('new');
  const toggle = (id: number) =>
    setPicked((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const submit = () => {
    if (!picked.size) return;
    run(
      { op: 'split', tracks: [...picked], into: into === 'new' ? null : Number(into) },
      `Moved ${picked.size} shot${picked.size === 1 ? '' : 's'}`,
    );
    onClose();
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        size="lg"
        title={`Split ${q.data?.label ?? 'face group'}`}
        description="Pick the faces that are someone else, then move them to a new group or to another person’s group."
        footer={
          <>
            <Select
              label="Move to"
              size="sm"
              value={into}
              onValueChange={setInto}
              options={[
                { value: 'new', label: 'A new group' },
                ...others.slice(0, 40).map((o) => ({ value: String(o.id), label: o.label })),
              ]}
              className="w-56"
            />
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" disabled={!picked.size} onClick={submit}>
              <Scissors /> Move {picked.size || ''}
            </Button>
          </>
        }
      >
        {q.isLoading || !q.data ? (
          <Skeleton className="h-48" />
        ) : (
          <ul className="grid grid-cols-4 gap-2 sm:grid-cols-6" aria-label="Faces in this group">
            {q.data.tracks.map((t) => (
              <li key={t.track_id}>
                <button
                  type="button"
                  aria-pressed={picked.has(t.track_id)}
                  onClick={() => toggle(t.track_id)}
                  className={cn(
                    'block w-full rounded-lg p-0.5 ring-2 ring-transparent focus-visible:outline-none focus-visible:ring-accent',
                    picked.has(t.track_id) && 'ring-bad',
                  )}
                  title={`${formatTimecode(t.start_s)}–${formatTimecode(t.end_s)}`}
                >
                  <img
                    src={t.thumb_url ?? ''}
                    alt={`Face at ${formatTimecode(t.start_s)}${picked.has(t.track_id) ? ', selected' : ''}`}
                    loading="lazy"
                    className="aspect-square w-full rounded-md object-cover"
                  />
                  <span className="mt-0.5 block font-mono text-2xs tabular-nums text-ink-subtle">
                    {formatTimecode(t.start_s)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  );
}

function EditHistory({ movieId, stale }: { movieId: number; stale: number }) {
  const q = useFaceEdits(movieId);
  const { undo } = useFaceEditing(movieId);
  const edits = q.data?.edits ?? [];
  if (!edits.length) return null;
  return (
    <details className="mb-4 rounded-lg bg-surface-1 p-3 ring-1 ring-border">
      <summary className="cursor-pointer text-sm text-ink-muted">
        <History aria-hidden className="mr-1 inline size-4" />
        Corrections ({edits.length})
        {stale > 0 && <span className="ml-2 text-warn">{stale} no longer apply</span>}
      </summary>
      <ul className="mt-2 space-y-1">
        {[...edits].reverse().map((e) => (
          <li key={e.id} className="flex items-center gap-2 text-sm">
            <span className={cn('flex-1', e.applied === false && 'text-ink-subtle line-through')}>
              {e.summary ?? e.op}
              {e.applied === false && e.reason ? ` (${e.reason})` : ''}
            </span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() =>
                undo.mutate(e.id, {
                  onSuccess: () => toast.success('Correction undone'),
                  onError: (err) => toast.error('Could not undo', { description: err.message }),
                })
              }
            >
              <Undo2 /> Undo
            </Button>
          </li>
        ))}
      </ul>
    </details>
  );
}
