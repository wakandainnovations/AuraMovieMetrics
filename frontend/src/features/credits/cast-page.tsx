import { getRouteApi } from '@tanstack/react-router';
import {
  AlertTriangle,
  Check,
  Eye,
  Pencil,
  Plus,
  RotateCcw,
  ScanText,
  Search,
  Users,
  X,
} from 'lucide-react';
import { useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { FacesSection } from '@/features/faces/cluster-review';

import { PeopleSection } from './people-section';
import {
  Avatar,
  Badge,
  Button,
  Card,
  EmptyState,
  IconButton,
  Input,
  Kbd,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Select,
  Skeleton,
  toast,
} from '@/components/ui';
import {
  ApiError,
  useAddCredit,
  useCredits,
  usePatchCredit,
  type Credit,
  type CreditPatch,
  type CreditsResponse,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode, languageName } from '@/lib/format';

const route = getRouteApi('/movies/$movieId/cast');

const SOURCE_BADGE: Partial<
  Record<string, { label: string; tone: 'info' | 'accent' | 'ok'; hint: string }>
> = {
  ocr: { label: 'OCR', tone: 'info', hint: 'Read on the film’s credit cards' },
  tmdb: { label: 'TMDB', tone: 'accent', hint: 'Listed on TMDB' },
  manual: { label: 'Manual', tone: 'ok', hint: 'Entered or corrected by a person' },
};

const STATUS: Record<string, { label: string; tone: 'warn' | 'ok' | 'neutral' | 'bad' } | null> = {
  auto: null,
  confirmed: { label: 'Confirmed', tone: 'ok' },
  conflict: { label: 'Conflict', tone: 'warn' },
  unverified: { label: 'Unverified', tone: 'neutral' },
  rejected: { label: 'Rejected', tone: 'bad' },
};

/** Hidden unless "Show unverified" is on: OCR-only end-crawl readings and rejected credits. */
const isQuiet = (c: Credit) => c.status === 'unverified' || c.status === 'rejected';

/** /movies/:id/cast: credits from OCR + TMDB with inline confirm / reject / edit. */
export function CastCrewPage() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const q = useCredits(id);
  const [filter, setFilter] = useState('');
  const [showQuiet, setShowQuiet] = useState(false);
  const [adding, setAdding] = useState(false);

  const view = useMemo(() => {
    const d = q.data;
    if (!d) return [];
    const needle = filter.trim().toLowerCase();
    return d.groups
      .map((g) => ({
        ...g,
        hidden: g.credits.filter(isQuiet).length,
        credits: g.credits.filter(
          (c) =>
            (showQuiet || !isQuiet(c)) &&
            (!needle ||
              `${c.name} ${c.character ?? ''} ${roleLabel(d, c.role)}`
                .toLowerCase()
                .includes(needle)),
        ),
      }))
      .filter((g) => g.credits.length > 0);
  }, [q.data, filter, showQuiet]);

  if (q.isError)
    return (
      <Page>
        <EmptyState
          icon={<Users />}
          title="Credits unavailable"
          description={q.error instanceof ApiError ? q.error.message : 'Could not load credits.'}
        />
      </Page>
    );
  const d = q.data;
  const quiet = (d?.counts.unverified ?? 0) + (d?.counts.rejected ?? 0);
  return (
    <Page wide>
      <PageHeader
        eyebrow="Cast & Crew"
        title="Cast & Crew"
        description="Who is on screen and who made the film: faces matched to the cast, and credits read from the title cards (OCR) and matched to TMDB. Correct anything; your decisions survive re-analysis."
        actions={
          <Button variant="outline" onClick={() => setAdding((v) => !v)} aria-expanded={adding}>
            <Plus /> Add credit
          </Button>
        }
      />
      {d && <MovieFacts d={d} />}
      {adding && d && <AddCreditForm movieId={id} d={d} onDone={() => setAdding(false)} />}
      <PeopleSection movieId={id} />
      <FacesSection movieId={id} />

      <div role="search" className="mt-6 flex flex-wrap items-center gap-3">
        <Input
          type="search"
          aria-label="Filter people"
          placeholder="Filter by name, character or role"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          leading={<Search />}
          className="w-72"
        />
        <label className="inline-flex items-center gap-2 text-sm text-ink-muted">
          <input
            type="checkbox"
            className="size-4 accent-[rgb(var(--accent))]"
            checked={showQuiet}
            onChange={(e) => setShowQuiet(e.target.checked)}
          />
          Show unverified and rejected ({quiet})
        </label>
        {d && (d.counts.conflict ?? 0) > 0 && (
          <Badge tone="warn">
            <AlertTriangle aria-hidden /> {d.counts.conflict} to review
          </Badge>
        )}
        <p className="ml-auto text-xs text-ink-subtle">
          Focus a person, then <Kbd>C</Kbd> confirm · <Kbd>X</Kbd> reject · <Kbd>E</Kbd> edit
        </p>
      </div>

      {q.isLoading ? (
        <div className="mt-8 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 9 }, (_, i) => (
            <Skeleton key={i} className="h-20" />
          ))}
        </div>
      ) : view.length === 0 ? (
        <EmptyState
          className="mt-10"
          icon={<Users />}
          title={d?.counts.total ? 'No one matches' : 'No credits yet'}
          description={
            d?.counts.total
              ? 'Try another filter, or show unverified credits.'
              : 'Credits appear once the credits stages of the analysis have run.'
          }
        />
      ) : (
        d && (
          <div className="mt-8 space-y-10">
            {view.map((g) => (
              <section key={g.id} aria-labelledby={`group-${g.id}`}>
                <h2
                  id={`group-${g.id}`}
                  className="mb-3 flex items-baseline gap-2 font-display text-lg font-semibold"
                >
                  {g.label}
                  <span className="tabular text-sm font-normal text-ink-subtle">
                    {g.credits.length}
                  </span>
                </h2>
                <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                  {g.credits.map((c) => (
                    <li key={c.id}>
                      <CreditCard movieId={id} c={c} d={d} />
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        )
      )}
    </Page>
  );
}

function roleLabel(d: CreditsResponse, role: string) {
  return d.roles.find((r) => r.id === role)?.label ?? role;
}

function MovieFacts({ d }: { d: CreditsResponse }) {
  const m = d.movie;
  if (!m.tmdb_id)
    return (
      <p className="mt-4 text-sm text-ink-muted">
        Not matched on TMDB: credits come from the credit cards only.
      </p>
    );
  return (
    <div className="mt-6 flex gap-4">
      {m.poster_url && (
        <img
          src={m.poster_url}
          alt={`${m.title} poster`}
          className="h-28 w-[75px] shrink-0 rounded-lg object-cover ring-1 ring-border"
        />
      )}
      <dl className="grid content-start gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
        <dt className="text-ink-subtle">TMDB</dt>
        <dd className="tabular">
          #{m.tmdb_id}
          {m.release_date && ` · released ${m.release_date}`}
          {m.original_language && ` · ${languageName(m.original_language)}`}
        </dd>
        {m.genres.length > 0 && (
          <>
            <dt className="text-ink-subtle">Genres</dt>
            <dd>{m.genres.join(', ')}</dd>
          </>
        )}
        {m.keywords.length > 0 && (
          <>
            <dt className="text-ink-subtle">Keywords</dt>
            <dd className="max-w-3xl text-ink-muted">{m.keywords.slice(0, 12).join(', ')}</dd>
          </>
        )}
      </dl>
    </div>
  );
}

function CreditCard({ movieId, c, d }: { movieId: number; c: Credit; d: CreditsResponse }) {
  const patch = usePatchCredit(movieId);
  const [editing, setEditing] = useState(false);
  const ref = useRef<HTMLElement>(null);
  const status = STATUS[c.status];
  const sources = c.sources.filter((s) => s in SOURCE_BADGE);
  const send = (body: CreditPatch, done?: string) =>
    patch.mutate(
      { id: c.id, body },
      {
        onSuccess: () => {
          if (done) toast.success(done);
          setEditing(false);
          ref.current?.focus();
        },
        onError: (e) => toast.error('Could not save', { description: e.message }),
      },
    );
  const onKey = (e: KeyboardEvent) => {
    if (e.target !== e.currentTarget || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === 'c') send({ action: 'confirm' }, `Confirmed ${c.name}`);
    else if (k === 'x') send({ action: 'reject' }, `Rejected ${c.name}`);
    else if (k === 'e') setEditing(true);
    else return;
    e.preventDefault();
  };
  const role = roleLabel(d, c.role);
  const pct = c.confidence != null ? Math.round(c.confidence * 100) : null;
  return (
    <Card
      ref={ref as never}
      tabIndex={0}
      onKeyDown={onKey}
      aria-label={`${c.name}, ${role}${c.character ? ` as ${c.character}` : ''}`}
      className={cn(
        'flex h-full gap-3 p-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-fg',
        c.status === 'conflict' && 'ring-warn/60',
        c.status === 'rejected' && 'opacity-60',
      )}
    >
      <Avatar name={c.name} src={c.person?.photo_url ?? null} size={52} />
      <div className="min-w-0 flex-1">
        {editing ? (
          <EditForm c={c} d={d} onCancel={() => setEditing(false)} onSave={send} />
        ) : (
          <>
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <p
                  className={cn('truncate font-medium', c.status === 'rejected' && 'line-through')}
                >
                  {c.name}
                </p>
                <p className="truncate text-sm text-ink-muted">
                  {c.character ? `as ${c.character}` : role}
                  {c.song && ` · “${c.song}”`}
                </p>
              </div>
              <div className="-mr-1 -mt-1 flex shrink-0">
                {c.status === 'rejected' ? (
                  <IconButton
                    label="Restore"
                    size="sm"
                    onClick={() => send({ action: 'restore' }, `Restored ${c.name}`)}
                  >
                    <RotateCcw />
                  </IconButton>
                ) : (
                  <>
                    {c.status !== 'confirmed' && (
                      <IconButton
                        label="Confirm"
                        shortcut="C"
                        size="sm"
                        onClick={() => send({ action: 'confirm' }, `Confirmed ${c.name}`)}
                      >
                        <Check />
                      </IconButton>
                    )}
                    <IconButton
                      label="Reject"
                      shortcut="X"
                      size="sm"
                      onClick={() => send({ action: 'reject' }, `Rejected ${c.name}`)}
                    >
                      <X />
                    </IconButton>
                  </>
                )}
                <IconButton label="Edit" shortcut="E" size="sm" onClick={() => setEditing(true)}>
                  <Pencil />
                </IconButton>
              </div>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {c.character && (
                <span className="text-2xs uppercase tracking-wide text-ink-subtle">{role}</span>
              )}
              {sources.map((s) => {
                const b = SOURCE_BADGE[s];
                return b ? (
                  <Badge key={s} size="sm" tone={b.tone} title={b.hint}>
                    {b.label}
                  </Badge>
                ) : null;
              })}
              {status && (
                <Badge size="sm" tone={status.tone}>
                  {c.status === 'conflict' && <AlertTriangle aria-hidden />}
                  {status.label}
                </Badge>
              )}
              {pct != null && <span className="tabular text-2xs text-ink-subtle">{pct}% sure</span>}
              <WhyPopover c={c} />
            </div>
            {c.conflict && c.status === 'conflict' && (
              <p className="mt-2 text-xs text-warn">
                Credit cards say {c.conflict.ocr.join(', ')}; TMDB says {c.conflict.tmdb.join(', ')}
                .
              </p>
            )}
          </>
        )}
      </div>
    </Card>
  );
}

function WhyPopover({ c }: { c: Credit }) {
  const ev = c.ocr?.evidence ?? [];
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="inline-flex items-center gap-1 rounded text-2xs text-ink-subtle underline-offset-2 hover:text-ink hover:underline"
          aria-label={`Why: evidence for ${c.name}`}
        >
          <Eye className="size-3" aria-hidden /> Why
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-96 space-y-3">
        <p>{c.rationale ?? 'No rationale recorded.'}</p>
        {c.match_score != null && (
          <p className="text-xs text-ink-muted">Name match score {Math.round(c.match_score)}</p>
        )}
        {c.tmdb && c.tmdb.length > 0 && (
          <p className="text-xs text-ink-muted">
            TMDB: {c.tmdb.map((t) => t.job + (t.character ? ` (${t.character})` : '')).join(', ')}
          </p>
        )}
        {ev.slice(0, 3).map((e) => (
          <figure key={`${e.card}-${e.t}`} className="space-y-1">
            {e.frame_url && (
              <img
                src={e.frame_url}
                alt={`Credit card at ${formatTimecode(e.t)}: ${e.text}`}
                className="w-full rounded-md ring-1 ring-border"
                loading="lazy"
              />
            )}
            <figcaption className="flex items-center gap-1.5 text-xs text-ink-muted">
              <ScanText className="size-3.5" aria-hidden />
              <span className="tabular">{formatTimecode(e.t)}</span> “{e.text}”
              {e.label && <span className="text-ink-subtle">under “{e.label}”</span>}
            </figcaption>
          </figure>
        ))}
        <TrackRecordView c={c} />
      </PopoverContent>
    </Popover>
  );
}

function TrackRecordView({ c }: { c: Credit }) {
  const tr = c.track_record;
  if (!tr) return null;
  const rows = (
    [
      ['Acting', tr.acting],
      ['As lead', tr.as_lead],
      ['Directing', tr.director],
      ['Music', tr.music_director],
    ] as const
  ).flatMap(([label, v]) => (v && v.prior.films > 0 ? [[label, v.prior] as const] : []));
  if (!rows.length) return null;
  return (
    <div className="border-t border-border pt-2 text-xs">
      <p className="mb-1 text-ink-subtle">
        Track record before this film{tr.before ? ` (${tr.before})` : ''}
      </p>
      <ul className="space-y-0.5">
        {rows.map(([label, v]) => (
          <li key={label} className="tabular">
            {label}: {v.films} films
            {v.mean_rating != null && ` · avg ${v.mean_rating.toFixed(1)}/10`}
            {v.hit_rate != null && ` · ${Math.round(v.hit_rate * 100)}% hits`}
          </li>
        ))}
      </ul>
    </div>
  );
}

function EditForm({
  c,
  d,
  onCancel,
  onSave,
}: {
  c: Credit;
  d: CreditsResponse;
  onCancel: () => void;
  onSave: (b: CreditPatch, done?: string) => void;
}) {
  const uid = useId();
  const [name, setName] = useState(c.name);
  const [character, setCharacter] = useState(c.character ?? '');
  const [role, setRole] = useState(c.role);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    onSave(
      {
        action: 'edit',
        name: name.trim(),
        role,
        ...(role === 'actor' ? { character: character.trim() } : {}),
      },
      `Saved ${name.trim()}`,
    );
  };
  return (
    <form
      onSubmit={submit}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          onCancel();
        }
      }}
      className="space-y-2"
      aria-label={`Edit ${c.name}`}
    >
      <Input
        id={`${uid}-name`}
        aria-label="Name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        autoFocus
        invalid={!name.trim()}
      />
      <Select
        label="Role"
        size="sm"
        value={role}
        onValueChange={setRole}
        options={d.roles.map((r) => ({ value: r.id, label: r.label }))}
        className="w-full"
      />
      {role === 'actor' && (
        <Input
          aria-label="Character"
          placeholder="Character"
          value={character}
          onChange={(e) => setCharacter(e.target.value)}
        />
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" variant="primary">
          Save
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function AddCreditForm({
  movieId,
  d,
  onDone,
}: {
  movieId: number;
  d: CreditsResponse;
  onDone: () => void;
}) {
  const add = useAddCredit(movieId);
  const [name, setName] = useState('');
  const [role, setRole] = useState('actor');
  const [character, setCharacter] = useState('');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    add.mutate(
      {
        name: name.trim(),
        role,
        ...(role === 'actor' && character.trim() ? { character: character.trim() } : {}),
      },
      {
        onSuccess: (c) => {
          toast.success(`Added ${c.name}`);
          onDone();
        },
        onError: (err) => toast.error('Could not add', { description: err.message }),
      },
    );
  };
  return (
    <Card className="mt-6 p-4">
      <form
        onSubmit={submit}
        aria-label="Add a credit"
        className="flex flex-wrap items-end gap-3"
        onKeyDown={(e) => e.key === 'Escape' && onDone()}
      >
        <Input
          aria-label="Name"
          placeholder="Name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          autoFocus
          className="w-64"
        />
        <Select
          label="Role"
          value={role}
          onValueChange={setRole}
          options={d.roles.map((r) => ({ value: r.id, label: r.label }))}
          className="w-56"
        />
        {role === 'actor' && (
          <Input
            aria-label="Character"
            placeholder="Character (optional)"
            value={character}
            onChange={(e) => setCharacter(e.target.value)}
            className="w-56"
          />
        )}
        <Button type="submit" variant="primary" loading={add.isPending} disabled={!name.trim()}>
          Add
        </Button>
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </form>
    </Card>
  );
}
