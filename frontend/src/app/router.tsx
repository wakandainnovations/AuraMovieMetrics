import {
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
  redirect,
} from '@tanstack/react-router';

import { AppShell } from '@/components/shell/app-shell';
import { LibraryPage } from '@/features/library/library-page';
import { validateLibrarySearch } from '@/features/library/search';
import { HealthPage } from '@/pages/HealthPage';
import {
  AnalysisIndexPage,
  CastPage,
  ComparePage,
  MovieAnalysisPage,
  MovieLayout,
  NotFoundPage,
  ReportPage,
  ScenesPage,
  ScreeningPage,
  SettingsPage,
  SongsPage,
  StudioPage,
  ValidationPage,
} from '@/pages/planned-pages';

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
  route('/analysis', 'Analysis', AnalysisIndexPage),
  movieRoute.addChildren([
    movieIndex,
    movieChild('/screening', 'Screening Room', ScreeningPage),
    movieChild('/report', 'Report', ReportPage),
    movieChild('/scenes', 'Scenes', ScenesPage),
    movieChild('/songs', 'Songs', SongsPage),
    movieChild('/cast', 'Cast & Crew', CastPage),
    movieChild('/analysis', 'Analysis', MovieAnalysisPage),
  ]),
  route('/compare', 'Compare', ComparePage),
  route('/studio', 'Director Studio', StudioPage),
  route('/validation', 'Validation', ValidationPage),
  settingsRoute,
  route('/settings/health', 'System health', HealthPage),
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
