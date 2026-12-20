import { useEffect, useRef } from 'react';

import { toast } from '@/components/ui';
import { usePlayerState } from '@/features/player/context';
import type { PlayerController } from '@/features/player/controller';
import { useSegments } from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { applyPreset, isPresetId } from './presets';
import { useScreeningPrefs, type PresetId } from './prefs';

/* Deep links into the Screening Room (P16):
 *   ?t=754.2      open at that time (seconds)
 *   ?scene=12     open at the start of scene 12 (numbered as the room shows them, from 1)
 *   ?song=2       open at the start of song 2 (from 1, as on the Songs page)
 *   ?preset=songs open in that layout preset (watch | analyze | audio | songs | faces)
 * `t` wins over `scene`, which wins over `song`. */

export interface ScreeningSearch {
  t?: number;
  scene?: number;
  song?: number;
  preset?: PresetId;
}

const posInt = (v: unknown) => {
  const n = Number(v);
  return v != null && v !== '' && Number.isInteger(n) && n >= 1 ? n : undefined;
};

export function validateScreeningSearch(search: Record<string, unknown>): ScreeningSearch {
  const out: ScreeningSearch = {};
  const t = Number(search.t);
  if (search.t != null && search.t !== '' && Number.isFinite(t) && t >= 0) out.t = t;
  const scene = posInt(search.scene);
  if (scene) out.scene = scene;
  const song = posInt(search.song);
  if (song) out.song = song;
  if (isPresetId(search.preset)) out.preset = search.preset;
  return out;
}

/** An absolute link to the room. Times are rounded to 0.1 s. */
export function screeningLink(movieId: number, p: ScreeningSearch, origin = window.location.origin): string {
  const q = new URLSearchParams();
  if (p.t != null) q.set('t', String(Math.round(p.t * 10) / 10));
  if (p.scene != null) q.set('scene', String(p.scene));
  if (p.song != null) q.set('song', String(p.song));
  if (p.preset) q.set('preset', p.preset);
  const qs = q.toString();
  return `${origin}/movies/${movieId}/screening${qs ? `?${qs}` : ''}`;
}; // prettier-ignore

/** Where a deep link lands, once scenes / songs are known (null = nothing to do yet). */
export function resolveStart(
  s: ScreeningSearch,
  scenes: { start_s: number; data: Record<string, unknown> }[] | undefined,
  songs: { start_s: number; data: Record<string, unknown> }[] | undefined,
): number | null {
  if (s.t != null) return s.t;
  const { scene, song } = s;
  if (scene != null) {
    const sc = scenes?.find((x) => x.data.idx === scene - 1);
    return sc ? sc.start_s : null;
  }
  if (song != null) {
    const g = songs?.find((x) => x.data.idx === song - 1);
    return g ? g.start_s : null;
  }
  return null;
}

/** Apply `?preset=` at once and seek to `?t=` / `?scene=` / `?song=` once the media is ready
 * (again whenever the link itself changes). */
export function useDeepLink(player: PlayerController, movieId: number, search: ScreeningSearch) {
  const ready = usePlayerState((s) => s.ready);
  const scenes = useSegments(movieId, 'scene', { enabled: search.scene != null }).data?.items;
  const songs = useSegments(movieId, 'song', { enabled: search.song != null }).data?.items;
  const done = useRef<string | null>(null);
  const key = `${search.t}|${search.scene}|${search.song}`;

  useEffect(() => {
    if (search.preset && useScreeningPrefs.getState().preset !== search.preset)
      applyPreset(search.preset);
  }, [search.preset]);

  useEffect(() => {
    if (!ready || done.current === key) return;
    const t = resolveStart(search, scenes, songs);
    if (t == null) {
      const waiting = (search.scene != null && !scenes) || (search.song != null && !songs);
      if (!waiting && (search.scene != null || search.song != null)) {
        done.current = key;
        toast.warning(search.scene != null ? `There is no scene ${search.scene}.` : `There is no song ${search.song}.`); // prettier-ignore
      }
      return;
    }
    done.current = key;
    if (search.t != null) player.seek(t);
    else player.seekStart(t);
  }, [player, ready, key, search, scenes, songs]);
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/** Copy a link and say so. */
export async function shareLink(url: string, what: string): Promise<void> {
  if (await copyText(url)) toast.success(`Link to ${what} copied`);
  else toast.error(`Could not copy. The link is ${url}`);
}

export const timeLabel = (t: number) => formatTimecode(t);
