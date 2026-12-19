import type { ReactionKind } from '@/lib/api';

/* Virtual-audience reactions (P14). The glyph is the icon (drawn on the timeline canvas and in
 * the UI); it always travels with its label, so meaning never rests on the glyph or colour. */

export interface ReactionMeta {
  label: string;
  glyph: string;
}

export const REACTIONS: Record<ReactionKind | 'drop', ReactionMeta> = {
  laugh: { label: 'Laugh', glyph: '😂' },
  whistle: { label: 'Whistle / cheer', glyph: '📣' },
  applause: { label: 'Applause', glyph: '👏' },
  gasp: { label: 'Gasp', glyph: '😮' },
  tears: { label: 'Tears', glyph: '😢' },
  cringe: { label: 'Cringe', glyph: '😬' },
  boredom: { label: 'Boredom', glyph: '🥱' },
  drop: { label: 'Attention drop', glyph: '📱' },
};

export const REACTION_ORDER: ReactionKind[] = ['whistle', 'applause', 'laugh', 'gasp', 'tears', 'cringe', 'boredom']; // prettier-ignore

export const reactionMeta = (k: string | null | undefined): ReactionMeta =>
  REACTIONS[(k ?? '') as ReactionKind] ?? { label: k ?? 'Reaction', glyph: '•' };
