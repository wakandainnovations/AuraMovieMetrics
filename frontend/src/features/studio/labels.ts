import type { ClipContent } from '@/lib/api';

export const CONTENT_LABEL: Record<ClipContent, string> = {
  scene: 'Scene',
  song: 'Song',
  bgm: 'Background score',
};

export const GROUP_LABEL: Record<ClipContent, string> = {
  scene: 'The scene',
  song: 'The song',
  bgm: 'The score cue',
};

const suffix = (n: number) => {
  if (n % 100 >= 10 && n % 100 <= 20) return 'th';
  return { 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] ?? 'th';
};
export const ordinal = (x: number) => `${Math.round(x)}${suffix(Math.round(x))}`;
