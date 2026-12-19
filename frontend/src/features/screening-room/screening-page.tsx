import { Link, getRouteApi } from '@tanstack/react-router';
import { Film, Maximize2, PanelRightClose, PanelRightOpen } from 'lucide-react';
import { useEffect, useMemo, useState, useSyncExternalStore, type PointerEvent } from 'react';

import { Button, EmptyState, IconButton, Skeleton } from '@/components/ui';
import { useFaceOverlay } from '@/features/faces/face-overlay';
import { PlayerProvider, usePlayer, usePlayerState } from '@/features/player/context';
import { Player } from '@/features/player/player';
import { StemMixer } from '@/features/player/stem-mixer';
import type { SubtitleChoice } from '@/features/player/controls';
import { SubtitleOverlay, type OverlayCue } from '@/features/player/subtitle-overlay';
import { useThumbIndex, useWaveformPeaks } from '@/features/timeline/media-data';
import type { TrackDataCtx } from '@/features/timeline/registry';
import { listTracks, subscribeTracks } from '@/features/timeline/registry';
import { ApiSeriesSource, SeriesCache } from '@/features/timeline/series-cache';
import { Timeline, useTimelineEngine } from '@/features/timeline/timeline';
import { seriesTrackDef } from '@/features/timeline/tracks/builtin';
import {
  useMovie,
  useSegments,
  useSeriesCatalog,
  useTranscript,
  utteranceText,
  type MovieDetail,
  type TranscriptResponse,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { languageName } from '@/lib/format';

import { ScreeningContext } from './context';
import './panels/panels';
import { useScreeningPrefs, type SubtitleSource } from './prefs';
import { PanelDock, dockOf, usePanelLayout, usePanels } from './rail';
import { useSceneEditActions } from './scene-edits';
import { useScreeningShortcuts } from './shortcuts';

const route = getRouteApi('/movies/$movieId/screening');

/** Every state carries the page's h1 (visually hidden: the movie title + tab bar already label it). */
export function ScreeningPage() {
  return (
    <>
      <h1 className="sr-only">Screening Room</h1>
      <ScreeningPageBody />
    </>
  );
}

function ScreeningPageBody() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const { data: movie, isLoading, isError } = useMovie(id);

  if (isLoading)
    return (
      <div className="grid gap-3 p-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Skeleton className="aspect-video w-full" />
        <Skeleton className="h-96" />
        <Skeleton className="h-64 lg:col-span-2" />
      </div>
    );
  if (isError || !movie)
    return (
      <div className="p-8">
        <EmptyState title="Movie not found" description={`There is no movie #${movieId}.`} />
      </div>
    );
  if (!movie.media.proxy)
    return (
      <div className="p-8">
        <EmptyState
          icon={<Film />}
          title="Not ready for screening yet"
          description="The Screening Room plays the browser proxy, which the proxy stage creates during analysis."
          action={
            <Button asChild variant="secondary">
              <Link to="/movies/$movieId/analysis" params={{ movieId }}>
                Open the Analysis Monitor
              </Link>
            </Button>
          }
        />
      </div>
    );
  return (
    <PlayerProvider
      key={movie.id}
      fps={movie.media.proxy_info?.fps ?? movie.fps}
      duration={movie.duration_s}
    >
      <ScreeningRoom movie={movie} proxy={movie.media.proxy} />
    </PlayerProvider>
  );
}

/** `?t=` (seconds): open the room at that time (the Songs page's play buttons). */
export function validateScreeningSearch(search: Record<string, unknown>): { t?: number } {
  const t = Number(search.t);
  return search.t != null && Number.isFinite(t) && t >= 0 ? { t } : {};
}

/** Seek to `?t=` once the media is ready (and again whenever the link's time changes). */
function useStartAt(player: ReturnType<typeof usePlayer>) {
  const { t } = route.useSearch();
  const ready = usePlayerState((s) => s.ready);
  useEffect(() => {
    if (ready && t != null) player.seek(t);
  }, [player, ready, t]);
}

