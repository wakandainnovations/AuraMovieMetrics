import { Link, getRouteApi } from '@tanstack/react-router';
import { Film, Maximize2, PanelRightClose, PanelRightOpen } from 'lucide-react';
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type PointerEvent,
} from 'react';

import { Button, EmptyState, IconButton, Skeleton } from '@/components/ui';
import { useFaceOverlay } from '@/features/faces/face-overlay';
import { PlayerProvider, usePlayer } from '@/features/player/context';
import { Player } from '@/features/player/player';
import { StemMixer } from '@/features/player/stem-mixer';
import type { SubtitleChoice } from '@/features/player/controls';
import { SubtitleOverlay, type OverlayCue } from '@/features/player/subtitle-overlay';
import { useThumbIndex, useWaveformPeaks } from '@/features/timeline/media-data';
import type { TrackDataCtx, TrackDef } from '@/features/timeline/registry';
import { listTracks, subscribeTracks } from '@/features/timeline/registry';
import { ApiSeriesSource, SeriesCache } from '@/features/timeline/series-cache';
import { Timeline, useTimelineEngine } from '@/features/timeline/timeline';
import { seriesTrackDef } from '@/features/timeline/tracks/builtin';
import {
  useMoments,
  useMovie,
  useSegments,
  useSeriesCatalog,
  useTranscript,
  utteranceText,
  type MovieDetail,
  type TranscriptResponse,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode, languageName } from '@/lib/format';
import { useEmotionStore } from '@/features/emotion/emotion-panel';

import { ScreeningContext } from './context';
import './panels/panels';
import { useScreeningPrefs, type SubtitleSource } from './prefs';
import { PanelDock, dockOf, usePanelLayout, usePanels } from './rail';
import { useSceneEditActions } from './scene-edits';
import { useScreeningShortcuts } from './shortcuts';
import { screeningLink, shareLink, useDeepLink } from './deep-links';
import { EmotionRibbon } from './emotion-ribbon';
import { FeedbackCard } from './feedback';
import { LiveHud } from './hud';
import { jumpTo, neighbourMoment } from './moments-panel';
import { PRESETS, PRESET_BY_ID, applyPreset, timelineNs } from './presets';
import { RoomToolbar } from './room-toolbar';
import '@/features/songs/song-panel';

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

export { validateScreeningSearch } from './deep-links';

/** Mark a subtree inert (React 18 has no `inert` prop). */
function useInert<T extends HTMLElement>(inert: boolean) {
  const ref = useRef<T>(null);
  useEffect(() => {
    ref.current?.toggleAttribute('inert', inert);
  }, [inert]);
  return ref;
}

