import { upperBound } from './math';

/** One thumbnail on a sprite sheet (from the thumbnails stage's WebVTT `#xywh=` index). */
export interface Thumb {
  start: number;
  end: number;
  url: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface ThumbIndex {
  thumbs: Thumb[];
  starts: Float64Array;
  tileW: number;
  tileH: number;
}

const TS = /(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})/;

function secs(s: string): number {
  const m = TS.exec(s);
  if (!m) return NaN;
  return (
    Number(m[1] ?? 0) * 3600 +
    Number(m[2]) * 60 +
    Number(m[3]) +
    Number(m[4]!.padEnd(3, '0')) / 1000
  );
}

/** Parse `thumbs.vtt`; sheet paths are resolved relative to the VTT's URL. */
export function parseThumbsVtt(text: string, vttUrl: string): ThumbIndex {
  const base = vttUrl.slice(0, vttUrl.lastIndexOf('/') + 1);
  const thumbs: Thumb[] = [];
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!;
    if (!line.includes('-->')) continue;
    const [a, b] = line.split('-->');
    const ref = lines[i + 1]?.trim();
    if (!a || !b || !ref) continue;
    const m = /^(.*)#xywh=(\d+),(\d+),(\d+),(\d+)$/.exec(ref);
    if (!m) continue;
    const url = /^(https?:)?\//.test(m[1]!) ? m[1]! : base + m[1]!;
    thumbs.push({
      start: secs(a),
      end: secs(b),
      url,
      x: Number(m[2]),
      y: Number(m[3]),
      w: Number(m[4]),
      h: Number(m[5]),
    });
  }
  thumbs.sort((p, q) => p.start - q.start);
  return {
    thumbs,
    starts: Float64Array.from(thumbs.map((t) => t.start)),
    tileW: thumbs[0]?.w ?? 160,
    tileH: thumbs[0]?.h ?? 90,
  };
}

export function thumbAt(idx: ThumbIndex, t: number): Thumb | null {
  const i = upperBound(idx.starts, t) - 1;
  return idx.thumbs[Math.max(0, Math.min(idx.thumbs.length - 1, i))] ?? null;
}

/** Sprite sheets as decoded images, loaded on demand and shared by every consumer. */
const images = new Map<string, HTMLImageElement>();
const waiting = new Map<string, Set<() => void>>();

export function sheetImage(url: string, onLoad?: () => void): HTMLImageElement | null {
  let img = images.get(url);
  if (!img) {
    const el = new Image();
    el.decoding = 'async';
    el.addEventListener('load', () => {
      waiting.get(url)?.forEach((cb) => cb());
      waiting.delete(url);
    });
    el.src = url;
    images.set(url, el);
    img = el;
  }
  if (img.complete && img.naturalWidth > 0) return img;
  if (onLoad) {
    const set = waiting.get(url) ?? new Set();
    set.add(onLoad); // a Set: repeated draws while loading register the callback once
    waiting.set(url, set);
  }
  return null;
}