function ScreeningRoom({ movie, proxy }: { movie: MovieDetail; proxy: string }) {
  const player = usePlayer();
  useStartAt(player);
  const engine = useTimelineEngine(player);
  const prefs = useScreeningPrefs();
  const [seriesCache] = useState(() => new SeriesCache(new ApiSeriesSource(movie.id)));
  useEffect(() => seriesCache.onUpdate(() => engine.invalidate()), [seriesCache, engine]);
  const stems = movie.media.stems?.items;
  const stemKey = stems?.map((s) => s.url).join('|') ?? '';
  const mixer = useMemo(
    () => (stems?.length ? new StemMixer(player, stems) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- rebuilt only when the stem files change
    [player, stemKey],
  );
  useEffect(() => () => mixer?.destroy(), [mixer]);
  const sceneEdits = useSceneEditActions(movie.id, movie.fps);
  useFaceOverlay(movie.id);
  useScreeningShortcuts(player, engine, { sceneEdit: sceneEdits.run });

  // data shared by the timeline, the player and the panels
  const thumbs = useThumbIndex(movie).data ?? null;
  const overview = useWaveformPeaks(movie, false).levels;
  const shots = useSegments(movie.id, 'shot').data;
  const scenes = useSegments(movie.id, 'scene').data;
  const transcript = useTranscript(movie.id).data;
  const hasTranscript = !!transcript?.items.length;
  // the transcript wins once it exists, unless an embedded track was picked
  const source: SubtitleSource = hasTranscript ? prefs.subtitleSource : 'embedded';
  const subs = useSegments(movie.id, 'subtitle', {
    subtitleTrack: prefs.subtitleTrack,
    enabled: source === 'embedded',
  }).data;
  const overlayCues = useMemo<OverlayCue[]>(() => {
    if (source !== 'embedded' && transcript) {
      const lang = source;
      return transcript.items.map((u) => ({
        start_s: u.start_s,
        end_s: u.end_s,
        text: utteranceText(u, lang),
        lyrics: u.kind === 'lyrics',
        lang: lang === 'en' && u.text_en ? 'en' : u.language,
      }));
    }
    return (subs?.items ?? []).map((c) => ({ start_s: c.start_s, end_s: c.end_s, text: c.label }));
  }, [source, transcript, subs]);
  useEffect(() => {
    player.setBoundaries(
      (shots?.items ?? []).map((s) => s.start_s),
      (scenes?.items ?? []).map((s) => s.start_s),
    );
  }, [player, shots, scenes]);

  const registered = useSyncExternalStore(subscribeTracks, listTracks);
  const catalog = useSeriesCatalog(movie.id).data;
  const tracks = useMemo(() => {
    const claimed = new Set(registered.flatMap((t) => [t.id, ...(t.claims ?? [])]));
    const extra = (catalog?.items ?? [])
      .map((item) => seriesTrackDef(item, seriesCache))
      .filter((d) => !claimed.has(d.id));
    return [...registered, ...extra];
  }, [registered, catalog, seriesCache]);
  const dataCtx = useMemo<TrackDataCtx>(
    () => ({ movieId: movie.id, movie, seriesCache }),
    [movie, seriesCache],
  );

  const subtitleChoices: SubtitleChoice[] = [
    ...(hasTranscript
      ? [
          { value: 'en', label: 'Transcript: English' },
          { value: 'original', label: `Transcript: ${transcriptLanguageLabel(transcript)}` },
        ]
      : []),
    ...movie.media.subtitles
      .map((s, index) => ({ s, index }))
      .filter(({ s }) => s.kind === 'text' && s.url)
      .map(({ s, index }) => ({
        value: `track:${index}`,
        label: `Embedded: ${s.title ?? (s.language ? languageName(s.language) : `Track ${index + 1}`)}`,
      })),
  ];

  const panels = usePanels();
  const panelLayout = usePanelLayout();
  const hasBottom = panels.some((p) => dockOf(p, panelLayout) === 'bottom');
  const railVisible = prefs.railOpen && !prefs.theater;
  const follow = prefs.metricsFollow;

  const startResize = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const y0 = e.clientY;
    const h0 = prefs.timelineHeight;
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const move = (ev: globalThis.PointerEvent) =>
      prefs.set({
        timelineHeight: Math.round(
          Math.min(window.innerHeight * 0.75, Math.max(140, h0 - (ev.clientY - y0))),
        ),
      });
    const up = () => {
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
  };

  const ctx = useMemo(
    () => ({ movieId: movie.id, movie, engine, seriesCache, peaks: overview, mixer }),
    [movie, engine, seriesCache, overview, mixer],
  );

  return (
    <ScreeningContext.Provider value={ctx}>
      <div
        data-testid="screening-room"
        className="mx-auto flex h-[calc(100dvh-7.25rem)] min-h-[560px] max-w-[1800px] flex-col gap-2 p-2 lg:p-3"
      >
        <div
          className={cn(
            'grid min-h-0 flex-1 gap-2',
            railVisible && !follow && 'lg:grid-cols-[minmax(0,1fr)_340px]',
          )}
        >
          {/* the player keeps one DOM node in every mode, so playback never reloads */}
          <div
            className={cn(
              follow
                ? 'fixed bottom-4 right-4 z-overlay w-[min(420px,40vw)] overflow-hidden rounded-xl shadow-3 ring-1 ring-border'
                : 'relative col-start-1 row-start-1 min-h-0 overflow-hidden rounded-xl',
            )}
          >
            <Player
              src={proxy}
              title={movie.title}
              subtitles={subtitleChoices}
              compact={follow}
              className={follow ? 'aspect-video w-full' : 'size-full min-h-[200px]'}
              subtitleSlot={
                prefs.subtitles && overlayCues.length ? (
                  <SubtitleOverlay cues={overlayCues} raised={!follow} />
                ) : null
              }
            >
              {follow && (
                <div className="absolute right-1 top-1 flex gap-1">
                  <IconButton
                    label="Back to the full player"
                    shortcut="P"
                    size="sm"
                    className="bg-black/50 text-white hover:bg-black/70"
                    onClick={() => prefs.set({ metricsFollow: false })}
                  >
                    <Maximize2 aria-hidden />
                  </IconButton>
                </div>
              )}
            </Player>
          </div>

          {follow ? (
            <div className="col-start-1 row-start-1 min-h-0 overflow-y-auto">
              <PanelDock
                dock="rail"
                className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] items-start [&>*]:!flex-none"
              />
            </div>
          ) : (
            railVisible && (
              <aside className="hidden min-h-0 overflow-y-auto pr-0.5 lg:block">
                <PanelDock dock="rail" />
              </aside>
            )
          )}
        </div>

        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize timeline"
          onPointerDown={startResize}
          className="group -my-1 flex h-2 shrink-0 cursor-row-resize items-center justify-center"
        >
          <span className="h-1 w-12 rounded-full bg-border transition-colors group-hover:bg-border-strong" />
        </div>

        <div
          className="flex shrink-0 gap-2"
          style={{ height: follow ? Math.max(prefs.timelineHeight, 340) : prefs.timelineHeight }}
        >
          <Timeline
            className="min-w-0 flex-1 rounded-xl ring-1 ring-border"
            engine={engine}
            tracks={tracks}
            dataCtx={dataCtx}
            layoutNs="screening"
            thumbs={thumbs}
            overviewPeaks={overview}
            onSeek={(t, o) => player.seek(t, o)}
            follow={prefs.follow}
            onFollowChange={(f) => prefs.set({ follow: f })}
          />
          <IconButton
            label={prefs.railOpen ? 'Hide metrics rail' : 'Show metrics rail'}
            shortcut="M"
            size="sm"
            className="hidden lg:inline-flex"
            onClick={() => prefs.toggle('railOpen')}
          >
            {prefs.railOpen ? <PanelRightClose aria-hidden /> : <PanelRightOpen aria-hidden />}
          </IconButton>
        </div>
        {hasBottom && <PanelDock dock="bottom" className="max-h-64 shrink-0 overflow-auto" />}
      </div>
    </ScreeningContext.Provider>
  );
}

/** "Tamil" (or "Original" when the film's language is unknown or mixed). */
function transcriptLanguageLabel(t: TranscriptResponse | undefined): string {
  return t?.film_language ? languageName(t.film_language) : 'Original';
}