function ScreeningRoom({ movie, proxy }: { movie: MovieDetail; proxy: string }) {
  const player = usePlayer();
  const search = route.useSearch();
  useDeepLink(player, movie.id, search);
  const engine = useTimelineEngine(player);
  const prefs = useScreeningPrefs();
  const preset = PRESET_BY_ID[prefs.preset] ?? PRESET_BY_ID.analyze;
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
  useEmotionStore(movie.id);
  // keep the rail layout on the preset the prefs say (e.g. after a reload)
  useEffect(() => {
    usePanelLayout.getState().switchTo(preset.id, preset.panels);
  }, [preset]);
  const moments = useMoments(movie.id).data;
  useScreeningShortcuts(player, engine, {
    sceneEdit: sceneEdits.run,
    preset: (key) => {
      const p = PRESETS.find((x) => x.key === key);
      if (p) applyPreset(p.id);
    },
    moment: (dir) => {
      if (!moments?.items.length) return;
      const m = neighbourMoment(moments.items, player.now(), dir, moments.preroll_s);
      if (m) jumpTo(player, m, moments.preroll_s);
    },
    copyLink: () => {
      const t = player.now();
      void shareLink(screeningLink(movie.id, { t }), formatTimecode(t));
    },
  });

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
  const presetTracks = preset.tracks;
  const defaultHidden = useMemo(
    () => (presetTracks ? (d: TrackDef) => !presetTracks.includes(d.id) : undefined),
    [presetTracks],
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
  const follow = prefs.metricsFollow;
  const railVisible = (prefs.railOpen || prefs.feedback) && !prefs.theater;
  const ribbon = preset.timeline === 'ribbon' && !follow;
  const railRef = useInert<HTMLElement>(!railVisible);
  // feedback mode brings its card (top of the rail) into view
  useEffect(() => {
    if (prefs.feedback) railRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  }, [prefs.feedback, railRef]);
  const [resizing, setResizing] = useState(false);

  const startResize = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const y0 = e.clientY;
    const h0 = prefs.timelineHeight;
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    setResizing(true);
    const move = (ev: globalThis.PointerEvent) =>
      prefs.set({
        timelineHeight: Math.round(
          Math.min(window.innerHeight * 0.75, Math.max(140, h0 - (ev.clientY - y0))),
        ),
      });
    const up = () => {
      setResizing(false);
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
        data-preset={preset.id}
        className="mx-auto flex h-[calc(100dvh-7.25rem)] min-h-[560px] max-w-[1800px] flex-col gap-2 p-2 lg:p-3"
      >
        <RoomToolbar movieId={movie.id} />
        <div
          className={cn(
            'grid min-h-0 flex-1 [--rail-w:320px] 2xl:[--rail-w:340px]',
            !follow &&
              'lg:grid-cols-[minmax(0,1fr)_var(--rail-cur)] lg:gap-x-[var(--rail-gap)] lg:transition-[grid-template-columns,column-gap] lg:duration-slow lg:ease-out',
          )}
          style={
            {
              '--rail-cur': railVisible ? 'var(--rail-w)' : '0px',
              '--rail-gap': railVisible ? '0.5rem' : '0px',
            } as CSSProperties
          }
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
              {prefs.hud && !follow && <LiveHud />}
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
              {prefs.feedback && <FeedbackCard />}
              <PanelDock
                dock="rail"
                className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] items-start [&>*]:!flex-none"
              />
            </div>
          ) : (
            <aside
              ref={railRef}
              aria-label="Metrics"
              aria-hidden={!railVisible || undefined}
              className={cn(
                'hidden min-h-0 min-w-0 overflow-y-auto overflow-x-hidden pr-0.5 transition-opacity duration-slow ease-out lg:block',
                railVisible ? 'opacity-100' : 'pointer-events-none opacity-0',
              )}
            >
              <div
                key={preset.id}
                className="flex w-[var(--rail-w)] animate-fade-in flex-col gap-2"
              >
                {prefs.feedback && <FeedbackCard />}
                <PanelDock dock="rail" />
              </div>
            </aside>
          )}
        </div>

        {ribbon ? (
          <div
            key="ribbon"
            className="flex h-11 shrink-0 animate-fade-in items-center gap-2 rounded-xl bg-surface-1 pl-3 pr-1 ring-1 ring-border"
          >
            <EmotionRibbon
              movieId={movie.id}
              duration={movie.duration_s ?? player.state.duration}
            />
            <RailToggle open={prefs.railOpen} onToggle={() => prefs.toggle('railOpen')} />
          </div>
        ) : (
          <>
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
              key={timelineNs(preset.id)}
              className={cn(
                'flex shrink-0 animate-fade-in gap-2',
                !resizing && 'transition-[height] duration-slow ease-out',
              )}
              style={{
                height: follow ? Math.max(prefs.timelineHeight, 340) : prefs.timelineHeight,
              }}
            >
              <Timeline
                className="min-w-0 flex-1 rounded-xl ring-1 ring-border"
                engine={engine}
                tracks={tracks}
                dataCtx={dataCtx}
                layoutNs={timelineNs(preset.id)}
                defaultHidden={defaultHidden}
                defaultOrder={presetTracks ?? undefined}
                thumbs={thumbs}
                overviewPeaks={overview}
                onSeek={(t, o) => player.seek(t, o)}
                follow={prefs.follow}
                onFollowChange={(f) => prefs.set({ follow: f })}
              />
              <RailToggle open={prefs.railOpen} onToggle={() => prefs.toggle('railOpen')} />
            </div>
          </>
        )}
        {hasBottom && !ribbon && (
          <PanelDock dock="bottom" className="max-h-64 shrink-0 overflow-auto" />
        )}
      </div>
    </ScreeningContext.Provider>
  );
}

function RailToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <IconButton
      label={open ? 'Hide metrics rail' : 'Show metrics rail'}
      shortcut="M"
      size="sm"
      className="hidden lg:inline-flex"
      onClick={onToggle}
    >
      {open ? <PanelRightClose aria-hidden /> : <PanelRightOpen aria-hidden />}
    </IconButton>
  );
}

/** "Tamil" (or "Original" when the film's language is unknown or mixed). */
function transcriptLanguageLabel(t: TranscriptResponse | undefined): string {
  return t?.film_language ? languageName(t.film_language) : 'Original';
}
