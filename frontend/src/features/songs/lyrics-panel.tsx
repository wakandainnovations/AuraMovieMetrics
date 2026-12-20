import { Music, SkipForward } from 'lucide-react';
import { memo, useEffect, useMemo, useRef } from 'react';

import { Button } from '@/components/ui';
import { usePlaybackDerived, usePlayer } from '@/features/player/context';
import { songTitle, useSongLyrics, type LyricLine, type SongLyrics } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode, languageName } from '@/lib/format';
import { useReducedMotion } from '@/lib/store';

import { useScreening } from '../screening-room/context';
import { PanelEmpty } from '../screening-room/rail';
import { lineAt, songAt, wordIndexAt } from './song-math';

/* The Screening Room's Lyrics panel (P15): during a song, its lines karaoke-style (the current
 * line lit, its words lit as they are sung when word times exist), with the romanization and
 * English under each line; between songs, the next song and a jump to it. Clicking a line
 * seeks there. */

const isLatin = (s: string) => /^[\p{Script=Latin}\p{P}\p{N}\s]*$/u.test(s);

export function LyricsPanel() {
  const { movieId } = useScreening();
  const q = useSongLyrics(movieId);
  const songs = useMemo(() => (q.data?.songs ?? []).filter((s) => s.lines.length), [q.data]);
  const cur = usePlaybackDerived((t) => songAt(songs, t), 4, [songs]);
  const next = usePlaybackDerived((t) => songs.findIndex((s) => s.start_s > t), 1, [songs]);
  const player = usePlayer();
  if (q.isError)
    return (
      <PanelEmpty icon={Music} prompt="P15 (songs)">
        Could not load the lyrics.
      </PanelEmpty>
    );
  if (!q.data) return <p className="p-3 text-xs text-ink-subtle">Loading lyrics…</p>;
  if (!songs.length)
    return (
      <PanelEmpty icon={Music} prompt="P15 (songs)">
        No song lyrics yet: they appear once song detection and lyrics analysis have run.
      </PanelEmpty>
    );
  const song = cur >= 0 ? songs[cur] : undefined;
  if (!song) {
    const upcoming = next >= 0 ? songs[next] : undefined;
    return (
      <div className="space-y-3 p-3 text-sm">
        <p className="text-ink-muted">No song is playing.</p>
        {upcoming && (
          <Button size="sm" variant="secondary" onClick={() => player.seek(upcoming.start_s)}>
            <SkipForward aria-hidden />
            Next: {songTitle(upcoming)} at {formatTimecode(upcoming.start_s)}
          </Button>
        )}
        <ul className="space-y-1 text-xs text-ink-muted" aria-label="Songs in this film">
          {songs.map((s) => (
            <li key={s.idx}>
              <button
                type="button"
                className="rounded px-1 hover:bg-surface-2 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
                onClick={() => player.seek(s.start_s)}
              >
                <span className="tabular font-mono">{formatTimecode(s.start_s)}</span>{' '}
                {songTitle(s)}
                {' · '}
                {s.lines.length} lines
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  return <SongKaraoke key={song.idx} song={song} />;
}

function SongKaraoke({ song }: { song: SongLyrics }) {
  const player = usePlayer();
  const reduced = useReducedMotion();
  const k = usePlaybackDerived((t) => lineAt(song.lines, t), 10, [song]);
  const listRef = useRef<HTMLOListElement>(null);
  useEffect(() => {
    // scroll only the list (scrollIntoView would also scroll the rail and the page)
    const list = listRef.current;
    const el = list?.querySelector<HTMLElement>('[aria-current="true"]');
    if (!list || !el) return;
    const delta =
      el.getBoundingClientRect().top - list.getBoundingClientRect().top - list.clientHeight / 2 + el.offsetHeight / 2; // prettier-ignore
    list.scrollBy({ top: delta, behavior: reduced ? 'auto' : 'smooth' });
  }, [k, reduced]);
  return (
    <section aria-label={`Lyrics: ${songTitle(song)}`} className="flex h-full min-h-0 flex-col">
      <header className="border-b border-border px-3 py-2">
        <h3 className="truncate text-sm font-semibold text-ink">{songTitle(song)}</h3>
        <p className="text-2xs text-ink-subtle">
          <span className="tabular font-mono">
            {formatTimecode(song.start_s)}–{formatTimecode(song.end_s)}
          </span>
          {song.language && ` · ${languageName(song.language)}`}
        </p>
      </header>
      <ol
        ref={listRef}
        className="max-h-80 min-h-0 flex-1 space-y-1 overflow-y-auto p-2"
        aria-live="off"
      >
        {song.lines.map((ln, i) => (
          <KaraokeLine
            key={ln.n}
            line={ln}
            state={i === k ? 'current' : i < k ? 'past' : 'future'}
            onSeek={() => player.seek(ln.start_s)}
          />
        ))}
      </ol>
    </section>
  );
}

const KaraokeLine = memo(function KaraokeLine({
  line,
  state,
  onSeek,
}: {
  line: LyricLine;
  state: 'current' | 'past' | 'future';
  onSeek: () => void;
}) {
  const showRoman = !!line.roman && line.roman !== line.text && !isLatin(line.text);
  return (
    <li>
      <button
        type="button"
        onClick={onSeek}
        aria-current={state === 'current' ? 'true' : undefined}
        className={cn(
          'w-full rounded-md px-2 py-1 text-left transition-colors duration-fast',
          'focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent',
          state === 'current' ? 'bg-surface-2 text-ink' : 'text-ink-muted hover:bg-surface-2',
          state === 'past' && 'opacity-70',
        )}
      >
        <span className={cn('block', state === 'current' ? 'text-base font-semibold' : 'text-sm')}>
          {state === 'current' && line.words.length ? <SungWords line={line} /> : line.text}
        </span>
        {showRoman && <span className="block text-xs text-ink-subtle">{line.roman}</span>}
        {line.en && line.en !== line.text && (
          <span className="block text-xs italic text-ink-subtle">{line.en}</span>
        )}
      </button>
    </li>
  );
});

function SungWords({ line }: { line: LyricLine }) {
  const w = usePlaybackDerived((t) => wordIndexAt(line.words, t), 20, [line]);
  return (
    <>
      {line.words.map(([, , word], i) => (
        <span key={i} className={i <= w ? 'text-accent-fg' : undefined}>
          {i > 0 && ' '}
          {word.trim()}
        </span>
      ))}
    </>
  );
}
