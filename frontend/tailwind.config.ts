import type { Config } from 'tailwindcss';
import plugin from 'tailwindcss/plugin';

import { EMOTION_FAMILIES } from './src/design/emotions';
import { SERIES } from './src/design/series';
import {
  COLOR_TOKENS,
  MOTION,
  RADII,
  SHADOWS,
  Z_LAYERS,
  type ColorToken,
} from './src/design/tokens';
import { hexToChannels } from './src/lib/color';

// "Screening Room" design system (docs/DESIGN.md). Tokens live in src/design/*.ts; this file only
// maps them to CSS variables and Tailwind keys, so components use `bg-surface-1`, `text-ink-muted`,
// `bg-emo-joy/20`, `duration-base`, `z-modal`, … and both themes come for free.

const rgbVar = (name: string) => `rgb(var(--${name}) / <alpha-value>)`;

function themeVars(theme: 'dark' | 'light'): Record<string, string> {
  const vars: Record<string, string> = {};
  for (const [k, v] of Object.entries(COLOR_TOKENS[theme])) vars[`--${k}`] = hexToChannels(v);
  for (const f of EMOTION_FAMILIES) vars[`--emo-${f.id}`] = hexToChannels(f.color[theme]);
  for (const c of SERIES) vars[`--series-${c.id}`] = hexToChannels(c[theme]);
  for (const [k, v] of Object.entries(SHADOWS[theme])) vars[`--shadow-${k}`] = v;
  return vars;
}

const tokens = plugin(({ addBase }) => {
  addBase({
    ':root, .dark': { ...themeVars('dark'), 'color-scheme': 'dark' },
    '.light': { ...themeVars('light'), 'color-scheme': 'light' },
    ':root': {
      ...Object.fromEntries(Object.entries(MOTION.duration).map(([k, v]) => [`--dur-${k}`, v])),
      ...Object.fromEntries(Object.entries(MOTION.easing).map(([k, v]) => [`--ease-${k}`, v])),
    },
  });
});

const colorKeys = Object.keys(COLOR_TOKENS.dark) as ColorToken[];

export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  darkMode: ['class', '.dark'],
  theme: {
    extend: {
      colors: {
        ...Object.fromEntries(colorKeys.map((k) => [k, rgbVar(k)])),
        emo: Object.fromEntries(EMOTION_FAMILIES.map((f) => [f.id, rgbVar(`emo-${f.id}`)])),
        series: Object.fromEntries(SERIES.map((c) => [String(c.id), rgbVar(`series-${c.id}`)])),
      },
      fontFamily: {
        sans: ['"Inter Variable"', 'Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono Variable"', '"JetBrains Mono"', 'ui-monospace', 'monospace'],
        display: ['"Fraunces Variable"', 'Fraunces', 'ui-serif', 'Georgia', 'serif'],
      },
      fontSize: {
        '2xs': ['0.6875rem', { lineHeight: '1rem' }],
      },
      borderRadius: RADII,
      boxShadow: {
        1: 'var(--shadow-1)',
        2: 'var(--shadow-2)',
        3: 'var(--shadow-3)',
        glow: 'var(--shadow-glow)',
      },
      transitionDuration: Object.fromEntries(
        Object.keys(MOTION.duration).map((k) => [k, `var(--dur-${k})`]),
      ),
      transitionTimingFunction: Object.fromEntries(
        Object.keys(MOTION.easing).map((k) => [k, `var(--ease-${k})`]),
      ),
      zIndex: Z_LAYERS,
      keyframes: {
        'fade-in': { from: { opacity: '0' }, to: { opacity: '1' } },
        'fade-out': { from: { opacity: '1' }, to: { opacity: '0' } },
        'pop-in': {
          from: { opacity: '0', transform: 'translateY(4px) scale(0.98)' },
          to: { opacity: '1', transform: 'translateY(0) scale(1)' },
        },
        'slide-in-right': { from: { transform: 'translateX(100%)' }, to: { transform: 'none' } },
        'slide-in-left': { from: { transform: 'translateX(-100%)' }, to: { transform: 'none' } },
        'toast-in': {
          from: { opacity: '0', transform: 'translateY(8px)' },
          to: { opacity: '1', transform: 'none' },
        },
        shimmer: { from: { backgroundPosition: '200% 0' }, to: { backgroundPosition: '-200% 0' } },
        'speak-pulse': {
          '0%': { boxShadow: '0 0 0 0 rgb(var(--accent) / 0.6)' },
          '70%': { boxShadow: '0 0 0 8px rgb(var(--accent) / 0)' },
          '100%': { boxShadow: '0 0 0 0 rgb(var(--accent) / 0)' },
        },
      },
      animation: {
        'fade-in': 'fade-in var(--dur-base) var(--ease-out)',
        'fade-out': 'fade-out var(--dur-fast) var(--ease-in)',
        'pop-in': 'pop-in var(--dur-base) var(--ease-out)',
        'slide-in-right': 'slide-in-right var(--dur-slow) var(--ease-out)',
        'slide-in-left': 'slide-in-left var(--dur-slow) var(--ease-out)',
        'toast-in': 'toast-in var(--dur-slow) var(--ease-out)',
        shimmer: 'shimmer 1.6s linear infinite',
        'speak-pulse': 'speak-pulse 1.4s var(--ease-out) infinite',
      },
    },
  },
  plugins: [tokens],
} satisfies Config;
