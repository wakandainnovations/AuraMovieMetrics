import { Link, getRouteApi, useNavigate } from '@tanstack/react-router';
import { ChevronDown, Music, Play } from 'lucide-react';
import { useId, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Badge, Button, Card, EmptyState, IconButton, Skeleton } from '@/components/ui';
import {
  ApiError,
  SUBSCORES,
  songTitle,
  useSong,
  useSongs,
  type SongBrief,
  type SongDetail,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatSpan, formatTimecode, languageName } from '@/lib/format';

import { MusicRadar, StructureBar, SongPoints, SubScoreRings } from './song-ui';

const route = getRouteApi('/movies/$movieId/songs');

const words = (s: string | null | undefined) => (s ? s.replace(/_/g, ' ') : null);

/** /movies/:id/songs: a card per song with its sub-scores, structure, radar and lyrics. */
export function SongsPage() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const q = useSongs(id);
  const items = q.data?.items ?? [];
  return (
    <Page wide>
      <PageHeader
        eyebrow="Songs"
        title="Songs"
        description="Every song the analysis found: where it sits, how it is built, and how its audio, lyrics, video and placement score. Play jumps the Screening Room to the song."
      />
      {q.isError ? (
        <EmptyState
          icon={<Music />}
          title="Songs unavailable"
          description={q.error instanceof ApiError ? q.error.message : 'Could not load songs.'}
        />
      ) : !q.data ? (
        <div className="space-y-4">
          <Skeleton className="h-72" />
          <Skeleton className="h-72" />
        </div>
      ) : !items.length ? (
        <EmptyState
          icon={<Music />}
          title="No songs found"
          description="Song detection (P15) found no sung music, or has not run yet. Background score is not counted as a song."
          action={
            <Button asChild variant="secondary">
              <Link to="/movies/$movieId/analysis" params={{ movieId }}>
                Open the Analysis Monitor
              </Link>
            </Button>
          }
        />
      ) : (
        <>
          <SongsSummary items={items} />
          <ol className="space-y-4" aria-label="Songs in film order">
            {items.map((s) => (
              <li key={s.id}>
                <SongCard movieId={id} song={s} />
              </li>
            ))}
          </ol>
        </>
      )}
    </Page>
  );
}

function SongsSummary({ items }: { items: SongBrief[] }) {
  const total = items.reduce((a, s) => a + (s.end_s - s.start_s), 0);
  const scored = items.filter((s) => s.scores.overall != null);
  const best = [...scored].sort((a, b) => (b.scores.overall ?? 0) - (a.scores.overall ?? 0))[0];
  return (
    <p className="mb-4 text-sm text-ink-muted">
      {items.length} song{items.length === 1 ? '' : 's'} · {formatSpan(total)} of music
      {best && (
        <>
          {' · '}strongest: <span className="text-ink">{songTitle(best)}</span> (
          <span className="tabular font-mono">{Math.round(best.scores.overall ?? 0)}</span>)
        </>
      )}
    </p>
  );
}

function SongCard({ movieId, song }: { movieId: number; song: SongBrief }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const lyricsId = useId();
  const play = (t: number) =>
    void navigate({
      to: '/movies/$movieId/screening',
      params: { movieId: String(movieId) },
      search: { t: Math.max(0, Math.round(t * 100) / 100) },
    });
  const m = song.music;
  const facts = [
    m.tempo_bpm ? `${Math.round(m.tempo_bpm)} BPM` : null,
    m.key ? `${m.key} ${m.mode ?? ''}`.trim() : null,
    m.genres?.[0] ? m.genres[0][0].replace(/.*---/, '') : null,
    m.instruments?.length
      ? m.instruments
          .slice(0, 3)
          .map((x) => x[0])
          .join(', ')
      : null,
  ].filter(Boolean);
  const gender = m.vocal?.gender
    ? Object.entries(m.vocal.gender).sort((a, b) => b[1] - a[1])[0]?.[0]
    : null;
  return (
    <Card className="p-4" aria-labelledby={`song-${song.id}-title`}>
      <header className="flex flex-wrap items-start gap-3">
        <IconButton
          variant="primary"
          label={`Play ${songTitle(song)} in the Screening Room`}
          onClick={() => play(song.start_s)}
        >
          <Play />
        </IconButton>
        <div className="min-w-0 flex-1">
          <h2 id={`song-${song.id}-title`} className="font-display text-lg font-semibold text-ink">
            {songTitle(song)}
            {song.sources.title === 'llm' && (
              <span className="ml-2 align-middle text-2xs font-normal text-ink-subtle" title="Matched from the lyrics and credits by the LLM">
                matched
              </span>
            )}
          </h2>
          <p className="text-xs text-ink-muted">
            <span className="tabular font-mono">
              {formatTimecode(song.start_s)}–{formatTimecode(song.end_s)}
            </span>
            {' · '}
            {formatSpan(song.end_s - song.start_s)}
            {song.singers.length > 0 && ` · ${song.singers.join(', ')}`}
            {song.lyricist && ` · lyrics ${song.lyricist}`}
            {song.composer && ` · music ${song.composer}`}
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            {song.song_type && <Badge size="sm">{words(song.song_type)}</Badge>}
            {song.presentation && (
              <Badge size="sm" tone={song.presentation === 'performance' ? 'accent' : 'neutral'}>
                {song.presentation === 'performance' ? 'On-screen performance' : song.presentation === 'background' ? 'Background song' : 'Mixed'}
              </Badge>
            )}
            {song.kind === 'bit' && <Badge size="sm" tone="info" title="Shorter than a full song: a snippet or reprise">Bit song</Badge>}
            {song.lyrics_language && <Badge size="sm">{languageName(song.lyrics_language)}</Badge>}
          </div>
        </div>
        <SubScoreRings song={song} />
      </header>

      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_220px]">
        <div className="min-w-0 space-y-3">
          <StructureBar song={song} onSeek={play} />
          {facts.length > 0 && (
            <p className="text-xs text-ink-muted">
              {facts.join(' · ')}
              {gender && ` · ${gender} vocals`}
            </p>
          )}
          {song.hook?.text && (
            <p className="text-xs text-ink-muted">
              Hook ({song.hook.source}): <q className="text-ink">{song.hook.text}</q>
              {song.hook.en && song.hook.en !== song.hook.text && <> — {song.hook.en}</>} ×{song.hook.repetitions}
            </p>
          )}
          {song.theme && <p className="text-sm text-ink">{song.theme}</p>}
          <SongPoints works={song.why_it_works} fix={song.what_to_fix} />
          {song.placement.rationale && (
            <p className="text-xs text-ink-muted">
              <span className="text-ink">Placement:</span> {song.placement.rationale}
            </p>
          )}
        </div>
        <MusicRadar axes={song.radar} />
      </div>

      <div className="mt-3 border-t border-border pt-2">
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={open}
          aria-controls={lyricsId}
          onClick={() => setOpen((o) => !o)}
          disabled={!song.lyric_lines}
        >
          {song.lyric_lines ? `Lyrics & score details (${song.lyric_lines} lines)` : 'No lyrics'}
          <ChevronDown aria-hidden className={cn('transition-transform duration-fast', open && 'rotate-180')} />
        </Button>
        {open && (
          <div id={lyricsId} className="mt-2">
            <SongDetails movieId={movieId} idx={song.idx} onSeek={play} />
          </div>
        )}
      </div>
    </Card>
  ); // prettier-ignore
}

