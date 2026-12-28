import {
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
  redirect,
} from '@tanstack/react-router';

import { AppShell } from '@/components/shell/app-shell';
import { AnalysisPage, MovieAnalysisPage } from '@/features/analysis/analysis-pages';
import { validateMonitorSearch } from '@/features/analysis/search';
import { ScreeningPage, validateScreeningSearch } from '@/features/screening-room/screening-page';
import { SongsPage } from '@/features/songs/songs-page';
import { LibraryPage } from '@/features/library/library-page';
import { validateLibrarySearch } from '@/features/library/search';
import { HealthPage } from '@/pages/HealthPage';
import { ComparePage } from '@/features/compare/compare-page';
import { validateCompareSearch } from '@/features/compare/search';
import { FeaturesPage } from '@/features/predictor/features-page';
import { OutlookPage } from '@/features/outlook/outlook-page';
import { MovieLayout, NotFoundPage, SettingsPage } from '@/pages/planned-pages';
import { CastCrewPage } from '@/features/credits/cast-page';
import { ReportPage } from '@/features/report/report-page';
import { validateScenesSearch } from '@/features/scenes/scene-filters';
import { ScenesPage } from '@/features/scenes/scenes-explorer';
import { validateValidationSearch } from '@/features/validation/search';
import { ValidationPage } from '@/features/validation/validation-page';
import { PersonaPage } from '@/features/personas/persona-page';
import { PersonasPage } from '@/features/personas/personas-page';
import { validatePersonaSearch } from '@/features/personas/search';
import { ClipPage } from '@/features/studio/clip-page';
import { validateStudioSearch, validateTakesSearch } from '@/features/studio/search';
import { StudioPage } from '@/features/studio/studio-page';
import { TakesPage } from '@/features/studio/takes-page';

declare module '@tanstack/react-router' {
  interface StaticDataRouteOption {
    /** Breadcrumb label; ":movie" resolves to the current movie's title. */
    crumb?: string;
  }
}

const rootRoute = createRootRoute({ component: AppShell, notFoundComponent: NotFoundPage });

const route = <P extends string>(path: P, crumb: string, component: () => React.ReactNode) =>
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

const movieChild = <P extends string>(path: P, crumb: string, component: () => React.ReactNode) =>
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
});

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}
