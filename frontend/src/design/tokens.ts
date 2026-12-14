/**
 * "Screening Room" design tokens (docs/DESIGN.md). Single source: tailwind.config.ts turns these
 * into CSS variables (`:root`/`.dark` and `.light`) and Tailwind theme keys; tokens.test.ts checks
 * every text/border token for WCAG AA against every surface of its theme.
 *
 * Keep this file free of React/DOM imports: tailwind.config.ts imports it.
 */
import type { Theme } from './emotions';

export const COLOR_TOKENS = {
  dark: {
    base: '#0B0B0F', // app background (warm graphite)
    'surface-1': '#13131A', // cards, nav
    'surface-2': '#1B1B24', // raised: inputs, hovered rows
    'surface-3': '#242430', // highest: menus, selected
    border: '#2A2A36', // decorative hairlines (not relied on to identify controls)
    'border-strong': '#75737F', // control outlines, ≥ 3:1
    ink: '#ECEAE4',
    'ink-muted': '#A9A7B2',
    'ink-subtle': '#8D8B97',
    accent: '#F5B841', // amber-gold fill: primary buttons, focus, active nav
    'accent-hover': '#FFC95C',
    'accent-ink': '#1A1408', // text on accent fill
    'accent-fg': '#F5B841', // accent used as text/icon on surfaces
    ok: '#4ADE80',
    warn: '#FBBF24',
    bad: '#F87171',
    info: '#7DB2FF',
    scrim: '#05050A',
  },
  light: {
    base: '#F7F5F0', // warm paper
    'surface-1': '#FFFFFF',
    'surface-2': '#F3F0EA',
    'surface-3': '#EEEBE4',
    border: '#E2DED5',
    'border-strong': '#8A857A',
    ink: '#17161D',
    'ink-muted': '#4F4D58',
    'ink-subtle': '#65636E',
    accent: '#F5B841',
    'accent-hover': '#E8A82A',
    'accent-ink': '#1A1408',
    'accent-fg': '#8A5A00',
    ok: '#12703A',
    warn: '#8F5B00',
    bad: '#B42318',
    info: '#1D4ED8',
    scrim: '#17161D',
  },
} as const satisfies Record<Theme, Record<string, string>>;

export type ColorToken = keyof (typeof COLOR_TOKENS)['dark'];

export const SURFACE_TOKENS = ['base', 'surface-1', 'surface-2', 'surface-3'] as const;
/** Tokens used as text: must reach 4.5:1 on every surface. */
export const TEXT_TOKENS = [
  'ink',
  'ink-muted',
  'ink-subtle',
  'accent-fg',
  'ok',
  'warn',
  'bad',
  'info',
] as const;

/** Motion: 150–250 ms ease-out for UI; slower only for value animations (rings, tickers). */
export const MOTION = {
  duration: { instant: '80ms', fast: '150ms', base: '200ms', slow: '250ms', value: '900ms' },
  easing: {
    out: 'cubic-bezier(0.22, 1, 0.36, 1)',
    'in-out': 'cubic-bezier(0.65, 0, 0.35, 1)',
    in: 'cubic-bezier(0.55, 0, 1, 0.45)',
  },
} as const;

export const Z_LAYERS = {
  base: '0',
  raised: '10',
  sticky: '20',
  nav: '30',
  overlay: '40',
  modal: '50',
  popover: '60',
  toast: '70',
  tooltip: '80',
} as const;

export const RADII = { sm: '6px', md: '8px', lg: '12px', xl: '16px', '2xl': '20px' } as const;

export const SHADOWS = {
  dark: {
    1: '0 1px 2px rgb(0 0 0 / 0.4)',
    2: '0 4px 12px -2px rgb(0 0 0 / 0.5), 0 2px 4px rgb(0 0 0 / 0.3)',
    3: '0 16px 40px -8px rgb(0 0 0 / 0.65), 0 4px 12px rgb(0 0 0 / 0.35)',
    glow: '0 0 0 1px rgb(245 184 65 / 0.35), 0 8px 32px -8px rgb(245 184 65 / 0.35)',
  },
  light: {
    1: '0 1px 2px rgb(23 22 29 / 0.06)',
    2: '0 4px 12px -2px rgb(23 22 29 / 0.10), 0 2px 4px rgb(23 22 29 / 0.05)',
    3: '0 16px 40px -8px rgb(23 22 29 / 0.18), 0 4px 12px rgb(23 22 29 / 0.06)',
    glow: '0 0 0 1px rgb(138 90 0 / 0.35), 0 8px 32px -8px rgb(245 184 65 / 0.45)',
  },
} as const;
