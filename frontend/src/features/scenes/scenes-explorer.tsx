import { Link, getRouteApi, useNavigate } from '@tanstack/react-router';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  Clapperboard,
  Grid3x3,
  List,
  Music,
  Pause,
  Play,
  Search,
  Smile,
  Swords,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Badge,
  Button,
  DataTable,
  EmotionChip,
  EmptyState,
  IconButton,
  Input,
  Meter,
  Select,
  Skeleton,
  type Column,
  type SortState,
} from '@/components/ui';
import { EMOTION_BY_ID, type EmotionFamilyId } from '@/design/emotions';
import { ApiError, useMovie, useScenesTable, type MovieDetail, type SceneRow } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatSpan, formatTimecode } from '@/lib/format';

import { useThumbIndex } from '@/features/timeline/media-data';
import { thumbAt, type ThumbIndex } from '@/features/timeline/thumbnails';
import { useElementWidth } from '@/features/report/report-utils';

import {
  FLAGS,
  SCORE_KEYS,
  SCORE_LABEL,
  filterScenes,
  hasFilters,
  scoreOf,
  type Flag,
  type ScenesPatch,
  type ScenesSearch,
  type ScoreKey,
  type SortKey,
} from './scene-filters';

const route = getRouteApi('/movies/$movieId/scenes');
const ANY = '__any';
const FLAG_META: Record<Flag, { label: string; icon: typeof Music }> = {
  song: { label: 'Song', icon: Music },
  fight: { label: 'Fight', icon: Swords },
  comedy: { label: 'Comedy', icon: Smile },
};
const nuanceProp = (n: string | null | undefined) => (n ? { nuance: n } : {});
const pretty = (s: string) => s.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());

/** /movies/:id/scenes: every scene, filterable, with a mini player preview. */
export function ScenesPage() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/movies/$movieId/scenes' });
  const q = useScenesTable(id);
  const movie = useMovie(id).data;
  const thumbs = useThumbIndex(movie).data ?? null;
  const [hover, setHover] = useState<SceneRow | null>(null);

  const set = (patch: ScenesPatch, replace = true) =>
    void navigate({
      search: (s: ScenesSearch) => clean({ ...s, ...patch } as ScenesSearch),
      replace,
    });

  const rows = useMemo(() => (q.data ? filterScenes(q.data.rows, search) : []), [q.data, search]);
  const selected = q.data?.rows.find((r) => r.idx + 1 === search.sel) ?? null;
  const preview = hover ?? selected ?? rows[0] ?? null;

  if (q.isError)
    return (
      <Page>
        <EmptyState
          icon={<Clapperboard />}
          title="Scenes unavailable"
          description={q.error instanceof ApiError ? q.error.message : 'Could not load scenes.'}
        />
      </Page>
    );
  const d = q.data;
  const view = search.view ?? 'table';
  return (
    <Page wide>
      <PageHeader
        eyebrow="Scenes"
        title="Scenes Explorer"
        description="Every scene with its types, emotions and scores. Filter and sort, hover or select a scene to preview it, and open it in the Screening Room."
      />
      {!d ? (
        <div className="mt-8 grid gap-6 xl:grid-cols-[1fr_420px]">
          <Skeleton className="h-[560px]" />
          <Skeleton className="h-[420px]" />
        </div>
      ) : (
        <>
          <Filters d={d} search={search} set={set} shown={rows.length} />
          <div className="mt-4 grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_420px]">
            <div className="min-w-0">
              {view === 'table' ? (
                <SceneTable
                  rows={rows}
                  search={search}
                  set={set}
                  selectedIdx={selected?.idx ?? null}
                  onActive={setHover}
                />
              ) : (
                <SceneGrid
                  rows={rows}
                  thumbs={thumbs}
                  selectedIdx={selected?.idx ?? null}
                  onActive={setHover}
                  onSelect={(r) => set({ sel: r.idx + 1 }, false)}
                />
              )}
            </div>
            <aside
              aria-label="Scene preview"
              className="sticky top-20"
              onPointerLeave={() => setHover(null)}
            >
              {preview ? (
                <Preview
                  movieId={id}
                  movie={movie}
                  row={preview}
                  autoplay={hover != null || selected != null}
                />
              ) : (
                <EmptyState
                  icon={<Clapperboard />}
                  title="No scene"
                  description="No scene matches the filters."
                />
              )}
            </aside>
          </div>
        </>
      )}
    </Page>
  );
}

