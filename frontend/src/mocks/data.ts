/**
 * Fictional seed library for the MSW mocks (P02 → replaced by the real API in P03). Titles are made
 * up on purpose: no real film is shown with invented scores.
 */
import type { EmotionShare, MovieSummary } from '@/lib/api/types';

type Seed = Pick<MovieSummary, 'title' | 'year' | 'languages' | 'duration_s' | 'status'> &
  Partial<MovieSummary>;

const e = (...pairs: [EmotionShare['family'], number][]): EmotionShare[] =>
  pairs.map(([family, share]) => ({ family, share }));

const SEEDS: Seed[] = [
  {
    title: 'Kaala Samudram',
    original_title: 'కాల సముద్రం',
    year: 2025,
    languages: ['te'],
    duration_s: 9240,
    status: 'analyzed',
    overall_rating: 8.6,
    verdict: 'Mass elevation peaks land; second-half sag',
    top_emotions: e(['heroism', 0.31], ['tension', 0.22], ['joy', 0.14]),
  },
  {
    title: 'Neelakasham',
    year: 2024,
    languages: ['ml'],
    duration_s: 8100,
    status: 'analyzed',
    overall_rating: 9.1,
    main_rating: {
      value: 8.4,
      low: 7.1,
      high: 9.7,
      persona_id: 'malayalam',
      persona_label: 'Malayalam',
    },
    verdict: 'Quiet, devastating, superbly paced',
    top_emotions: e(['sadness', 0.34], ['calm', 0.2], ['love', 0.18]),
  },
  {
    title: 'Vettai Raja',
    original_title: 'வேட்டை ராஜா',
    year: 2025,
    languages: ['ta'],
    duration_s: 9960,
    status: 'analyzed',
    overall_rating: 7.2,
    verdict: 'Strong hero intro, generic climax',
    top_emotions: e(['heroism', 0.28], ['anger', 0.21], ['tension', 0.17]),
  },
  {
    title: 'Dil Ki Dastaan',
    year: 2023,
    languages: ['hi'],
    duration_s: 8820,
    status: 'analyzed',
    overall_rating: 6.4,
    verdict: 'Songs carry a thin romance',
    top_emotions: e(['love', 0.36], ['joy', 0.21], ['sadness', 0.12]),
  },
  {
    title: 'Antariksha',
    year: 2026,
    languages: ['kn', 'en'],
    duration_s: 7680,
    status: 'analyzing',
    progress: 0.42,
    top_emotions: [],
  },
  {
    title: 'Mounam',
    year: 2022,
    languages: ['te'],
    duration_s: 7320,
    status: 'analyzed',
    overall_rating: 7.8,
    verdict: 'Twist lands; interval block is the high point',
    top_emotions: e(['fear', 0.27], ['tension', 0.25], ['surprise', 0.15]),
  },
  {
    title: 'The Last Monsoon',
    year: 2024,
    languages: ['en', 'hi'],
    duration_s: 6900,
    status: 'analyzed',
    overall_rating: 8.1,
    verdict: 'Elegant drama with standout score',
    top_emotions: e(['calm', 0.26], ['sadness', 0.24], ['love', 0.16]),
  },
  {
    title: 'Bhakti Marg',
    year: 2021,
    languages: ['hi'],
    duration_s: 9000,
    status: 'analyzed',
    overall_rating: 5.8,
    verdict: 'Devotional peaks, sluggish middle',
    top_emotions: e(['devotion', 0.33], ['calm', 0.2], ['boredom', 0.14]),
  },
  {
    title: 'Puli Vettai',
    year: 2026,
    languages: ['ta'],
    duration_s: null,
    status: 'queued',
    progress: 0,
    top_emotions: [],
  },
  {
    title: 'Chirunavvu',
    year: 2020,
    languages: ['te'],
    duration_s: 8400,
    status: 'analyzed',
    overall_rating: 6.9,
    verdict: 'Comedy track works; leads lack chemistry',
    top_emotions: e(['joy', 0.38], ['love', 0.17], ['surprise', 0.11]),
  },
  {
    title: 'Raat Ke Saaye',
    year: 2025,
    languages: ['hi'],
    duration_s: 7560,
    status: 'failed',
    top_emotions: [],
  },
  {
    title: 'Kadal Kanni',
    year: 2023,
    languages: ['ml', 'ta'],
    duration_s: 8640,
    status: 'analyzed',
    overall_rating: 8.8,
    verdict: 'Gorgeous visuals, layered performances',
    top_emotions: e(['love', 0.24], ['calm', 0.22], ['surprise', 0.16]),
  },
  {
    title: 'Agni Path',
    year: 2022,
    languages: ['te'],
    duration_s: 10020,
    status: 'analyzed',
    overall_rating: 4.7,
    verdict: 'Loud, long and emotionally flat',
    top_emotions: e(['anger', 0.29], ['boredom', 0.22], ['heroism', 0.18]),
  },
  {
    title: 'Sapno Ka Shehar',
    year: 2026,
    languages: ['hi'],
    duration_s: 8280,
    status: 'new',
    top_emotions: [],
  },
];

export function seedMovies(now = Date.now()): MovieSummary[] {
  return SEEDS.map((s, i) => {
    const created = new Date(now - (i * 2.7 + 0.2) * 86_400_000).toISOString();
    return {
      id: i + 1,
      original_title: null,
      analysis_profile: 'standard',
      tmdb_id: null,
      poster_url: null,
      overall_rating: null,
      main_rating: null,
      verdict: null,
      progress: null,
      top_emotions: [],
      partial: null,
      ...s,
      created_at: created,
      updated_at: created,
    };
  });
}