function SongDetails({
  movieId,
  idx,
  onSeek,
}: {
  movieId: number;
  idx: number;
  onSeek: (t: number) => void;
}) {
  const q = useSong(movieId, idx);
  if (q.isError) return <p className="text-xs text-bad">Could not load the song.</p>;
  if (!q.data) return <Skeleton className="h-40" />;
  const d: SongDetail = q.data;
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <section aria-label="Lyrics">
        <h3 className="mb-1 text-xs font-semibold text-ink">Lyrics</h3>
        <ol className="max-h-96 space-y-1 overflow-y-auto pr-2 text-sm">
          {d.lines.map((ln) => (
            <li key={ln.n}>
              <button
                type="button"
                className="w-full rounded px-1 text-left hover:bg-surface-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                onClick={() => onSeek(ln.start_s)}
                aria-label={`Line ${ln.n} at ${formatTimecode(ln.start_s)}: ${ln.en ?? ln.text}`}
              >
                <span className="text-ink">{ln.text}</span>
                {ln.roman && ln.roman !== ln.text && (
                  <span className="block text-xs text-ink-muted">{ln.roman}</span>
                )}
                {ln.en && ln.en !== ln.text && (
                  <span className="block text-xs italic text-ink-subtle">{ln.en}</span>
                )}
              </button>
            </li>
          ))}
        </ol>
      </section>
      <section aria-label="Score details" className="space-y-3">
        {SUBSCORES.map(({ key, label }) => {
          const sub = d.score_detail[key];
          if (!sub) return null;
          return (
            <div key={key}>
              <h3 className="text-xs font-semibold text-ink">
                {label}{' '}
                <span className="tabular font-mono text-ink-muted">
                  {sub.value == null ? '—' : Math.round(sub.value)}
                </span>
              </h3>
              <p className="text-2xs text-ink-subtle">{sub.rationale}</p>
              <table className="mt-1 w-full text-2xs">
                <caption className="sr-only">{label} criteria</caption>
                <thead className="text-left text-ink-subtle">
                  <tr>
                    <th scope="col" className="font-normal">Criterion</th>
                    <th scope="col" className="font-normal">Value</th>
                    <th scope="col" className="text-right font-normal">Score</th>
                  </tr>
                </thead>
                <tbody>
                  {sub.criteria.map((c) => (
                    <tr key={c.id} title={c.why} className="text-ink-muted">
                      <td className="py-0.5 pr-2 text-ink">{c.label}</td>
                      <td className="pr-2 font-mono">
                        {c.value == null ? 'n/a' : Number(c.value.toFixed(2))}
                        <span className="text-ink-subtle"> ({c.mode} {c.target.join('–')})</span>
                      </td>
                      <td className="text-right font-mono">{c.score == null ? '—' : Math.round(c.score)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        })}
        {d.score_detail.virality && (
          <p className="text-2xs text-ink-subtle">Virality: {d.score_detail.virality.rationale}</p>
        )}
      </section>
    </div>
  ); // prettier-ignore
}
