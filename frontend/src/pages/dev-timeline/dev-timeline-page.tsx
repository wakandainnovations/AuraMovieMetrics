import {
  Activity,
  AudioLines,
  BookMarked,
  Captions,
  Clapperboard,
  Gauge,
  HeartPulse,
  LineChart,
  Pause,
  Play,
  Scissors,
  Sparkle,
  Users,
} from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Button } from '@/components/ui';
import { EMOTION_BY_ID, type EmotionFamilyId } from '@/design/emotions';
import { LiveTimecode } from '@/features/player/controls';
import { PlayerProvider, usePlayer, usePlayerState } from '@/features/player/context';
import { PlayerController } from '@/features/player/controller';
import { SyntheticMedia } from '@/features/player/media';
import type { FollowMode } from '@/features/timeline/math';
import { buildPeakMipmap } from '@/features/timeline/math';
import type { TrackDef } from '@/features/timeline/registry';
import {
  MemorySeriesSource,
  SeriesCache,
  type SeriesHandle,
} from '@/features/timeline/series-cache';
import { Timeline, useTimelineEngine } from '@/features/timeline/timeline';
import { segmentsData, type SegmentsOptions } from '@/features/timeline/tracks/types';
import { useScreeningShortcuts } from '@/features/screening-room/shortcuts';
import { syntheticTimeline } from '@/mocks/timeline';

/* Timeline lab (/dev/timeline): a synthetic 3 h film (no video decoding) with 12 tracks of every
 * type, for checking the 60 fps playhead target. `window.__timelineLab` exposes the engine, the
 * controller and a frame-time recorder to Playwright (e2e/perf.spec.ts). */

const DURATION = 3 * 3600;

declare global {
  interface Window {
    __timelineLab?: {
      player: PlayerController;
      engine: ReturnType<typeof useTimelineEngine>;
      tracks: number;
    };
  }
}

function ready<D>(data: D, note?: string) {
  return () => ({ status: 'ready' as const, data, ...(note ? { note } : {}) });
}

function useLabTracks(): { tracks: TrackDef[]; cache: SeriesCache } {
  return useMemo(() => {
    const tl = syntheticTimeline(DURATION, 11);
    // extra 4 Hz series so the series tracks stress the tile cache
    const n = DURATION * 4;
    const t4 = new Float64Array(n);
    const motion = new Float64Array(n);
    const loud = new Float64Array(n);
    const cuts = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      t4[i] = i / 4;
      motion[i] = Math.abs(Math.sin(i / 211) * Math.cos(i / 37)) + 0.1 * Math.sin(i / 3);
      loud[i] = -30 + 12 * Math.sin(i / 900) + 6 * Math.sin(i / 23);
      cuts[i] = 10 + 8 * Math.sin(i / 1500) + 3 * Math.cos(i / 77);
    }
    const source = new MemorySeriesSource(
      {
        ...tl.series,
        motion: { t: t4, columns: { value: motion }, dt: 0.25 },
        loudness: { t: t4, columns: { value: loud }, dt: 0.25 },
        cut_rate: { t: t4, columns: { value: cuts }, dt: 0.25 },
      },
      20,
    );
    const cache = new SeriesCache(source);
    const h = (key: string, columns: string[], dt: number, domain?: [number, number]): SeriesHandle => ({
      key, columns, nativeDt: dt, cache, ...(domain ? { domain } : {}),
    }); // prettier-ignore
    const peaksN = DURATION * 50;
    const raw = new Int8Array(peaksN * 2);
    for (let i = 0; i < peaksN; i++) {
      const a = Math.round(
        20 + 50 * Math.abs(Math.sin(i / 4000) * Math.sin(i / 170)) + (i % 997 === 0 ? 50 : 0),
      );
      raw[2 * i] = -a;
      raw[2 * i + 1] = a;
    }
    const peaks = buildPeakMipmap(raw, 50);
    const S = tl.segments;
    const sceneOpts: SegmentsOptions = {
      colorOf: (s, p) => {
        const d = s.data.dominant_emotion as string;
        return d in EMOTION_BY_ID ? p.emotion(d as EmotionFamilyId) : null;
      },
    };
    const defs: TrackDef[] = [
      { id: 'scenes', label: 'Scenes', icon: Clapperboard, type: 'segments', height: 30, options: sceneOpts, useData: ready(segmentsData(S.scene), `${S.scene.length} scenes`) },
      { id: 'shots', label: 'Shots', icon: Scissors, type: 'segments', height: 22, options: { labelOf: () => null }, useData: ready(segmentsData(S.shot), `${S.shot.length} shots`) },
      { id: 'chapters', label: 'Chapters', icon: BookMarked, type: 'segments', height: 24, useData: ready(segmentsData(S.chapter)) },
      { id: 'emotion', label: 'Emotion stream', icon: HeartPulse, type: 'stream', height: 72, useData: ready(h('emotion.audience', tl.catalog[0]?.columns ?? [], 1, [0, 1.3])) },
      { id: 'engagement', label: 'Engagement', icon: Activity, type: 'area', height: 44, useData: ready(h('engagement.predicted', ['value'], 1, [0, 100])) },
      { id: 'presence', label: 'Presence', icon: Users, type: 'lanes', height: 80, useData: ready(segmentsData(S.face_track), `${S.face_track.length} face tracks`) },
      { id: 'waveform', label: 'Waveform', icon: AudioLines, type: 'waveform', height: 48, useData: ready({ levels: peaks }, '540k peaks') },
      { id: 'events', label: 'Audio events', icon: Sparkle, type: 'markers', height: 28, useData: ready(segmentsData(S.audio_event)) },
      { id: 'subtitles', label: 'Subtitles', icon: Captions, type: 'segments', height: 28, useData: ready(segmentsData(S.subtitle), `${S.subtitle.length} cues`) },
      { id: 'motion', label: 'Motion', icon: LineChart, type: 'line', height: 36, useData: ready(h('motion', ['value'], 0.25, [0, 1.2])) },
      { id: 'loudness', label: 'Loudness', icon: Gauge, type: 'area', height: 36, useData: ready(h('loudness', ['value'], 0.25, [-50, -10])) },
      { id: 'cuts', label: 'Cut rate', icon: LineChart, type: 'line', height: 36, useData: ready(h('cut_rate', ['value'], 0.25, [0, 22])) },
    ]; // prettier-ignore
    return { tracks: defs, cache };
  }, []);
}

