import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { FreshnessTrait, ImageBreakTrait } from './archetypes';
import { getJson, postJson } from './client';
import { jobKeys } from './movies';
import type { PersonaAlert } from './track-record';

/* Audience personas (P23). Endpoints in docs/API.md "Personas": every persona with its newest
 * version's headline, one version's traits (optionally narrowed to a sub-audience), the version
 * history with diffs, and a rebuild job. Traits are computed only from AuraSocialMediaService
 * posts and the film tables; every number carries its count (n) and a short rationale. */

export type TraitStatus = 'ok' | 'not_enough_data';

/** A film-side effect (rating or hit): shrunk delta vs the persona's base, flat and weighted. */
export interface TraitEffect {
  n: number;
  status: TraitStatus;
  delta?: number | null;
  flat?: { mean: number; base: number; delta: number; raw_delta: number; n_eff: number };
  weighted?: { mean: number; base: number; delta: number; raw_delta: number; n_eff: number };
}

/** Post-side stats: labelled genuine-opinion posts and their net sentiment. */
export interface TraitPostStats {
  posts: number;
  labelled: number;
  positive: number;
  negative: number;
  neutral: number;
  status: TraitStatus;
  net?: number | null;
  delta?: number | null;
  flat?: { net: number; base: number; delta: number; positive_share: number };
  weighted?: { net: number; base: number; delta: number; positive_share: number };
}

export interface TraitPostExample {
  uid: string;
  platform: string;
  at: string | null;
  text: string | null;
  label: string | null;
  author: string | null;
  entity: string | null;
  permalink: string | null;
  author_fan_of?: string[];
}

export interface TraitTasteItem {
  key: string;
  label: string;
  kind: string;
  target: 'rating' | 'hit';
  n: number;
  mean: number;
  base: number;
  delta: number;
  delta_flat: number | null;
  evidence: string;
}

export interface PersonaGenreTrait {
  key: string;
  genre: string;
  films: number;
  rating: TraitEffect;
  hit: TraitEffect;
  posts: TraitPostStats;
  volume: { films: number; share: number; last_12m: number; earlier: number };
  rationale: string;
}

export interface TraitLevel {
  key: string;
  level: string;
  films: number;
  rating: TraitEffect;
  hit: TraitEffect;
  rationale: string;
}

export interface PersonaPersonRow {
  key: string;
  name: string;
  films: number;
  titles: string[];
  status: TraitStatus;
  mean_rating: number | null;
  hit_rate: number | null;
  rating: TraitEffect;
  hit: TraitEffect;
  sentiment: TraitPostStats;
  opinion_posts: number;
  positive: number;
  negative: number;
  net_sentiment: number | null;
  fandom_posts: number;
  support: number | null;
  components: Partial<Record<'rating' | 'hit' | 'sentiment', number>>;
  trend: {
    rating_last_12m: number | null;
    rating_earlier: number | null;
    net_last_12m: number | null;
    net_earlier: number | null;
    posts_last_12m: number;
    posts_earlier: number;
  };
  rival_fan_negativity: number;
  rival_fandoms: Record<string, number>;
  best_billing?: number;
  /** From the cast table; absent when unknown, and in versions before 2026-12-24. */
  gender?: 'male' | 'female' | null;
  flags?: string[];
  billing?: number[];
  rationale: string;
}

/** One line of an audience summary, with the posts behind it. */
export interface SummaryLine {
  film: string | null;
  subject: string | null;
  text: string;
  posts: number;
}

/** Fans against everyone else on one film; `driver` says who carries its reception. */
export interface FanSplit {
  fan_posts: number;
  other_posts: number;
  fan_net: number | null;
  other_net: number | null;
  gap: number | null;
  driver: 'fans' | 'critics' | 'everyone' | 'not_enough_data';
}

/** What audiences said about released films (docs/API.md "Audience reception"). */
export interface PersonaReception {
  films: ({
    key: string;
    film: string;
    language: string | null;
    liked: number;
    disliked: number;
    net: number | null;
    praise: SummaryLine[];
    criticism: SummaryLine[];
  } & FanSplit)[];
  aspects: {
    key: string;
    aspect: string;
    label: string;
    status: TraitStatus;
    films: number;
    net: number | null;
    liked_in: number;
    disliked_in: number;
    praise: SummaryLine[];
    criticism: SummaryLine[];
  }[];
  fan_gap: { films: number; mean: number | null; fan_driven: string[] };
}

export interface PersonaFanbase {
  rows: {
    key: string;
    name: string;
    roles: string[];
    gender: 'male' | 'female' | null;
    fan_posts: number;
    accounts: number;
    films: number;
  }[];
  with_fans: number;
}

export interface PersonaPeopleBlock {
  rows: PersonaPersonRow[];
  top: {
    key: string;
    name: string;
    films: number;
    support: number | null;
    opinion_posts: number;
    rationale: string;
  }[];
  top_rule: string;
  shown: number;
  with_data: number;
  not_enough_data: number;
}

