import {
  AudioLines,
  Bug,
  Clapperboard,
  HeartPulse,
  MessageSquareText,
  Music,
  Users,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Badge, Meter, Timecode } from '@/components/ui';
import {
  usePlaybackDerived,
  usePlaybackTime,
  usePlayer,
  usePlayerState,
} from '@/features/player/context';
import { formatFrameTimecode } from '@/features/player/timecode';
import { buildIntervalIndex, frameIndex, itemAt, peaksPerPixel } from '@/features/timeline/math';
import { useSegments, type Segment } from '@/lib/api';
import { cn } from '@/lib/cn';

import { useScreening } from '../context';
import { useScreeningPrefs } from '../prefs';
import { PanelEmpty, registerPanel } from '../rail';

/** Index of the segment at the playback time, re-rendering only when it changes. */
function useCurrent(items: Segment[] | undefined, hz = 4): number {
  const index = useMemo(() => buildIntervalIndex(items ?? []), [items]);
  return usePlaybackDerived((t) => itemAt(index, t), hz, [index]);
}

// ---------------------------------------------------------------- Current Scene
function CurrentScenePanel() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const scenes = useSegments(movieId, 'scene').data?.items;
  const chapters = useSegments(movieId, 'chapter').data?.items;
  const list = scenes?.length ? scenes : chapters;
  const i = useCurrent(list);
  const cur = list?.[i];
  if (!list?.length)
    return (
      <PanelEmpty icon={Clapperboard} prompt="P05 (scenes) and P13 (types, genre)">
        Scene type badges, genre mix and the emotion score ring for the scene on screen.
      </PanelEmpty>
    );
  if (!cur)
    return (
      <p className="text-xs text-ink-subtle">Between {scenes?.length ? 'scenes' : 'chapters'}.</p>
    );
  const types = (cur.data.scene_types as { type: string; confidence: number }[] | undefined) ?? [];
  return (
    <div className="space-y-2">
      <p className="text-2xs uppercase tracking-wider text-ink-subtle">
        {scenes?.length ? `Scene ${i + 1} of ${list.length}` : `Chapter ${i + 1} of ${list.length}`}
      </p>
      <p className="font-display text-base font-semibold capitalize text-ink">{cur.label}</p>
      <p className="flex items-center gap-1 text-xs text-ink-muted">
        <Timecode seconds={cur.start_s} onSeek={(t) => player.seek(t)} />–
        <Timecode seconds={cur.end_s} onSeek={(t) => player.seek(t)} />
      </p>
      {types.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {types.slice(0, 4).map((t) => (
            <Badge key={t.type} tone="outline">
              {t.type.replace(/_/g, ' ')} {Math.round(t.confidence * 100)}%
            </Badge>
          ))}
        </div>
      )}
      {!scenes?.length && (
        <p className="text-2xs text-ink-subtle">
          Showing container chapters until scene detection (P05).
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- Emotion / On Screen / Lyrics
const EmotionPanel = () => (
  <PanelEmpty icon={HeartPulse} prompt="P11 (emotion engine)">
    The emotion radar for this moment: audience vs expressed, families with a nuance drill-down.
  </PanelEmpty>
);
const OnScreenPanel = () => (
  <PanelEmpty icon={Users} prompt="P09 (faces) and P10 (active speaker)">
    Faces on screen with names, lead badges and a speaking indicator.
  </PanelEmpty>
);
const LyricsPanel = () => (
  <PanelEmpty icon={Music} prompt="P15 (songs)">
    Karaoke-style lyrics with the original and English lines during songs.
  </PanelEmpty>
);

// ---------------------------------------------------------------- Transcript
function TranscriptPanel() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const track = useScreeningPrefs((s) => s.subtitleTrack);
  const utt = useSegments(movieId, 'utterance').data;
  const subs = useSegments(movieId, 'subtitle', { subtitleTrack: track }).data;
  const fromAsr = !!utt?.items.length;
  const items = fromAsr ? utt.items : (subs?.items ?? []);
  const i = useCurrent(items, 10);
  const listRef = useRef<HTMLOListElement>(null);
  useEffect(() => {
    // scroll only the list (scrollIntoView would also scroll the rail and the page)
    const list = listRef.current;
    const el = list?.querySelector<HTMLElement>('[data-current]');
    if (list && el) list.scrollTop = el.offsetTop - list.offsetTop - list.clientHeight / 3;
  }, [i]);
  if (!items.length)
    return (
      <PanelEmpty icon={MessageSquareText} prompt="P07 (ASR) and P10 (named speakers)">
        A live, speaker-named transcript with karaoke word highlighting.
      </PanelEmpty>
    );
  // a window of cues around the current one keeps the DOM small on 2 000-cue films
  const anchor = i >= 0 ? i : 0;
  const from = Math.max(0, anchor - 3);
  const shown = items.slice(from, anchor + 8);
  return (
    <div className="space-y-2">
      {!fromAsr && (
        <p className="text-2xs text-ink-subtle">
          From embedded subtitles until speech recognition (P07).
        </p>
      )}
      <ol ref={listRef} className="max-h-56 space-y-1 overflow-y-auto pr-1" aria-label="Transcript">
        {shown.map((s, k) => {
          const current = from + k === i;
          return (
            <li key={s.id} data-current={current || undefined}>
              <button
                type="button"
                onClick={() => player.seek(s.start_s)}
                aria-current={current || undefined}
                className={cn(
                  'w-full rounded-md px-2 py-1 text-left text-xs transition-colors duration-fast',
                  current ? 'bg-accent/15 text-ink' : 'text-ink-muted hover:bg-surface-2',
                )}
              >
                <span className="tabular mr-2 font-mono text-2xs text-ink-subtle">
                  {formatFrameTimecode(s.start_s)}
                </span>
                {s.group && <span className="mr-1 font-medium text-accent-fg">{s.group}:</span>}
                <span className="whitespace-pre-line">{s.label}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

// ---------------------------------------------------------------- Audio
function AudioPanel() {
  const { peaks } = useScreening();
  const t = usePlaybackTime(15);
  if (!peaks)
    return (
      <PanelEmpty icon={AudioLines} prompt="P06 (audio analysis)">
        Loudness, speech/music/effects mix and audio events at this moment.
      </PanelEmpty>
    );
  const px = peaksPerPixel(peaks, { start: Math.max(0, t - 0.25), end: t + 0.25 }, 1);
  const level = px.has[0] ? Math.max(Math.abs(px.min[0] ?? 0), Math.abs(px.max[0] ?? 0)) : 0;
  return (
    <div className="space-y-2">
      <Meter label="Peak level" value={Math.round(level * 100)} max={100} format={(v) => `${v}%`} />
      <p className="text-2xs text-ink-subtle">
        Peak amplitude (±0.25 s) from the waveform. Loudness, stems and events arrive with P06.
      </p>
    </div>
  );
}

// ---------------------------------------------------------------- Debug
function DebugPanel() {
  const { engine, seriesCache } = useScreening();
  const player = usePlayer();
  const t = usePlaybackTime(4);
  const fps = usePlayerState((s) => s.fps);
  const rate = usePlayerState((s) => s.rate);
  const shuttle = usePlayerState((s) => s.shuttle);
  const [loopFps, setLoopFps] = useState(0);
  useEffect(() => {
    let frames = player.clock.frames;
    let last = performance.now();
    const id = window.setInterval(() => {
      const now = performance.now();
      setLoopFps(((player.clock.frames - frames) * 1000) / (now - last));
      frames = player.clock.frames;
      last = now;
    }, 1000);
    return () => window.clearInterval(id);
  }, [player]);
  const media = player.element as HTMLVideoElement | null;
  const q = media && 'getVideoPlaybackQuality' in media ? media.getVideoPlaybackQuality() : null;
  const rows: [string, string][] = [
    ['Time', `${t.toFixed(3)} s`],
    ['Frame', `${frameIndex(t, fps)} @ ${fps.toFixed(3)} fps`],
    ['Rate', shuttle ? `shuttle ${shuttle}×` : `${rate}×`],
    ['Clock loop', `${loopFps.toFixed(0)} fps`],
    ['Frames dropped', q ? `${q.droppedVideoFrames} / ${q.totalVideoFrames}` : '—'],
    ['View', `${engine.view.start.toFixed(1)}–${engine.view.end.toFixed(1)} s`],
    ['Last draw', `${engine.stats.lastDrawMs.toFixed(2)} ms (${engine.stats.rowsDrawn} rows)`],
    ['Max draw', `${engine.stats.maxDrawMs.toFixed(2)} ms`],
    ['Series tiles', `${seriesCache.size} (${seriesCache.stats.requests} req)`],
  ];
  return (
    <dl data-testid="debug-panel" className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-2xs">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-ink-subtle">{k}</dt>
          <dd className="tabular truncate font-mono text-ink" data-key={k}>
            {v}
          </dd>
        </div>
      ))}
    </dl>
  );
}

registerPanel({
  id: 'scene',
  title: 'Current Scene',
  icon: Clapperboard,
  component: CurrentScenePanel,
  order: 1,
});
registerPanel({
  id: 'emotion',
  title: 'Emotion',
  icon: HeartPulse,
  component: EmotionPanel,
  order: 2,
});
registerPanel({
  id: 'onscreen',
  title: 'On Screen',
  icon: Users,
  component: OnScreenPanel,
  order: 3,
});
registerPanel({
  id: 'transcript',
  title: 'Transcript',
  icon: MessageSquareText,
  component: TranscriptPanel,
  order: 4,
});
registerPanel({ id: 'lyrics', title: 'Lyrics', icon: Music, component: LyricsPanel, order: 5 });
registerPanel({ id: 'audio', title: 'Audio', icon: AudioLines, component: AudioPanel, order: 6 });
registerPanel({
  id: 'debug',
  title: 'Debug',
  icon: Bug,
  component: DebugPanel,
  order: 9,
  defaultDock: 'hidden',
});
