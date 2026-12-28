import {
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
  redirect,
  type RouteComponent,
} from '@tanstack/react-router';

import { AppShell } from '@/components/shell/app-shell';
import { validateMonitorSearch } from '@/features/analysis/search';
import { validateScreeningSearch } from '@/features/screening-room/deep-links';
import { LibraryPage } from '@/features/library/library-page';
import { validateLibrarySearch } from '@/features/library/search';
import { validateCompareSearch } from '@/features/compare/search';
import { MovieLayout, NotFoundPage } from '@/pages/movie-layout';
import { PageError, PagePending } from '@/pages/page-states';
import { validateScenesSearch } from '@/features/scenes/scene-filters';
import { validateValidationSearch } from '@/features/validation/search';
import { validatePersonaSearch } from '@/features/personas/search';
import { validateStudioSearch, validateTakesSearch } from '@/features/studio/search';

declare module '@tanstack/react-router' {
  interface StaticDataRouteOption {
    /** Breadcrumb label; ":movie" resolves to the current movie's title. */
    crumb?: string;
  }
}

// Each page is its own chunk, loaded on hover or focus of a link to it (`defaultPreload`).
const AnalysisPage = lazyRouteComponent(
  () => import('@/features/analysis/analysis-pages'),
  'AnalysisPage',
);
const CastCrewPage = lazyRouteComponent(
  () => import('@/features/credits/cast-page'),
  'CastCrewPage',
);
const ClipPage = lazyRouteComponent(() => import('@/features/studio/clip-page'), 'ClipPage');
const ComparePage = lazyRouteComponent(
  () => import('@/features/compare/compare-page'),
  'ComparePage',
);
const FeaturesPage = lazyRouteComponent(
  () => import('@/features/predictor/features-page'),
  'FeaturesPage',
);
const HealthPage = lazyRouteComponent(() => import('@/pages/HealthPage'), 'HealthPage');
const MovieAnalysisPage = lazyRouteComponent(
  () => import('@/features/analysis/analysis-pages'),
  'MovieAnalysisPage',
);
const OutlookPage = lazyRouteComponent(
  () => import('@/features/outlook/outlook-page'),
  'OutlookPage',
);
const PersonaPage = lazyRouteComponent(
  () => import('@/features/personas/persona-page'),
  'PersonaPage',
);
const PersonasPage = lazyRouteComponent(
  () => import('@/features/personas/personas-page'),
  'PersonasPage',
);
const ReportPage = lazyRouteComponent(() => import('@/features/report/report-page'), 'ReportPage');
const ScenesPage = lazyRouteComponent(
  () => import('@/features/scenes/scenes-explorer'),
  'ScenesPage',
);
const ScreeningPage = lazyRouteComponent(
  () => import('@/features/screening-room/screening-page'),
  'ScreeningPage',
);
const SettingsPage = lazyRouteComponent(
  () => import('@/features/settings/settings-page'),
  'SettingsPage',
);
const SongsPage = lazyRouteComponent(() => import('@/features/songs/songs-page'), 'SongsPage');
const StudioPage = lazyRouteComponent(() => import('@/features/studio/studio-page'), 'StudioPage');
const TakesPage = lazyRouteComponent(() => import('@/features/studio/takes-page'), 'TakesPage');
const ValidationPage = lazyRouteComponent(
  () => import('@/features/validation/validation-page'),
  'ValidationPage',
);

const rootRoute = createRootRoute({ component: AppShell, notFoundComponent: NotFoundPage });

const route = <P extends string>(path: P, crumb: string, component: RouteComponent) =>
  createRoute({ getParentRoute: () => rootRoute, path, component, staticData: { crumb } });

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/',
  beforeLoad: () => {
    throw redirect({ to: '/library' });
  },
});

const libraryRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/library',
  component: LibraryPage,
  validateSearch: validateLibrarySearch,
  staticData: { crumb: 'Library' },
});

const movieRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/movies/$movieId',
  component: MovieLayout,
  staticData: { crumb: ':movie' },
});
const movieIndex = createRoute({
  getParentRoute: () => movieRoute,
  path: '/',
  beforeLoad: ({ params }) => {
    throw redirect({ to: '/movies/$movieId/report', params });
  },
});

const movieChild = <P extends string>(path: P, crumb: string, component: RouteComponent) =>
  createRoute({ getParentRoute: () => movieRoute, path, component, staticData: { crumb } });

const settingsRoute = route('/settings', 'Settings', SettingsPage);

export const routeTree = rootRoute.addChildren([
  indexRoute,
  libraryRoute,
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/analysis',
    component: AnalysisPage,
    validateSearch: validateMonitorSearch,
    staticData: { crumb: 'Analysis' },
  }),
  movieRoute.addChildren([
    movieIndex,
    createRoute({
      getParentRoute: () => movieRoute,
      path: '/screening',
      component: ScreeningPage,
      validateSearch: validateScreeningSearch,
      staticData: { crumb: 'Screening Room' },
    }),
    movieChild('/report', 'Report', ReportPage),
    movieChild('/outlook', 'Outlook', OutlookPage),
    createRoute({
      getParentRoute: () => movieRoute,
      path: '/scenes',
      component: ScenesPage,
      validateSearch: validateScenesSearch,
      staticData: { crumb: 'Scenes' },
    }),
    movieChild('/songs', 'Songs', SongsPage),
    movieChild('/cast', 'Cast & Crew', CastCrewPage),
    movieChild('/features', 'Features', FeaturesPage),
    createRoute({
      getParentRoute: () => movieRoute,
      path: '/analysis',
      component: MovieAnalysisPage,
      validateSearch: validateMonitorSearch,
      staticData: { crumb: 'Analysis' },
    }),
  ]),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/compare',
    component: ComparePage,
    validateSearch: validateCompareSearch,
    staticData: { crumb: 'Compare' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/studio',
    component: StudioPage,
    validateSearch: validateStudioSearch,
    staticData: { crumb: 'Director Studio' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/studio/compare',
    component: TakesPage,
    validateSearch: validateTakesSearch,
    staticData: { crumb: 'Compare takes' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/studio/clips/$clipId',
    component: ClipPage,
    staticData: { crumb: 'Clip' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/validation',
    component: ValidationPage,
    validateSearch: validateValidationSearch,
    staticData: { crumb: 'Validation' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/personas',
    component: PersonasPage,
    staticData: { crumb: 'Personas' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/personas/$personaId',
    component: PersonaPage,
    validateSearch: validatePersonaSearch,
    staticData: { crumb: 'Persona' },
  }),
  settingsRoute,
  route('/settings/health', 'System health', HealthPage),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/dev/timeline',
    component: lazyRouteComponent(
      () => import('@/pages/dev-timeline/dev-timeline-page'),
      'DevTimelinePage',
    ),
    staticData: { crumb: 'Timeline lab' },
  }),
  createRoute({
    getParentRoute: () => rootRoute,
    path: '/dev/ui',
    // Dev gallery is code-split out of the main bundle.
    component: lazyRouteComponent(() => import('@/pages/dev-ui/dev-ui-page'), 'DevUiPage'),
    staticData: { crumb: 'Component gallery' },
  }),
]);

export const router = createRouter({
  routeTree,
  defaultPreload: 'intent',
  scrollRestoration: true,
  defaultErrorComponent: PageError,
  defaultPendingComponent: PagePending,
});

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}