export interface PersonaThemeTrait extends TraitPostStats {
  id: string;
  key: string;
  label: string;
  verdict: 'rewards' | 'punishes' | 'neutral' | 'not_enough_data';
  examples: TraitPostExample[];
  /** How posts were tagged with the theme: llm / keyword / topic. */
  evidence_sources: Record<string, number>;
  /** The film-side check: films with the theme's CBFC certificates vs the base. */
  certificate: {
    certificates: string[];
    films: number;
    rating: TraitEffect;
    hit: TraitEffect;
  } | null;
  rationale: string;
}

export interface PersonaEmotionTrait extends TraitPostStats {
  key: string;
  emotion: string;
  share: number;
  rationale: string;
}

export interface PersonaSegmentBlock extends TraitPostStats {
  id: string;
  label: string;
  description: string;
  rationale?: string;
  genres: (TraitPostStats & { key: string; genre: string })[];
  /** Hero rows narrowed to this sub-audience's posts (film-side traits are the persona's). */
  heroes: PersonaPersonRow[];
  themes: (TraitPostStats & { key: string; id: string; label: string })[];
  emotions: (TraitPostStats & { key: string; emotion: string })[];
}

export interface PersonaSegmentSplit {
  key: string;
  label: string;
  gap: number;
  text: string;
  segments: Record<string, { n: number; net: number }>;
}

export interface TraitDisagreement {
  key: string;
  label: string;
  kind: string;
  text: string;
  rating: TraitEffect;
  hit: TraitEffect;
}

export interface PersonaProfileClaim {
  text: string;
  cites: string[];
}

export interface PersonaTraits {
  persona: {
    id: string;
    label: string;
    languages: string[];
    regions: string[];
    composite: string[];
  };
  version?: string;
  as_of: string;
  window: { start: string; end: string };
  recency_half_life_months: number;
  base: {
    rating: {
      n: number;
      status: TraitStatus;
      flat?: number;
      weighted?: number;
      sd?: number;
      median?: number;
      p25?: number;
      p75?: number;
      sources?: Record<string, number>;
      bombing_downweighted?: number;
    };
    hit: {
      n: number;
      status: TraitStatus;
      flat?: number;
      weighted?: number;
      counts?: Record<string, number>;
      shares?: Record<string, number>;
    };
    sentiment: { n: number; flat?: number | null; weighted?: number | null };
    rationale: string;
  };
  likes: { rating: TraitTasteItem[]; hit: TraitTasteItem[] };
  dislikes: { rating: TraitTasteItem[]; hit: TraitTasteItem[] };
  rating_vs_hit: TraitDisagreement[];
  genres: PersonaGenreTrait[];
  genre_pairs: (TraitLevel & { label: string })[];
  format: Record<string, { label: string; levels: TraitLevel[] }>;
  release_context: {
    definition: string;
    levels: TraitLevel[];
    films: {
      film: string;
      release: string;
      with: string[];
      big: boolean;
      rating: number | null;
      hit_label: string | null;
    }[];
  };
  people: {
    heroes: PersonaPeopleBlock;
    directors: PersonaPeopleBlock;
    music_directors: PersonaPeopleBlock;
    supporting: PersonaPeopleBlock;
  };
  cross_language: {
    languages: (TraitPostStats & {
      key: string;
      language: string;
      rationale: string;
      films_talked_about: number;
      top_films: {
        film: string;
        posts: number;
        net: number | null;
        rating: number | null;
        hit_label: string | null;
      }[];
    })[];
    dubbed_releases: {
      film: string;
      source_language: string | null;
      languages: string[];
      rating: number | null;
      hit_label: string | null;
    }[];
    dubbed_summary: {
      n: number;
      mean_rating: number | null;
      base: number | null;
      hit_share: number | null;
    };
  };
  themes: PersonaThemeTrait[];
  emotions: PersonaEmotionTrait[];
  aspects: {
    topics: (TraitPostStats & { key: string; topic: string; share: number })[];
    feedback: {
      key: string;
      aspect: string;
      liked: number;
      disliked: number;
      liked_share: number | null;
      films: number;
    }[];
  };
  /** Absent in versions built before 2026-12-24. */
  reception?: PersonaReception;
  fanbase?: PersonaFanbase;
  segments: Record<string, PersonaSegmentBlock>;
  segment_splits: PersonaSegmentSplit[];
  segment_agreements: PersonaSegmentSplit[];
  flags: {
    rival_fan: {
      rule: string;
      posts: number;
      by_hero: {
        hero: string;
        kind?: 'hero' | 'film';
        posts: number;
        rival_fandoms: Record<string, number>;
        examples: TraitPostExample[];
      }[];
    };
    bursts: {
      rule: string;
      posts: number;
      clusters: number;
      items: {
        target: string;
        direction: string;
        posts: number;
        authors: number;
        from: string;
        to: string;
        low_history_share: number;
        examples: TraitPostExample[];
      }[];
    };
    rating_bombing: {
      rule: string;
      films: {
        film: string;
        release: string;
        rating_10: number;
        expected: number;
        residual: number;
        hit_label: string | null;
        vote_band: number;
        median_band_for_budget: number;
        genuine_sentiment: number | null;
        sentiment_posts: number;
        weight: number;
      }[];
    };
  };
  coverage: {
    films: number;
    rated_films: number;
    hit_labelled_films: number;
    candidate_posts: number;
    genuine_opinion_posts: number;
    fan_posts: number;
    films_with_posts: number;
    share_films_with_posts?: number;
    posts_per_segment: Record<string, number>;
    fan_war_dropped: number;
    burst_dropped: number;
    dropped_invalid: number;
    excluded: number;
    language_weights: Record<string, number>;
    unresolved_aliases?: string[];
    /** The source deletes post text after 28 days; text signals are captured before that. */
    text_signals?: {
      with_text: number;
      from_capture: number;
      text_lost_uncaptured: number;
      saved?: number;
    };
    note?: string;
    [k: string]: unknown;
  };
  /** P24; absent in versions built before it. */
  freshness?: FreshnessTrait | undefined;
  image_break?: ImageBreakTrait | undefined;
  profile: {
    method: 'llm' | 'template';
    summary: string;
    loves: PersonaProfileClaim[];
    punishes: PersonaProfileClaim[];
    model?: string;
    error?: string;
  };
}

