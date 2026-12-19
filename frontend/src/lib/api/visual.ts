import { useQuery } from '@tanstack/react-query';

import { getJson } from './client';

/* Visual & cinematography (P12): tags per shot (SigLIP zero-shot over the tag bank), the
 * cinematography record (scale, angle, camera motion, colour, light, composition, aesthetics,
 * slow-mo, hero shots) and pose spans. See docs/API.md "Visual". */

/** The brief carried by shot segments (`data.visual`). */
export interface ShotVisual {
  /** Single-choice groups → tag id (null = uncertain). */
  tags: Partial<Record<string, string | null>>;
  /** Multi-label tags that are ON, strongest first. */
  on: string[];
  scale: string | null;
  angle: string | null;
  camera: string | null;
  lighting: string | null;
  /** 0–1 (1 − exp(−flow / scale)). */
  energy: number | null;
  /** LAION aesthetic, 1–10. */
  aesthetic: number | null;
  slow_motion: number | null;
  hero: number | null;
  hero_on: boolean;
  /** −1 cool … +1 warm. */
  warmth: number | null;
  palette: string[];
}

/** The brief carried by scene segments (`data.visual`). */
export interface SceneVisual {
  tags: Partial<Record<string, string | null>>;
  on: Record<string, number>;
  cut_rate: number | null;
  grading: number | null;
  aesthetic: number | null;
  hero_shots: number;
  palette: string[];
  scale_mix: Record<string, number> | null;
  mood: string | null;
}

export interface TagCatalog {
  version: string;
  groups: {
    id: string;
    label: string;
    mode: 'single' | 'multi';
    tags: { id: string; label: string }[];
  }[];
}

export interface PoseSpan {
  kind: 'song' | 'fight';
  start_s: number;
  end_s: number;
  samples: number;
  people_median?: number;
  energy?: number | null;
  sync?: number | null;
  intensity?: number | null;
  rationale?: string | null;
}

export interface VisualSummary {
  status: 'ok' | 'partial' | 'missing';
  tags: {
    available: boolean | null;
    reason: string | null;
    model: string | null;
    metrics: Record<string, unknown> | null;
  };
  cinematography: {
    letterbox: [number, number] | null;
    aesthetic_model: string | null;
    metrics: Record<string, unknown> | null;
  };
  pose: { available: boolean | null; reason: string | null; spans: PoseSpan[] };
  hero_shots: {
    idx: number;
    start_s: number;
    end_s: number;
    score: number | null;
    slow_motion: number | null;
    rationale: string | null;
    /** Named characters on screen (P09 face tracks), most screen time first. */
    on_screen: string[];
    /** The film's lead (P09 lead rank 1) is on screen: "hero shot" alone is camera treatment. */
    lead_on_screen: boolean;
  }[];
  catalog: TagCatalog;
}

/** A labelled decision with its inputs (any extra keys are the inputs). */
export interface Decision {
  label?: string | null;
  confidence?: number | null;
  score?: number | null;
  on?: boolean;
  rationale?: string | null;
  [k: string]: unknown;
}

export interface ShotDetail {
  idx: number;
  start_s: number;
  end_s: number;
  tags: { v?: string; single?: Record<string, { tag: string | null; share: number; top: [string, number][] }>; on?: Record<string, number> };
  cinematography: Partial<Record<'scale' | 'angle' | 'camera' | 'slow_motion' | 'hero' | 'lighting', Decision>> & {
    motion?: { energy: number | null; mean: number | null; subject: number | null };
    aesthetic?: number | null;
    color?: { palette: { hex: string; share: number }[]; temperature_k: number | null; warmth: number | null; saturation: number | null; colourfulness: number | null; contrast: number | null };
    composition?: { thirds: number | null; centre: number | null; symmetry: number | null; subject: { from: string } };
    quality?: { sharpness: number | null; noise_sigma: number | null };
    mood?: Record<string, number>;
  };
}; // prettier-ignore

export const visualKeys = {
  summary: (id: number) => ['movies', id, 'visual', 'summary'] as const,
  shot: (id: number, idx: number) => ['movies', id, 'visual', 'shot', idx] as const,
};

export function useVisualSummary(movieId: number | undefined) {
  return useQuery({
    queryKey: visualKeys.summary(movieId ?? -1),
    queryFn: () => getJson<VisualSummary>(`/api/movies/${movieId}/visual/summary`),
    enabled: movieId != null && movieId >= 0,
    staleTime: 60_000,
  });
}

export function useShotDetail(movieId: number | undefined, idx: number | null) {
  return useQuery({
    queryKey: visualKeys.shot(movieId ?? -1, idx ?? -1),
    queryFn: () => getJson<ShotDetail>(`/api/movies/${movieId}/visual/shots/${idx}`),
    enabled: movieId != null && movieId >= 0 && idx != null && idx >= 0,
    staleTime: 60_000,
  });
}

/** Tag id → label, from the catalogue. */
export function tagLabels(catalog: TagCatalog | undefined): Map<string, string> {
  const m = new Map<string, string>();
  for (const g of catalog?.groups ?? []) for (const t of g.tags) m.set(t.id, t.label);
  return m;
}

export const SCALE_LABELS: Record<string, string> = {
  ecu: 'Extreme close-up',
  cu: 'Close-up',
  mcu: 'Medium close-up',
  ms: 'Medium shot',
  fs: 'Full shot',
  ws: 'Wide shot',
  ews: 'Extreme wide',
};
export const CAMERA_LABELS: Record<string, string> = {
  static: 'Static',
  pan: 'Pan',
  tilt: 'Tilt',
  zoom_in: 'Zoom / push in',
  zoom_out: 'Zoom / pull out',
  handheld: 'Handheld',
  drone: 'Drone / aerial',
  tracking: 'Tracking / moving',
  unknown: 'Unknown',
};
export const LIGHTING_LABELS: Record<string, string> = {
  low_key: 'Low key',
  mid_key: 'Mid key',
  high_key: 'High key',
};
