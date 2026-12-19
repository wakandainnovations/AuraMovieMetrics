import { THEME_COLORS, THEME_MUTED } from '@/design/audio';
import type { Theme } from '@/design/emotions';
import type { LyricLine, SongLyrics } from '@/lib/api';

/* Pure helpers for the songs UI (P15): section styling, radar geometry and the karaoke
 * lookups (which song, line and word is playing). */

export const SECTION: Record<
  string,
  { short: string; label: string; color: (t: Theme) => string }
> = {
  chorus: { short: 'C', label: 'Chorus', color: () => '#F5B841' },
  verse: { short: 'V', label: 'Verse', color: (t) => THEME_COLORS[t][4] ?? THEME_MUTED[t] },
  bridge: { short: 'B', label: 'Bridge', color: (t) => THEME_COLORS[t][6] ?? THEME_MUTED[t] },
  intro: { short: 'I', label: 'Intro', color: (t) => THEME_MUTED[t] },
  outro: { short: 'O', label: 'Outro', color: (t) => THEME_MUTED[t] },
  interlude: { short: '~', label: 'Interlude', color: (t) => THEME_MUTED[t] },
  interruption: { short: '×', label: 'Dialogue', color: () => 'transparent' },
};
const FALLBACK = { short: '?', label: 'Section', color: (t: Theme) => THEME_MUTED[t] };
export const sectionInfo = (label: string) => SECTION[label] ?? FALLBACK;

/** Polygon points for a radar (values 0..1, missing → 0) on a circle of radius `r`. */
export function radarPoints(values: (number | null)[], c: number, r: number): [number, number][] {
  const n = values.length;
  return values.map((v, i) => {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
    const k = Math.max(0, Math.min(1, v ?? 0));
    return [c + r * k * Math.cos(a), c + r * k * Math.sin(a)];
  });
}

/** Index of the song playing at `t` (−1 between songs). */
export function songAt(songs: Pick<SongLyrics, 'start_s' | 'end_s'>[], t: number): number {
  return songs.findIndex((s) => s.start_s <= t && t < s.end_s);
}

/** The current line: the last one started by `t`, held for `holdS` after it ends (−1 before the
 * first line, or in a long gap). */
export function lineAt(
  lines: Pick<LyricLine, 'start_s' | 'end_s'>[],
  t: number,
  holdS = 3,
): number {
  let lo = 0;
  let hi = lines.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if ((lines[mid]?.start_s ?? Infinity) <= t) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  if (ans >= 0 && t > (lines[ans]?.end_s ?? 0) + holdS) return -1;
  return ans;
}

/** Index of the word being sung at `t` (−1 before the first). */
export function wordIndexAt(words: LyricLine['words'], t: number): number {
  let ans = -1;
  for (let i = 0; i < words.length; i++) {
    if ((words[i]?.[0] ?? Infinity) <= t) ans = i;
    else break;
  }
  return ans;
}
