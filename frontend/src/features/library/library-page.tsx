import { getRouteApi, useNavigate } from '@tanstack/react-router';
import {
  ArrowDown,
  ArrowUp,
  Calendar,
  Filter,
  Inbox,
  Languages,
  LayoutGrid,
  List,
  Plus,
  Search,
  X,
} from 'lucide-react';
import { ToggleGroup } from 'radix-ui';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Button,
  DataTable,
  EmptyState,
  IconButton,
  Input,
  Kbd,
  ScoreRing,
  Select,
  type Column,
  type SortState,
} from '@/components/ui';
import { SetupBanner } from '@/features/settings/setup-banner';
import { useMovies, type MovieSort, type MovieSummary } from '@/lib/api';
import { formatRelative, formatRuntime, languageName } from '@/lib/format';
import { useUiStore } from '@/lib/store';

import { EmotionMix } from './emotion-mix';
import { movieHref } from './links';
import { MovieCard, MovieCardSkeleton } from './movie-card';
import { MoviePoster } from './movie-poster';
import { PartialNote } from './partial-film';
import { libraryRating } from './rating';
import { SORT_LABELS, toListParams, type LibrarySearch, type LibrarySearchPatch } from './search';
import { StatusBadge } from './status';
import { STATUS_META } from './status-meta';

const route = getRouteApi('/library');
const ALL = '__all';

export function LibraryPage() {
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/library' });
  const setSearch = (patch: LibrarySearchPatch) =>
    void navigate({ search: (prev: LibrarySearch) => clean({ ...prev, ...patch }), replace: true });

  const params = useMemo(() => toListParams(search), [search]);
  const { data, isPending, isError, error, isFetching, refetch } = useMovies(params);
  const view = search.view ?? 'grid';
  const openAnalyze = useUiStore((s) => s.setAnalyzeOpen);
  const filtered = !!(search.q || search.status || search.language || search.year);

  return (
    <Page>
      <PageHeader
        eyebrow="Library"
        title="Your screening slate"
        description="Every movie the virtual audience has watched or is watching. Open one for its report, or start a new analysis."
        actions={
          <Button variant="primary" onClick={() => openAnalyze(true)}>
            <Plus aria-hidden /> Analyze new movie
          </Button>
        }
      />

      <SetupBanner firstRun={data?.items.length === 0 && !filtered} />

      <Toolbar search={search} setSearch={setSearch} facets={data?.facets} />

      <div
        className="mt-2 flex h-6 items-center justify-between text-xs text-ink-subtle"
        aria-live="polite"
      >
        <span>
          {data
            ? `${data.total} ${data.total === 1 ? 'movie' : 'movies'}${filtered ? ' match' : ''}`
            : isPending
              ? 'Loading library…'
              : ''}
          {isFetching && data ? ' · updating…' : ''}
        </span>
        {filtered && (
          <Button
            variant="link"
            size="sm"
            className="text-xs"
            onClick={() =>
              setSearch({ q: undefined, status: undefined, language: undefined, year: undefined })
            }
          >
            Clear filters
          </Button>
        )}
      </div>

      <section className="mt-4" aria-label="Movies">
        {isError ? (
          <EmptyState
            icon={<Inbox />}
            title="Couldn’t load the library"
            description={`${error.message}. Is the backend running?`}
            action={<Button onClick={() => void refetch()}>Try again</Button>}
          />
        ) : isPending ? (
          <Grid>
            {Array.from({ length: 10 }, (_, i) => (
              <MovieCardSkeleton key={i} />
            ))}
          </Grid>
        ) : data.items.length === 0 ? (
          filtered ? (
            <EmptyState
              icon={<Search />}
              title="No movies match"
              description="Try a different search or clear the filters."
              action={
                <Button
                  onClick={() =>
                    setSearch({
                      q: undefined,
                      status: undefined,
                      language: undefined,
                      year: undefined,
                    })
                  }
                >
                  Clear filters
                </Button>
              }
            />
          ) : (
            <EmptyState
              icon={<Inbox />}
              title="The screening room is empty"
              description="Point the virtual audience at a movie file to get scene-by-scene emotions, scores and predictor features."
              action={
                <Button variant="primary" onClick={() => openAnalyze(true)}>
                  <Plus aria-hidden /> Analyze your first movie
                </Button>
              }
            />
          )
        ) : view === 'grid' ? (
          <Grid>
            {data.items.map((m) => (
              <MovieCard key={m.id} movie={m} />
            ))}
          </Grid>
        ) : (
          <MovieTable rows={data.items} search={search} setSearch={setSearch} />
        )}
      </section>
    </Page>
  );
}

