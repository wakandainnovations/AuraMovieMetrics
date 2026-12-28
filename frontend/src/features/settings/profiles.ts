import type { AnalysisProfile } from '@/lib/api';

/** What each profile does and how long it takes. Times measured in P28 (docs/PROGRESS.md). */
export const PROFILE_FACTS: Record<
  AnalysisProfile,
  { label: string; blurb: string; eta: string; realtime: number }
> = {
  fast: {
    label: 'Fast',
    blurb: 'Fewer frames, a lighter sound split',
    eta: '≈ 0.5× runtime',
    realtime: 0.5,
  },
  standard: {
    label: 'Standard',
    blurb: 'Everything, at the usual density',
    eta: '≈ 0.8–1.4× runtime',
    realtime: 1.4,
  },
  deep: {
    label: 'Deep',
    blurb: 'More frames at 1080p, the best sound split',
    eta: '≈ 2× runtime',
    realtime: 2,
  },
};
