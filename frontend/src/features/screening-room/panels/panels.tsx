import {
  ArrowLeftToLine,
  ArrowRightToLine,
  AudioLines,
  Bug,
  Clapperboard,
  HeartPulse,
  MessageSquareText,
  Music,
  Scissors,
  Users,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Badge, Button, Meter, Timecode } from '@/components/ui';
import {
  usePlaybackDerived,
  usePlaybackTime,
  usePlayer,
  usePlayerState,
} from '@/features/player/context';
import { formatFrameTimecode } from '@/features/player/timecode';
import { buildIntervalIndex, frameIndex, itemAt, peaksPerPixel } from '@/features/timeline/math';
import {
  movieMediaUrl,
  useSceneEditing,
  useSceneEdits,
  useSegments,
  type Segment,
} from '@/lib/api';
import { formatSpan } from '@/lib/format';
import { cn } from '@/lib/cn';

import { useScreening } from '../context';
import { useScreeningPrefs } from '../prefs';
import { PanelEmpty, registerPanel } from '../rail';
import { useSceneEditActions } from '../scene-edits';

/** Index of the segment at the playback time, re-rendering only when it changes. */
function useCurrent(items: Segment[] | undefined, hz = 4): number {
  const index = useMemo(() => buildIntervalIndex(items ?? []), [items]);
  return usePlaybackDerived((t) => itemAt(index, t), hz, [index]);
}

// ---------------------------------------------------------------- Current Scene
interface Keyframe {
  kind: string;
  t: number;
  webp: string;
}

/** Up to `max` keyframes for a scene: each shot's mid frame, evenly thinned for long scenes. */
export function sceneKeyframes(shots: Segment[] | undefined, scene: Segment, max = 8): Keyframe[] {
  if (!shots?.length) return [];
  const inScene = shots.filter(
    (s) => s.start_s < scene.end_s - 1e-3 && s.end_s > scene.start_s + 1e-3,
  );
  const picks =
    inScene.length <= max
      ? inScene
      : Array.from(
          { length: max },
          (_, k) => inScene[Math.round((k * (inScene.length - 1)) / (max - 1))],
        );
  return picks.flatMap((s) => {
    if (!s) return [];
    const kfs = (s.data.keyframes as (Omit<Keyframe, 'webp'> & { webp: string | null })[] | undefined) ?? [];
    const kf = kfs.find((k) => k.kind === 'mid') ?? kfs[0];
    return kf?.webp ? [{ ...kf, webp: kf.webp }] : [];
  }); // prettier-ignore
}

const SOURCE_LABEL: Record<string, string> = {
  start: 'Start of the film',
  forced: 'Credits edge',
  human: 'Editor',
  score: 'Detected',
  max_split: 'Long-scene split',
};