function clean(s: ScenesSearch): ScenesSearch {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(s))
    if (v !== undefined && v !== '' && !(Array.isArray(v) && !v.length)) out[k] = v;
  return out as ScenesSearch;
}

// ---------------------------------------------------------------------------------------------
function Filters({
  d,
  search,
  set,
  shown,
}: {
  d: NonNullable<ReturnType<typeof useScenesTable>['data']>;
  search: ScenesSearch;
  set: (p: ScenesPatch) => void;
  shown: number;
}) {
  const nuances = search.fam ? (d.facets.nuances[search.fam] ?? []) : [];
  const flags = search.flag ?? [];
  return (
    <div role="search" aria-label="Filter scenes" className="mt-6 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Input
          type="search"
          aria-label="Search scenes"
          placeholder="Search summaries, places, people"
          defaultValue={search.q ?? ''}
          onChange={(e) => set({ q: e.target.value || undefined })}
          leading={<Search />}
          className="w-64"
        />
        <Select
          label="Scene type"
          size="sm"
          value={search.type ?? ANY}
          onValueChange={(v) => set({ type: v === ANY ? undefined : v })}
          options={[{ value: ANY, label: 'Any type' }, ...d.facets.types.map((t) => ({ value: t.type, label: t.label }))]}
          className="w-48"
        />
        <Select
          label="Emotion family"
          size="sm"
          value={search.fam ?? ANY}
          onValueChange={(v) => set({ fam: v === ANY ? undefined : v, nu: undefined })}
          options={[{ value: ANY, label: 'Any emotion' }, ...d.facets.families.map((f) => ({ value: f, label: EMOTION_BY_ID[f]?.label ?? pretty(f) }))]}
          className="w-44"
        />
        <Select
          label="Nuance"
          size="sm"
          value={search.nu ?? ANY}
          onValueChange={(v) => set({ nu: v === ANY ? undefined : v })}
          options={[{ value: ANY, label: search.fam ? 'Any nuance' : 'Pick a family first' }, ...nuances.map((n) => ({ value: n, label: pretty(n) }))]}
          className="w-44"
        />
        <div role="radiogroup" aria-label="Whose emotion" className="inline-flex rounded-lg bg-surface-2 p-0.5 text-xs">
          {(['audience', 'expressed'] as const).map((sd) => (
            <button
              key={sd}
              type="button"
              role="radio"
              aria-checked={(search.side ?? 'audience') === sd}
              onClick={() => set({ side: sd === 'audience' ? undefined : sd })}
              className="rounded-md px-2.5 py-1 text-ink-muted aria-checked:bg-surface-3 aria-checked:text-ink"
            >
              {sd === 'audience' ? 'Audience feels' : 'On screen'}
            </button>
          ))}
        </div>
        <Select
          label="Character"
          size="sm"
          value={search.char ? String(search.char) : ANY}
          onValueChange={(v) => set({ char: v === ANY ? undefined : Number(v) })}
          options={[{ value: ANY, label: 'Anyone' }, ...d.facets.characters.map((c) => ({ value: String(c.id), label: `${c.name} (${c.scenes})` }))]}
          className="w-48"
        />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {FLAGS.map((f) => {
          const M = FLAG_META[f];
          const on = flags.includes(f);
          return (
            <button
              key={f}
              type="button"
              aria-pressed={on}
              onClick={() => set({ flag: on ? flags.filter((x) => x !== f) : [...flags, f] })}
              className="inline-flex h-8 items-center gap-1.5 rounded-full border border-border px-3 text-xs text-ink-muted transition-colors hover:text-ink aria-pressed:border-accent aria-pressed:bg-accent/15 aria-pressed:text-ink"
            >
              <M.icon className="size-3.5" aria-hidden /> {M.label}
            </button>
          );
        })}
        <span className="mx-1 h-5 w-px bg-border" aria-hidden />
        <Select
          label="Score to filter on"
          size="sm"
          value={search.score ?? 'emotion'}
          onValueChange={(v) => set({ score: v === 'emotion' ? undefined : (v as ScoreKey) })}
          options={SCORE_KEYS.map((k) => ({ value: k, label: SCORE_LABEL[k] }))}
          className="w-40"
        />
        <ScoreBound key={`min-${search.min ?? ''}`} which="min" value={search.min} set={set} />
        <span className="text-ink-subtle" aria-hidden>–</span>
        <ScoreBound key={`max-${search.max ?? ''}`} which="max" value={search.max} set={set} />
        {hasFilters(search) && (
          <Button size="sm" variant="ghost" onClick={() => set({ type: undefined, fam: undefined, nu: undefined, side: undefined, char: undefined, flag: undefined, score: undefined, min: undefined, max: undefined, q: undefined })}>
            <X /> Clear
          </Button>
        )}
        <p className="ml-auto text-sm text-ink-muted" aria-live="polite">
          <span className="tabular font-mono text-ink">{shown}</span> of {d.rows.length} scenes
        </p>
        <div role="radiogroup" aria-label="View" className="inline-flex rounded-lg bg-surface-2 p-0.5">
          {(['table', 'grid'] as const).map((v) => (
            <IconButton
              key={v}
              role="radio"
              aria-checked={(search.view ?? 'table') === v}
              label={v === 'table' ? 'Table view' : 'Grid view'}
              size="sm"
              onClick={() => set({ view: v === 'table' ? undefined : v })}
              className="aria-checked:bg-surface-3 aria-checked:text-ink"
            >
              {v === 'table' ? <List /> : <Grid3x3 />}
            </IconButton>
          ))}
        </div>
      </div>
    </div>
  );
} // prettier-ignore