function Grid({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[repeat(auto-fill,minmax(176px,1fr))] gap-4">{children}</div>
  );
}

function clean(s: LibrarySearchPatch): LibrarySearch {
  return Object.fromEntries(
    Object.entries(s).filter(([, v]) => v !== undefined && v !== ''),
  ) as LibrarySearch;
}

function Toolbar({
  search,
  setSearch,
  facets,
}: {
  search: LibrarySearch;
  setSearch: (p: LibrarySearchPatch) => void;
  facets: { languages: string[]; years: number[] } | undefined;
}) {
  const [q, setQ] = useState(search.q ?? '');
  const inputRef = useRef<HTMLInputElement>(null);

  // Keep the box in sync with back/forward (derived state, no effect), and debounce typing into the URL.
  const [urlQ, setUrlQ] = useState(search.q);
  if (search.q !== urlQ) {
    setUrlQ(search.q);
    setQ(search.q ?? '');
  }
  useEffect(() => {
    if ((search.q ?? '') === q) return;
    const t = window.setTimeout(() => setSearch({ q: q || undefined }), 200);
    return () => window.clearTimeout(t);
  }, [q]); // eslint-disable-line react-hooks/exhaustive-deps

  // "/" focuses search.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (
        e.key === '/' &&
        !(t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) &&
        !document.querySelector('[role="dialog"]')
      ) {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const sort = search.sort ?? 'recent';
  const order = search.order ?? (sort === 'title' ? 'asc' : 'desc');

  return (
    <div
      className="mt-8 flex flex-wrap items-center gap-2 xl:flex-nowrap"
      role="search"
      aria-label="Filter movies"
    >
      <Input
        ref={inputRef}
        type="search"
        aria-label="Search movies"
        placeholder="Search titles…"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => e.key === 'Escape' && setQ('')}
        leading={<Search />}
        trailing={
          q ? (
            <IconButton
              label="Clear search"
              tooltip={false}
              size="sm"
              className="size-6"
              onClick={() => setQ('')}
            >
              <X />
            </IconButton>
          ) : (
            <Kbd>/</Kbd>
          )
        }
        className="min-w-44 flex-1 sm:max-w-72"
      />
      <Select
        label="Status"
        size="md"
        leading={<Filter />}
        value={search.status ?? ALL}
        onValueChange={(v) =>
          setSearch({ status: v === ALL ? undefined : (v as LibrarySearch['status']) })
        }
        options={[
          { value: ALL, label: 'Any status' },
          ...Object.entries(STATUS_META).map(([value, m]) => ({ value, label: m.label })),
        ]}
        className="w-auto shrink-0"
      />
      <Select
        label="Language"
        leading={<Languages />}
        value={search.language ?? ALL}
        onValueChange={(v) => setSearch({ language: v === ALL ? undefined : v })}
        options={[
          { value: ALL, label: 'Any language' },
          ...(facets?.languages ?? []).map((l) => ({ value: l, label: languageName(l) })),
        ]}
        className="w-auto shrink-0"
      />
      <Select
        label="Year"
        leading={<Calendar />}
        value={search.year ? String(search.year) : ALL}
        onValueChange={(v) => setSearch({ year: v === ALL ? undefined : Number(v) })}
        options={[
          { value: ALL, label: 'Any year' },
          ...(facets?.years ?? []).map((y) => ({ value: String(y), label: String(y) })),
        ]}
        className="w-auto shrink-0"
      />
      <div className="ml-auto flex items-center gap-2">
        <div className="flex items-center">
          <Select
            label="Sort by"
            value={sort}
            onValueChange={(v) =>
              setSearch({ sort: v === 'recent' ? undefined : v, order: undefined })
            }
            options={(Object.keys(SORT_LABELS) as MovieSort[]).map((s) => ({
              value: s,
              label: SORT_LABELS[s],
            }))}
            className="w-auto min-w-40 shrink-0 rounded-r-none"
          />
          <IconButton
            label={
              order === 'asc'
                ? 'Ascending (switch to descending)'
                : 'Descending (switch to ascending)'
            }
            variant="secondary"
            className="rounded-l-none border border-l-0 border-border-strong"
            onClick={() => setSearch({ order: order === 'asc' ? 'desc' : 'asc' })}
          >
            {order === 'asc' ? <ArrowUp /> : <ArrowDown />}
          </IconButton>
        </div>
        <ToggleGroup.Root
          type="single"
          aria-label="View"
          value={search.view ?? 'grid'}
          onValueChange={(v) => v && setSearch({ view: v === 'grid' ? undefined : (v as 'list') })}
          className="flex rounded-lg bg-surface-2 p-1"
        >
          {(
            [
              ['grid', 'Poster grid', <LayoutGrid key="g" />],
              ['list', 'List', <List key="l" />],
            ] as const
          ).map(([v, label, icon]) => (
            <ToggleGroup.Item
              key={v}
              value={v}
              aria-label={label}
              title={label}
              className="grid size-8 place-items-center rounded-md text-ink-muted transition-colors duration-fast hover:text-ink data-[state=on]:bg-surface-1 data-[state=on]:text-ink data-[state=on]:shadow-1 [&_svg]:size-4"
            >
              {icon}
            </ToggleGroup.Item>
          ))}
        </ToggleGroup.Root>
      </div>
    </div>
  );
}

