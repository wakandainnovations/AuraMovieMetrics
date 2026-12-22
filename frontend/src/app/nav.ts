import {
  Clapperboard,
  Gauge,
  GitCompareArrows,
  Library,
  Settings,
  ShieldCheck,
  UsersRound,
  type LucideIcon,
} from 'lucide-react';

export interface NavItem {
  to: '/library' | '/analysis' | '/compare' | '/studio' | '/validation' | '/personas' | '/settings';
  label: string;
  icon: LucideIcon;
  description: string;
  /** Single-key "g then x" shortcut. */
  goKey: string;
}

/** Primary navigation (PLAN.md §9). Movie-scoped pages live under /movies/:id. */
export const NAV_ITEMS: readonly NavItem[] = [
  {
    to: '/library',
    label: 'Library',
    icon: Library,
    description: 'All movies and their analysis status',
    goKey: 'l',
  },
  {
    to: '/analysis',
    label: 'Analysis',
    icon: Gauge,
    description: 'Live pipeline monitor and job queue',
    goKey: 'a',
  },
  {
    to: '/compare',
    label: 'Compare',
    icon: GitCompareArrows,
    description: 'Overlay arcs and feature deltas',
    goKey: 'c',
  },
  {
    to: '/studio',
    label: 'Director Studio',
    icon: Clapperboard,
    description: 'Score clips, songs and takes',
    goKey: 'd',
  },
  {
    to: '/validation',
    label: 'Validation',
    icon: ShieldCheck,
    description: 'Predicted vs social reception',
    goKey: 'v',
  },
  {
    to: '/personas',
    label: 'Personas',
    icon: UsersRound,
    description: 'What each regional audience rewards and punishes',
    goKey: 'p',
  },
  {
    to: '/settings',
    label: 'Settings',
    icon: Settings,
    description: 'Data, models, providers and costs',
    goKey: 's',
  },
];

export const MOVIE_TABS = [
  { to: '/movies/$movieId/screening', label: 'Screening Room' },
  { to: '/movies/$movieId/report', label: 'Report' },
  { to: '/movies/$movieId/outlook', label: 'Outlook' },
  { to: '/movies/$movieId/scenes', label: 'Scenes' },
  { to: '/movies/$movieId/songs', label: 'Songs' },
  { to: '/movies/$movieId/cast', label: 'Cast & Crew' },
  { to: '/movies/$movieId/features', label: 'Features' },
  { to: '/movies/$movieId/analysis', label: 'Analysis' },
] as const;