function FrameMeter() {
  const [stats, setStats] = useState({ fps: 0, p95: 0, worst: 0 });
  useEffect(() => {
    let last = performance.now();
    let raf = 0;
    const deltas: number[] = [];
    const loop = (ts: number) => {
      deltas.push(ts - last);
      last = ts;
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    const id = window.setInterval(() => {
      if (!deltas.length) return;
      const s = [...deltas].sort((a, b) => a - b);
      setStats({
        fps: 1000 / (deltas.reduce((a, b) => a + b, 0) / deltas.length),
        p95: s[Math.floor(s.length * 0.95)] ?? 0,
        worst: s[s.length - 1] ?? 0,
      });
      deltas.length = 0;
    }, 1000);
    return () => {
      cancelAnimationFrame(raf);
      window.clearInterval(id);
    };
  }, []);
  return (
    <p data-testid="frame-meter" className="tabular font-mono text-xs text-ink-muted">
      {stats.fps.toFixed(0)} fps · p95 {stats.p95.toFixed(1)} ms · worst {stats.worst.toFixed(1)} ms
    </p>
  );
}

function Lab({ player }: { player: PlayerController }) {
  const engine = useTimelineEngine(usePlayer());
  const { tracks, cache } = useLabTracks();
  useScreeningShortcuts(player, engine);
  const playing = usePlayerState((s) => s.playing);
  const [follow, setFollow] = useState<FollowMode>('smooth');
  useEffect(() => {
    window.__timelineLab = { player, engine, tracks: tracks.length };
    const off = cache.onUpdate(() => engine.invalidate());
    return () => {
      off();
      delete window.__timelineLab;
    };
  }, [player, engine, tracks, cache]);
  const dataCtx = useMemo(() => ({ movieId: -1, movie: null }), []);
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <Button size="sm" onClick={() => player.toggle()}>
          {playing ? (
            <Pause aria-hidden className="size-4" />
          ) : (
            <Play aria-hidden className="size-4" />
          )}
          {playing ? 'Pause' : 'Play'}
        </Button>
        <LiveTimecode className="text-sm" />
        <FrameMeter />
        <p className="text-xs text-ink-subtle">
          {tracks.length} tracks · 3 h synthetic film · follow {follow}
        </p>
      </div>
      <Timeline
        className="h-[640px] rounded-xl ring-1 ring-border"
        engine={engine}
        tracks={tracks}
        dataCtx={dataCtx}
        layoutNs="lab"
        thumbs={null}
        overviewPeaks={null}
        onSeek={(t, o) => player.seek(t, o)}
        follow={follow}
        onFollowChange={setFollow}
      />
    </div>
  );
}

export function DevTimelinePage() {
  const [player] = useState(() => {
    const p = new PlayerController({ fps: 24, duration: DURATION });
    return p;
  });
  const [media] = useState(() => new SyntheticMedia(DURATION));
  useEffect(() => {
    player.attach(media);
    return () => player.attach(null);
  }, [player, media]);
  return (
    <Page wide>
      <PageHeader
        eyebrow="Developer"
        title="Timeline lab"
        description="A synthetic 3 h film with 12 tracks of every type (no video decoding) for checking the 60 fps playhead target. Space plays; [ ] zoom."
      />
      <PlayerProvider controller={player}>
        <Lab player={player} />
      </PlayerProvider>
    </Page>
  );
}
