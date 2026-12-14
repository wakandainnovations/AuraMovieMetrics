import { Link, Outlet, getRouteApi } from '@tanstack/react-router';
import { Component, HeartPulse } from 'lucide-react';

import { MOVIE_TABS } from '@/app/nav';
import { PlannedPage } from '@/components/layout/planned-page';
import { Card, CardBody, CardDescription, CardTitle } from '@/components/ui';
import { useMovieTitle } from '@/lib/api';

/* Route skeletons for every page in PLAN.md §9. Each names the prompt that builds it. */

export const AnalysisIndexPage = () => (
  <PlannedPage
    eyebrow="Analysis"
    title="Analysis Monitor"
    description="Live stage DAG with progress, ETA, logs and per-stage previews. Resume, retry or re-run any stage."
    prompt="P03"
    layout="monitor"
  />
);

export const ComparePage = () => (
  <PlannedPage
    eyebrow="Compare"
    title="Compare movies"
    description="Overlay emotional arcs and feature deltas across two or more movies."
    prompt="P19"
    layout="compare"
  />
);

export const StudioPage = () => (
  <PlannedPage
    eyebrow="Director Studio"
    title="Director Studio"
    description="Drop a clip, song or BGM, pick a scene type and get a rubric score against the benchmark library. Compare takes A/B."
    prompt="P20"
    layout="studio"
  />
);

export const ValidationPage = () => (
  <PlannedPage
    eyebrow="Validation"
    title="Social validation"
    description="Predicted vs real reception from AuraSocialMediaService: scatter, rank correlation, biggest misses, linked posts."
    prompt="P18"
    layout="validation"
  />
);

export const SettingsPage = () => (
  <PlannedPage
    eyebrow="Settings"
    title="Settings"
    description="Data directory, models, LLM provider and keys (never echoed), profiles and the cost dashboard."
    prompt="P21"
    layout="settings"
  >
    <div className="mt-8 grid gap-4 sm:grid-cols-2">
      <Link to="/settings/health" className="block rounded-2xl">
        <Card interactive>
          <CardBody className="flex items-start gap-4">
            <HeartPulse className="mt-0.5 size-5 text-accent-fg" aria-hidden />
            <div>
              <CardTitle>System health</CardTitle>
              <CardDescription>Database, migrations, ffmpeg, device and disk.</CardDescription>
            </div>
          </CardBody>
        </Card>
      </Link>
      <Link to="/dev/ui" className="block rounded-2xl">
        <Card interactive>
          <CardBody className="flex items-start gap-4">
            <Component className="mt-0.5 size-5 text-accent-fg" aria-hidden />
            <div>
              <CardTitle>Component gallery</CardTitle>
              <CardDescription>The Screening Room design system in both themes.</CardDescription>
            </div>
          </CardBody>
        </Card>
      </Link>
    </div>
  </PlannedPage>
);

const movieRoute = getRouteApi('/movies/$movieId');

/** Layout for /movies/:id/* with the movie's section tabs. */
export function MovieLayout() {
  const { movieId } = movieRoute.useParams();
  const title = useMovieTitle(movieId);
  return (
    <div>
      <div className="border-b border-border bg-surface-1/60 px-6 lg:px-10">
        <div className="mx-auto flex max-w-[1800px] items-end gap-6">
          <p className="hidden py-3 font-display text-lg font-semibold lg:block">
            {title ?? `Movie #${movieId}`}
          </p>
          <nav aria-label="Movie sections" className="-mb-px flex gap-1 overflow-x-auto">
            {MOVIE_TABS.map((t) => (
              <Link
                key={t.to}
                to={t.to}
                params={{ movieId }}
                className="whitespace-nowrap border-b-2 border-transparent px-3 py-3 text-sm font-medium text-ink-muted transition-colors duration-fast hover:text-ink data-[status=active]:border-accent data-[status=active]:text-ink"
              >
                {t.label}
              </Link>
            ))}
          </nav>
        </div>
      </div>
      <Outlet />
    </div>
  );
}

export const ScreeningPage = () => (
  <PlannedPage
    eyebrow="Screening Room"
    title="Screening Room"
    description="Player with face/emotion overlays, live rails (scene, radar, on screen, transcript, lyrics) and a multi-track timeline."
    prompt="P04 / P16"
    layout="screening"
  />
);
export const ReportPage = () => (
  <PlannedPage
    eyebrow="Movie Report"
    title="Movie Report"
    description="Rating ring and verdict, emotional arc, act structure, key-segment rubrics, songs, cast & crew strength, comparables."
    prompt="P17"
    layout="report"
  />
);
export const ScenesPage = () => (
  <PlannedPage
    eyebrow="Scenes"
    title="Scenes Explorer"
    description="Filter scenes by type, emotion, score and character with a side-by-side mini player."
    prompt="P17"
    layout="table"
  />
);
export const SongsPage = () => (
  <PlannedPage
    eyebrow="Songs"
    title="Songs"
    description="Audio, lyrics, video and placement sub-scores, lyrics view and a music features radar."
    prompt="P15 / P17"
    layout="cards"
  />
);
export const CastPage = () => (
  <PlannedPage
    eyebrow="Cast & Crew"
    title="Cast & Crew"
    description="People from credits + TMDB, screen time, emotional range, track record and identity correction."
    prompt="P17"
    layout="cards"
  />
);
export const MovieAnalysisPage = () => (
  <PlannedPage
    eyebrow="Analysis"
    title="Analysis Monitor"
    description="This movie's stage DAG, logs and per-stage previews."
    prompt="P03"
    layout="monitor"
  />
);

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-lg px-6 py-24 text-center">
      <p className="tabular font-mono text-sm text-accent-fg">404</p>
      <h1 className="mt-2 font-display text-3xl font-semibold">This reel is missing</h1>
      <p className="mt-3 text-ink-muted">The page you asked for doesn’t exist.</p>
      <Link
        to="/library"
        className="mt-6 inline-block text-accent-fg underline-offset-4 hover:underline"
      >
        Back to the Library
      </Link>
    </div>
  );
}