export interface PersonaDiffItem {
  key: string;
  label?: string;
  target?: string;
  kind?: string;
  text: string;
  from?: number | string | null;
  to?: number | string | null;
  change?: number | null;
}

export interface PersonaVersionSummary {
  id: number;
  persona_id: string;
  version: string;
  status: 'building' | 'ready' | 'failed';
  as_of: string;
  window_start: string;
  window_end: string;
  built_at: string | null;
  taxonomy_version: string;
  input_hashes: Record<string, unknown> | null;
  diff: { from_version: string | null; summary: string; items: PersonaDiffItem[] } | null;
  error: string | null;
  job_id: number | null;
  headline: {
    rated_films: number | null;
    genuine_opinion_posts: number | null;
    rating_base: number | null;
    hit_rate: number | null;
    top_like: TraitTasteItem | null;
    top_hero: string | null;
    summary: string | null;
  };
}

export interface PersonaCard {
  id: string;
  label: string;
  enabled: boolean;
  languages: string[];
  regions: string[];
  composite: string[];
  latest: PersonaVersionSummary | null;
  rebuild_due: boolean;
  rebuild_reason: string;
  /** The track record says the persona is getting worse (P26). */
  alerts: PersonaAlert[];
}

export interface PersonaSegmentInfo {
  id: string;
  label: string;
  description: string;
}

export interface PersonaList {
  items: PersonaCard[];
  segments: PersonaSegmentInfo[];
  taxonomy_version: string;
  cadence: string;
  window_years: number;
  active_job: { id: number; status: string; personas: string[] | null } | null;
}

export interface PersonaDetail {
  persona: PersonaCard;
  version: PersonaVersionSummary;
  traits: PersonaTraits;
  segment: string;
  segment_traits?: PersonaSegmentBlock;
}

export const personaKeys = {
  all: ['personas'] as const,
  list: ['personas', 'list'] as const,
  detail: (id: string, version?: string) => ['personas', 'detail', id, version ?? null] as const,
  versions: (id: string) => ['personas', 'versions', id] as const,
};

export const fetchPersonas = () => getJson<PersonaList>('/api/personas');
export const fetchPersona = (id: string, version?: string) =>
  getJson<PersonaDetail>(`/api/personas/${encodeURIComponent(id)}`, { version });
export const fetchPersonaVersions = (id: string) =>
  getJson<{ items: PersonaVersionSummary[] }>(`/api/personas/${encodeURIComponent(id)}/versions`);
export const rebuildPersona = (id: string, force = false) =>
  postJson<{ job_id: number; personas: string[] }>(
    `/api/personas/${encodeURIComponent(id)}/rebuild`,
    { force },
  );

export function usePersonas() {
  return useQuery({
    queryKey: personaKeys.list,
    queryFn: fetchPersonas,
    refetchInterval: (q) => (q.state.data?.active_job ? 4000 : false),
  });
}

export function usePersona(id: string, version?: string) {
  return useQuery({
    queryKey: personaKeys.detail(id, version),
    queryFn: () => fetchPersona(id, version),
    retry: false,
  });
}

export function usePersonaVersions(id: string) {
  return useQuery({ queryKey: personaKeys.versions(id), queryFn: () => fetchPersonaVersions(id) });
}

export function useRebuildPersona() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: string; force?: boolean }) => rebuildPersona(v.id, v.force ?? false),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: personaKeys.all });
      void qc.invalidateQueries({ queryKey: ['jobs'] });
      void qc.invalidateQueries({ queryKey: jobKeys.active });
    },
  });
}