/** A score bound, committed to the URL on Enter or blur (keyed by the URL value, so it resets). */
function ScoreBound({ which, value, set }: { which: 'min' | 'max'; value: number | undefined; set: (p: ScenesPatch) => void }) {
  const [v, setV] = useState(value?.toString() ?? '');
  const commit = () => {
    const n = Number(v);
    set({ [which]: v.trim() === '' || !Number.isFinite(n) ? undefined : Math.max(0, Math.min(100, n)) });
  };
  return (
    <Input aria-label={which === 'min' ? 'Minimum score' : 'Maximum score'} placeholder={which} inputMode="numeric" value={v}
      onChange={(e) => setV(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === 'Enter' && commit()} className="w-20" />
  );
} // prettier-ignore

// ---------------------------------------------------------------------------------------------
const scoreCell = (v: number | null) => (
  <span className={cn('tabular font-mono', v == null ? 'text-ink-subtle' : 'text-ink')}>{v == null ? '—' : v.toFixed(0)}</span>
); // prettier-ignore

function FamilyCell({ r }: { r: SceneRow }) {
  const f = r.audience.family;
  return f && f in EMOTION_BY_ID ? (
    <EmotionChip
      family={f as EmotionFamilyId}
      {...nuanceProp(r.audience.nuance)}
      size="sm"
      hideValue
    />
  ) : (
    <span className="text-ink-subtle">—</span>
  );
}

function SceneTable({
  rows,
  search,
  set,
  selectedIdx,
  onActive,
}: {
  rows: SceneRow[];
  search: ScenesSearch;
  set: (p: ScenesPatch, replace?: boolean) => void;
  selectedIdx: number | null;
  onActive: (r: SceneRow) => void;
}) {
  // sized to sit beside the 420px preview; people and the other scores are in the preview
  const columns: Column<SceneRow>[] = [
    { id: 'idx', header: '#', width: '44px', sortValue: (r) => r.idx, cell: (r) => <span className="tabular font-mono text-ink-muted">S{r.idx + 1}</span> },
    { id: 'time', header: 'Time', width: '76px', cell: (r) => (
      <span className="tabular font-mono text-xs text-ink-muted">{formatTimecode(r.start_s)}<span className="block text-ink-subtle">{formatSpan(r.duration_s)}</span></span>
    ) },
    { id: 'types', header: 'Type', width: 'minmax(110px, 1.2fr)', cell: (r) => (
      <div className="flex min-w-0 items-center gap-1">
        {r.types[0] && <Badge size="sm" tone="outline" className="min-w-0 truncate" title={r.types.map((t) => `${t.label} ${Math.round(t.confidence * 100)}%`).join(', ')}>{r.types[0].label}</Badge>}
        {r.types.length > 1 && <span className="shrink-0 text-2xs text-ink-subtle">+{r.types.length - 1}</span>}
      </div>
    ) },
    { id: 'family', header: 'Audience', width: 'minmax(110px, 1fr)', cell: (r) => <FamilyCell r={r} /> },
    { id: 'engagement', header: 'Eng.', width: '52px', align: 'right', sortValue: (r) => r.engagement.mean, cell: (r) => scoreCell(r.engagement.mean) },
    { id: 'emotion', header: 'Emo.', width: '52px', align: 'right', sortValue: (r) => r.scores.emotion, cell: (r) => scoreCell(r.scores.emotion) },
    { id: 'rubric', header: 'Rub.', width: '52px', align: 'right', sortValue: (r) => r.scores.rubric, cell: (r) => scoreCell(r.scores.rubric) },
    { id: 'flags', header: 'Flags', width: '64px', cell: (r) => (
      <span className="flex items-center gap-1 text-ink-muted">
        {FLAGS.filter((f) => r.flags[f]).map((f) => { const M = FLAG_META[f]; return <M.icon key={f} className="size-3.5" aria-label={M.label} />; })}
        {r.scores.drag && <Badge size="sm" tone="warn">drag</Badge>}
      </span>
    ) },
  ]; // prettier-ignore
  const sort: SortState = search.sort
    ? { id: search.sort, dir: search.dir ?? (search.sort === 'idx' ? 'asc' : 'desc') }
    : { id: 'idx', dir: 'asc' };
  return (
    <DataTable
      label="Scenes"
      rows={rows}
      columns={columns}
      rowKey={(r) => r.idx}
      rowHeight={56}
      height="calc(100vh - 300px)"
      sort={sort}
      onSortChange={(s) => set({ sort: s && s.id !== 'idx' ? (s.id as SortKey) : undefined, dir: s && !(s.id === 'idx' && s.dir === 'asc') ? s.dir : undefined })}
      onRowClick={(r) => set({ sel: r.idx + 1 }, false)}
      onRowActive={onActive}
      selectedKey={selectedIdx}
      empty={<p className="text-sm text-ink-muted">No scene matches these filters.</p>}
    />
  ); // prettier-ignore
}

// ---------------------------------------------------------------------------------------------
export function SceneThumb({
  index,
  t,
  width,
  className,
}: {
  index: ThumbIndex | null;
  t: number;
  width: number;
  className?: string;
}) {
  const th = index ? thumbAt(index, t) : null;
  if (!th)
    return (
      <div
        className={cn('bg-surface-3', className)}
        style={{ width, height: (width * 9) / 16 }}
        aria-hidden
      />
    );
  const k = width / th.w;
  return (
    <div className={cn('overflow-hidden bg-surface-3', className)} style={{ width, height: th.h * k }} aria-hidden>
      <div className="origin-top-left" style={{ width: th.w, height: th.h, backgroundImage: `url(${th.url})`, backgroundPosition: `-${th.x}px -${th.y}px`, transform: `scale(${k})` }} />
    </div>
  ); // prettier-ignore
}

const CARD_H = 228;

function SceneGrid({
  rows,
  thumbs,
  selectedIdx,
  onActive,
  onSelect,
}: {
  rows: SceneRow[];
  thumbs: ThumbIndex | null;
  selectedIdx: number | null;
  onActive: (r: SceneRow) => void;
  onSelect: (r: SceneRow) => void;
}) {
  const [wrap, width] = useElementWidth<HTMLDivElement>(900);
  const scroll = useRef<HTMLDivElement>(null);
  const cols = Math.max(1, Math.floor(width / 220));
  const nRows = Math.ceil(rows.length / cols);
  // eslint-disable-next-line react-hooks/incompatible-library
  const virt = useVirtualizer({
    count: nRows,
    getScrollElement: () => scroll.current,
    estimateSize: () => CARD_H + 12,
    overscan: 3,
  });
  const cardW = width / cols - 12;
  if (!rows.length)
    return (
      <p className="rounded-2xl bg-surface-1 p-4 text-sm text-ink-muted ring-1 ring-border">
        No scene matches these filters.
      </p>
    );
  return (
    <div ref={wrap}>
      <div ref={scroll} role="list" aria-label="Scenes" aria-rowcount={nRows} className="overflow-y-auto" style={{ maxHeight: 'calc(100vh - 300px)' }}>
        <div className="relative" style={{ height: virt.getTotalSize() }}>
          {virt.getVirtualItems().map((v) => (
            <div key={v.key} className="absolute inset-x-0 grid gap-3" style={{ transform: `translateY(${v.start}px)`, gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}>
              {rows.slice(v.index * cols, v.index * cols + cols).map((r) => (
                <button
                  key={r.idx}
                  type="button"
                  role="listitem"
                  aria-current={selectedIdx === r.idx || undefined}
                  onClick={() => onSelect(r)}
                  onFocus={() => onActive(r)}
                  onPointerEnter={() => onActive(r)}
                  className="flex flex-col overflow-hidden rounded-2xl border border-border bg-surface-1 text-left transition-colors hover:border-border-strong aria-[current]:border-accent"
                  style={{ height: CARD_H }}
                >
                  <SceneThumb index={thumbs} t={(r.start_s + r.end_s) / 2} width={cardW} />
                  <span className="sr-only">Scene {r.idx + 1}</span>
                  <div className="flex min-h-0 flex-1 flex-col gap-1.5 p-3">
                    <p className="flex items-center justify-between gap-2 text-xs">
                      <span className="tabular font-mono text-ink">S{r.idx + 1} · {formatTimecode(r.start_s)}</span>
                      <span className="tabular font-mono text-ink-muted">{r.scores.emotion?.toFixed(0) ?? '—'}</span>
                    </p>
                    <p className="truncate text-sm font-medium text-ink">{r.types[0]?.label ?? 'Scene'}</p>
                    <FamilyCell r={r} />
                    <p className="line-clamp-2 text-2xs text-ink-subtle">{r.summary}</p>
                  </div>
                </button>
              ))}
            </div>
          ))}
        </div>
      </div>
    </div>
  ); // prettier-ignore
}

// ---------------------------------------------------------------------------------------------
function Preview({
  movieId,
  movie,
  row,
  autoplay,
}: {
  movieId: number;
  movie: MovieDetail | undefined;
  row: SceneRow;
  autoplay: boolean;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(true);
  const src = movie?.media.proxy ?? null;

  useEffect(() => {
    const v = ref.current;
    if (!v || !src) return;
    const start = () => {
      v.currentTime = row.start_s + 0.05;
      if (autoplay) void v.play().catch(() => setPlaying(false));
    };
    if (v.readyState >= 1) start();
    else v.addEventListener('loadedmetadata', start, { once: true });
    const loop = () => {
      if (v.currentTime >= row.end_s) v.currentTime = row.start_s + 0.05;
    };
    v.addEventListener('timeupdate', loop);
    return () => {
      v.removeEventListener('timeupdate', loop);
      v.removeEventListener('loadedmetadata', start);
    };
  }, [row.idx, row.start_s, row.end_s, src, autoplay]);

  const toggle = () => {
    const v = ref.current;
    if (!v) return;
    if (v.paused) void v.play().catch(() => undefined);
    else v.pause();
  };
  const s = row.scores;
  return (
    <div className="overflow-hidden rounded-2xl border border-border bg-surface-1">
      <div className="relative aspect-video bg-black">
        {src ? (
          <video
            ref={ref}
            src={src}
            muted={muted}
            playsInline
            preload="metadata"
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            className="size-full object-contain"
            aria-label={`Preview of scene ${row.idx + 1}`}
          />
        ) : (
          <div className="grid size-full place-items-center text-sm text-ink-subtle">No proxy video yet</div>
        )}
        {src && (
          <div className="absolute inset-x-2 bottom-2 flex items-center gap-1">
            <IconButton label={playing ? 'Pause preview' : 'Play preview'} size="sm" onClick={toggle} className="glass">
              {playing ? <Pause /> : <Play />}
            </IconButton>
            <IconButton label={muted ? 'Unmute preview' : 'Mute preview'} size="sm" onClick={() => setMuted((m) => !m)} className="glass">
              {muted ? <VolumeX /> : <Volume2 />}
            </IconButton>
            <span className="tabular glass ml-auto rounded-md px-1.5 py-0.5 font-mono text-2xs text-ink">
              {formatTimecode(row.start_s)}–{formatTimecode(row.end_s)}
            </span>
          </div>
        )}
      </div>
      <div className="space-y-3 p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="font-display text-lg font-semibold">Scene {row.idx + 1}</h2>
            <p className="text-xs text-ink-muted">
              {[row.location, row.time_of_day, row.narrative && pretty(row.narrative)].filter(Boolean).join(' · ') || formatSpan(row.duration_s)}
            </p>
          </div>
          <Button asChild size="sm" variant="secondary">
            <Link to="/movies/$movieId/screening" params={{ movieId: String(movieId) }} search={{ scene: row.idx + 1 }}>
              <Clapperboard /> Open
            </Link>
          </Button>
        </div>
        <div className="flex flex-wrap gap-1">
          {row.types.map((t) => (
            <Badge key={t.type} size="sm" tone="outline">{t.label} <span className="tabular font-mono text-ink-subtle">{Math.round(t.confidence * 100)}%</span></Badge>
          ))}
        </div>
        {row.summary && <p className="text-sm leading-relaxed text-ink-muted">{row.summary}</p>}
        <dl className="grid grid-cols-2 gap-2 text-xs">
          {row.expressed.family && row.expressed.family in EMOTION_BY_ID && (
            <div><dt className="mb-1 text-ink-subtle">On screen</dt><dd><EmotionChip family={row.expressed.family} {...nuanceProp(row.expressed.nuance)} size="sm" hideValue /></dd></div>
          )}
          {row.audience.family && row.audience.family in EMOTION_BY_ID && (
            <div><dt className="mb-1 text-ink-subtle">Audience feels</dt><dd><EmotionChip family={row.audience.family} {...nuanceProp(row.audience.nuance)} size="sm" hideValue /></dd></div>
          )}
        </dl>
        <ul className="grid grid-cols-2 gap-x-4 gap-y-2">
          {(['emotion', 'engagement', 'rubric', 'craft', 'memorability', 'skippable'] as const).map((k) => {
            const v = scoreOf(row, k);
            return (
              <li key={k}>
                <Meter value={v ?? 0} size="sm" showLabel label={k === 'rubric' && s.rubric_label ? `Rubric (${s.rubric_label})` : SCORE_LABEL[k]} format={() => (v == null ? '—' : v.toFixed(0))} />
              </li>
            );
          })}
        </ul>
        {row.characters.length > 0 && (
          <p className="text-xs text-ink-muted"><span className="text-ink-subtle">On screen: </span>{row.characters.map((c) => c.name).join(', ')}</p>
        )}
      </div>
    </div>
  ); // prettier-ignore
}
