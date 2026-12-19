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
import { useEffect, useMemo, useState } from 'react';

import { Badge, Button, Timecode } from '@/components/ui';
import {
  usePlaybackDerived,
  usePlaybackTime,
  usePlayer,
  usePlayerState,
} from '@/features/player/context';
import { formatFrameTimecode } from '@/features/player/timecode';
import { buildIntervalIndex, frameIndex, itemAt } from '@/features/timeline/math';
import {
  movieMediaUrl,
  useSceneEditing,
  useSceneEdits,
  useSegments,
  type Segment,
} from '@/lib/api';
import { formatSpan } from '@/lib/format';

import { useScreening } from '../context';
import { EmotionPanel } from '@/features/emotion/emotion-panel';
import { OnScreenPanel } from '@/features/faces/onscreen-panel';
import { ShotVisualDebug } from '@/features/visual/shot-debug';
import { LlmRunDialog } from '@/features/story/llm-run-dialog';
import { GenreMixBar, SceneStory, SceneTypeBadges } from '@/features/story/story-ui';
import { SceneScoreSummary } from '@/features/audience/scene-score';
import type {
  AudienceBrief,
  EngagementBrief,
  SceneLLM,
  SceneScoresBrief,
  SceneTypeCall,
} from '@/lib/api';

import { AudioPanel } from './audio-panel';
import { TranscriptPanel } from './transcript-panel';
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
        Scene type badges, genre mix and the emotion score ring (P14) for the scene on screen.
      </PanelEmpty>
    );
  if (!cur)
    return (
      <p className="text-xs text-ink-subtle">Between {scenes?.length ? 'scenes' : 'chapters'}.</p>
    );
  const isScene = !!scenes?.length;
  const types = (cur.data.scene_types as SceneTypeCall[] | undefined) ?? [];
  const llm = (cur.data.llm as SceneLLM | null | undefined) ?? null;
  const genreMix = (cur.data.genre_mix as Record<string, number> | undefined) ?? {};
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
      {isScene && typeof cur.data.idx === 'number' && (
        <SceneScoreSummary
          movieId={movieId}
          sceneIdx={cur.data.idx}
          brief={cur.data.scores as SceneScoresBrief | null | undefined}
          engagement={cur.data.engagement as EngagementBrief | null | undefined}
          audience={cur.data.audience as AudienceBrief | null | undefined}
        />
      )}
      <SceneTypeBadges types={types} />
      {Object.keys(genreMix).length > 0 && <GenreMixBar mix={genreMix} />}
      {isScene && !llm && !scenes?.some((s) => s.data.llm) && (
        <LlmRunDialog
          movieId={movieId}
          trigger={
            <Button size="sm" variant="outline">
              Understand scenes…
            </Button>
          }
        />
      )}
      {llm && (
        <SceneStory
          llm={llm}
          onScene={(n) => {
            const target = list[n - 1];
            if (target) player.seek(target.start_s + 1e-3);
          }}
        />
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
const LyricsPanel = () => (
  <PanelEmpty icon={Music} prompt="P15 (songs)">
    Karaoke-style lyrics with the original and English lines during songs.
  </PanelEmpty>
);

// ---------------------------------------------------------------- Debug
function DebugPanel() {
  const { engine, seriesCache, movieId } = useScreening();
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
    <div className="space-y-3">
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
      <ShotVisualDebug movieId={movieId} />
    </div>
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
