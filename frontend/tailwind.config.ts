import type { Config } from 'tailwindcss';

// Minimal "Screening Room" tokens (PLAN.md §9). The full design system arrives in P02 (docs/DESIGN.md).
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        base: '#0B0B0F',
        surface: { 1: '#13131A', 2: '#1B1B24' },
        accent: '#F5B841',
        ink: { DEFAULT: '#ECEAE4', muted: '#A3A1AB' },
        ok: '#4ADE80',
        warn: '#FBBF24',
        bad: '#F87171',
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'monospace'],
      },
      borderRadius: { xl: '12px', '2xl': '16px' },
    },
  },
  plugins: [],
} satisfies Config;
