import { Link } from '@tanstack/react-router';
import { Disc3, SkipForward } from 'lucide-react';
import { useRef } from 'react';

import { Badge, Button } from '@/components/ui';
import { useClockEffect, usePlaybackDerived, usePlayer } from '@/features/player/context';
import { songTitle, useSongs } from '@/lib/api';
import { formatSpan, formatTimecode } from '@/lib/format';

import { useScreening } from '../screening-room/context';
import { PanelEmpty, registerPanel } from '../screening-room/rail';
import { songAt } from './song-math';
import { StructureBar, SubScoreRings } from './song-ui';

/* Song panel (P16, Songs preset): the song on screen with its four sub-score rings, overall and
 * virality, the structure bar (hooks ticked, playhead inside the song) and a link to its card on
 * the Songs page. Between songs: the next one, with a jump. */

export function SongPanel() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const q = useSongs(movieId);
  const songs = q.data?.items ?? [];
  const cur = usePlaybackDerived((t) => songAt(songs, t), 4, [songs]);
  const next = usePlaybackDerived((t) => songs.findIndex((s) => s.start_s > t), 1, [songs]);
  const head = useRef<HTMLDivElement>(null);
  const song = cur >= 0 ? songs[cur] : undefined;
  useClockEffect((t) => {
    if (!head.current || !song) return;
    const f = Math.max(0, Math.min(1, (t - song.start_s) / (song.end_s - song.start_s || 1)));
    head.current.style.left = `${f * 100}%`;
  }, 15);

  if (q.isError)
    return (
      <PanelEmpty icon={Disc3} prompt="P15 (songs)">
        Could not load the songs.
      </PanelEmpty>
    );
  if (q.isLoading) return <p className="text-xs text-ink-subtle">Loading songs…</p>;
  if (!songs.length)
    return (
      <PanelEmpty icon={Disc3} prompt="P15 (songs)">
        The song on screen with its audio, lyrics, video and placement scores.
      </PanelEmpty>
    );
  if (!song) {
    const up = next >= 0 ? songs[next] : undefined;
    return (
      <div className="space-y-2 text-xs">
        <p className="text-ink-muted">
          No song is playing. {songs.length} song{songs.length === 1 ? '' : 's'} in this film.
        </p>
        {up && (
          <Button size="sm" variant="secondary" onClick={() => player.seekStart(up.start_s)}>
            <SkipForward aria-hidden /> Next: {songTitle(up)} at {formatTimecode(up.start_s)}
          </Button>
        )}
      </div>
    );
  }
  return (
    <div className="space-y-3" data-testid="song-panel">
      <div className="space-y-0.5">
        <p className="text-2xs uppercase tracking-wider text-ink-subtle">
          Song {song.idx + 1} of {songs.length}
        </p>
        <p className="font-display text-base font-semibold text-ink">{songTitle(song)}</p>
        <p className="flex flex-wrap items-center gap-1 text-2xs text-ink-muted">
          {song.singers.length > 0 && <span>{song.singers.join(', ')} · </span>}
          <span>{formatSpan(song.end_s - song.start_s)}</span>
          {song.presentation && (
            <Badge tone="outline" size="sm" className="capitalize">
              {song.presentation}
            </Badge>
          )}
          {song.music?.tempo_bpm != null && <span>· {Math.round(song.music.tempo_bpm)} bpm</span>}
          {song.music?.key && (
            <span>
              · {song.music.key} {song.music.mode ?? ''}
            </span>
          )}
        </p>
      </div>
      <SubScoreRings song={song} />
      <div className="relative">
        <StructureBar song={song} onSeek={(t) => player.seek(t)} />
        <div
          ref={head}
          aria-hidden
          className="pointer-events-none absolute top-0 h-8 w-0.5 -translate-x-1/2 rounded-full bg-ink"
        />
      </div>
      {song.rationale && <p className="text-2xs text-ink-subtle">{song.rationale}</p>}
      <Button asChild size="sm" variant="outline">
        <Link
          to="/movies/$movieId/songs"
          params={{ movieId: String(movieId) }}
          hash={`song-${song.id}-title`}
        >
          Open the song card
        </Link>
      </Button>
    </div>
  );
}

registerPanel({
  id: 'song',
  title: 'Song',
  icon: Disc3,
  component: SongPanel,
  order: 4.5,
});