const COLUMN_SORT: Record<string, MovieSort> = {
  title: 'title',
  year: 'year',
  runtime: 'runtime',
  rating: 'rating',
  added: 'recent',
};

function MovieTable({
  rows,
  search,
  setSearch,
}: {
  rows: MovieSummary[];
  search: LibrarySearch;
  setSearch: (p: LibrarySearchPatch) => void;
}) {
  const navigate = useNavigate();
  const columns: Column<MovieSummary>[] = [
    {
      id: 'title',
      header: 'Title',
      width: 'minmax(200px, 2.4fr)',
      sortValue: (m) => m.title,
      cell: (m) => (
        <div className="flex min-w-0 items-center gap-3">
          <div className="h-11 w-8 shrink-0 overflow-hidden rounded">
            <MoviePoster movie={m} compact />
          </div>
          <div className="min-w-0">
            <p className="truncate font-medium text-ink">{m.title}</p>
            {m.partial && <PartialNote partial={m.partial} />}
            {!m.partial && m.original_title && (
              <p className="truncate text-xs text-ink-subtle">{m.original_title}</p>
            )}
          </div>
        </div>
      ),
    },
    {
      id: 'year',
      header: 'Year',
      width: '72px',
      sortValue: (m) => m.year,
      cell: (m) => <span className="tabular font-mono text-ink-muted">{m.year ?? '—'}</span>,
    },
    {
      id: 'languages',
      header: 'Language',
      width: 'minmax(90px, 1fr)',
      cell: (m) => (
        <span className="truncate text-ink-muted">
          {m.languages.map(languageName).join(', ') || '—'}
        </span>
      ),
    },
    {
      id: 'runtime',
      header: 'Runtime',
      width: '80px',
      sortValue: (m) => m.duration_s,
      cell: (m) => (
        <span className="tabular font-mono text-ink-muted">{formatRuntime(m.duration_s)}</span>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      width: '136px',
      cell: (m) => <StatusBadge movie={m} size="sm" />,
    },
    {
      id: 'emotions',
      header: 'Audience emotion',
      width: 'minmax(150px, 1.6fr)',
      cell: (m) =>
        m.top_emotions.length ? (
          <EmotionMix shares={m.top_emotions} className="w-full" />
        ) : (
          <span className="text-ink-subtle">—</span>
        ),
    },
    {
      id: 'rating',
      header: 'Rating',
      width: '132px',
      align: 'center',
      sortValue: (m) => libraryRating(m).value,
      cell: (m) => {
        const { value, by } = libraryRating(m);
        return (
          <div className="flex items-center gap-2">
            <ScoreRing value={value} max={10} size={36} label={`${m.title} rating, ${by}`} />
            {value != null && <span className="text-xs text-ink-subtle">{by}</span>}
          </div>
        );
      },
    },
    {
      id: 'added',
      header: 'Added',
      width: '96px',
      align: 'right',
      sortValue: (m) => m.created_at,
      cell: (m) => <span className="text-xs text-ink-subtle">{formatRelative(m.created_at)}</span>,
    },
  ];
  const sortCol =
    Object.entries(COLUMN_SORT).find(([, s]) => s === (search.sort ?? 'recent'))?.[0] ?? 'added';
  const order = search.order ?? ((search.sort ?? 'recent') === 'title' ? 'asc' : 'desc');
  const sort: SortState = { id: sortCol, dir: order };

  return (
    <DataTable
      label="Movies"
      rows={rows}
      columns={columns}
      rowKey={(m) => m.id}
      rowHeight={64}
      height="calc(100vh - 320px)"
      sort={sort}
      onSortChange={(s) => {
        if (!s) return setSearch({ sort: undefined, order: undefined });
        const next = COLUMN_SORT[s.id];
        setSearch({ sort: next === 'recent' ? undefined : next, order: s.dir });
      }}
      onRowClick={(m) => void navigate(movieHref(m))}
    />
  );
}