function CurrentScenePanel() {
  const { movieId, movie } = useScreening();
  const player = usePlayer();
  const scenes = useSegments(movieId, 'scene').data?.items;
  const shots = useSegments(movieId, 'shot').data?.items;
  const chapters = useSegments(movieId, 'chapter').data?.items;
  const list = scenes?.length ? scenes : chapters;
  const i = useCurrent(list);
  const cur = list?.[i];
  const fps = movie?.fps ?? null;
  const edits = useSceneEditActions(movieId, fps);
  const keyframes = useMemo(
    () => (cur && scenes?.length ? sceneKeyframes(shots, cur) : []),
    [shots, cur, scenes],
  );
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
  const isScene = !!scenes?.length;
  const types = (cur.data.scene_types as { type: string; confidence: number }[] | undefined) ?? [];
  const conf = typeof cur.data.confidence === 'number' ? cur.data.confidence : null;
  const source = typeof cur.data.boundary_source === 'string' ? cur.data.boundary_source : null;
  const rationale = typeof cur.data.rationale === 'string' ? cur.data.rationale : null;
  const human = cur.data.source === 'human';
  const nShots = typeof cur.data.shot_count === 'number' ? cur.data.shot_count : null;
  const dur = cur.end_s - cur.start_s;
  const tc = (t: number) => formatFrameTimecode(t, fps ?? 24);
  return (
    <div className="space-y-2">
      <p className="text-2xs uppercase tracking-wider text-ink-subtle">
        {isScene ? `Scene ${i + 1} of ${list.length}` : `Chapter ${i + 1} of ${list.length}`}
      </p>
      <p className="font-display text-base font-semibold capitalize text-ink">{cur.label}</p>
      <p className="flex flex-wrap items-center gap-1 text-xs text-ink-muted">
        <Timecode seconds={cur.start_s} onSeek={(t) => player.seek(t)} />–
        <Timecode seconds={cur.end_s} onSeek={(t) => player.seek(t)} />
        <span className="text-ink-subtle">
          · {formatSpan(dur)}
          {nShots != null && ` · ${nShots} shot${nShots === 1 ? '' : 's'}`}
        </span>
      </p>
      {isScene && (
        <div className="flex flex-wrap gap-1">
          {human && <Badge tone="accent" size="sm">Edited</Badge>}
          {source && !human && (
            <Badge tone="outline" size="sm" title={rationale ?? undefined}>
              {SOURCE_LABEL[source] ?? source}
              {conf != null && source !== 'start' && ` · ${Math.round(conf * 100)}%`}
            </Badge>
          )}
          {typeof cur.data.region === 'string' && (
            <Badge tone="info" size="sm">{cur.data.region.replace(/_/g, ' ')}</Badge>
          )}
        </div>
      )}
      {types.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {types.slice(0, 4).map((t) => (
            <Badge key={t.type} tone="outline">
              {t.type.replace(/_/g, ' ')} {Math.round(t.confidence * 100)}%
            </Badge>
          ))}
        </div>
      )}
      {keyframes.length > 0 && (
        <ul aria-label="Keyframes in this scene" className="grid grid-cols-4 gap-1">
          {keyframes.map((k) => (
            <li key={`${k.t}`}>
              <button
                type="button"
                onClick={() => player.seek(k.t)}
                aria-label={`Seek to ${tc(k.t)}`}
                className="block w-full overflow-hidden rounded-sm ring-accent focus-visible:outline-none focus-visible:ring-2"
              >
                <img
                  src={movieMediaUrl(movieId, k.webp)}
                  alt=""
                  loading="lazy"
                  className="aspect-video w-full bg-surface-3 object-cover"
                />
              </button>
            </li>
          ))}
        </ul>
      )}
      {rationale && isScene && <p className="text-2xs text-ink-subtle">Boundary: {rationale}</p>}
      {isScene ? (
        <div className="flex flex-wrap gap-1 pt-1" role="group" aria-label="Correct the scenes">
          <Button size="sm" variant="outline" disabled={edits.pending}
            onClick={() => edits.run('split', player.now())}
            title="Split this scene at the playhead (S)">
            <Scissors aria-hidden /> Split here
          </Button>
          <Button size="sm" variant="ghost" disabled={edits.pending || i === 0}
            onClick={() => edits.run('merge', cur.start_s + 1e-3, { with: 'previous' })}
            title="Merge with the previous scene"
            aria-label="Merge with the previous scene">
            <ArrowLeftToLine aria-hidden /> Merge
          </Button>
          <Button size="sm" variant="ghost" disabled={edits.pending || i >= list.length - 1}
            onClick={() => edits.run('merge', cur.start_s + 1e-3, { with: 'next' })}
            title="Merge with the next scene"
            aria-label="Merge with the next scene">
            Merge <ArrowRightToLine aria-hidden />
          </Button>
        </div>
      ) : (
        <p className="text-2xs text-ink-subtle">
          Showing container chapters until scene detection (P05).
        </p>
      )}
      {isScene && <SceneEditLog movieId={movieId} fps={fps} />}
    </div>
  ); // prettier-ignore
}

/** The editor's split/merge history for this film, newest first, each undoable. */
function SceneEditLog({ movieId, fps }: { movieId: number; fps: number | null }) {
  const q = useSceneEdits(movieId);
  const { undo } = useSceneEditing(movieId);
  const items = q.data?.items ?? [];
  if (!items.length) return null;
  return (
    <details className="text-2xs text-ink-muted">
      <summary className="cursor-pointer select-none text-ink-subtle">
        {items.length} scene edit{items.length === 1 ? '' : 's'}
      </summary>
      <ul className="mt-1 space-y-0.5">
        {[...items].reverse().map((e) => (
          <li key={e.id} className="flex items-center gap-2">
            <span className="capitalize">{e.op}</span>
            <span className="font-mono">{formatFrameTimecode(e.applied_s ?? e.at_s, fps ?? 24)}</span>
            {e.applied_s == null && <span className="text-warn">no effect</span>}
            <Button size="sm" variant="link" className="ml-auto text-2xs"
              disabled={undo.isPending} onClick={() => undo.mutate(e.id)}
              aria-label={`Undo ${e.op} at ${formatFrameTimecode(e.at_s, fps ?? 24)}`}>
              Undo
            </Button>
          </li>
        ))}
      </ul>
    </details>
  ); // prettier-ignore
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
