/**
 * The "faces" canvas overlay (P09; F toggles it): a box per face on screen, interpolated between
 * the 4-per-second samples, with the character's name in a pill above it and a lead marker.
 * Characters keep their rank color (design/characters.ts); extras and unclustered faces get a
 * thin grey box and no name. The overlay sits on the picture, so it always uses the dark
 * palette with dark label pills (legible on any frame), whatever the app theme.
 *
 * P10: a face seen speaking (active speaker) gets a pulsing outer glow and a sound-wave mark in
 * its pill. Under reduced motion the glow is steady. Shape (the wave mark), not only color.
 */
import { useEffect } from 'react';

import { characterColor, LEAD_ROLE_LABEL, shortLabelOf } from '@/design/characters';
import { registerOverlay, type OverlayDrawArgs } from '@/features/player/overlays';
import { fetchFaceBoxes, useCharacters } from '@/lib/api/faces';

import { FaceBoxStore, type BoxAt, type CharacterLabel } from './face-store';

export const faceBoxes = new FaceBoxStore();

/** e2e probe (mock API mode only): the boxes last drawn and the time they were drawn for. */
const PROBE = import.meta.env.DEV && import.meta.env.VITE_API_MOCKS === 'on';
type ProbeWindow = Window & { __ammFaceProbe?: { t: number; boxes: BoxAt[] } };

const FONT = '600 12px "Inter Variable", Inter, system-ui, sans-serif';
const SMALL = '600 10px "Inter Variable", Inter, system-ui, sans-serif';

const reducedMotion = () =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

/** 0..1 pulse (1.2 s period) from wall-clock time (redrawn on every playback frame). */
export function speakingPulse(nowMs: number, reduced: boolean): number {
  return reduced ? 1 : 0.5 + 0.5 * Math.sin((nowMs / 1200) * Math.PI * 2);
}

/** Three small bars: the "speaking" mark drawn in a name pill. */
function drawWaves(ctx: CanvasRenderingContext2D, x: number, cy: number, pulse: number) {
  ctx.fillStyle = '#F2F2F5';
  [4, 8, 5].forEach((h, i) => {
    const hh = h * (0.6 + 0.4 * (i === 1 ? pulse : 1 - pulse));
    ctx.fillRect(x + i * 3.5, cy - hh / 2, 2, hh);
  });
}

export function drawFaces(ctx: CanvasRenderingContext2D, { t, content }: OverlayDrawArgs): void {
  faceBoxes.ensure(t);
  const boxes = faceBoxes.at(t);
  if (PROBE) (window as ProbeWindow).__ammFaceProbe = { t, boxes };
  if (!boxes.length) return;
  ctx.textBaseline = 'middle';
  const pulse = speakingPulse(performance.now(), reducedMotion());
  const talking = faceBoxes.speakingAt(t, boxes);
  for (const b of boxes) {
    const [x0, y0, x1, y1] = b.box;
    const x = content.x + x0 * content.w;
    const y = content.y + y0 * content.h;
    const w = (x1 - x0) * content.w;
    const h = (y1 - y0) * content.h;
    const ch = b.character;
    const color = characterColor(ch?.rank, 'dark');
    ctx.strokeStyle = color;
    ctx.lineWidth = ch ? (ch.isLead ? 3 : 2) : 1;
    ctx.globalAlpha = ch ? 1 : 0.6;
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, Math.min(6, w / 6));
    ctx.stroke();
    const speaking = b.characterId != null && talking.has(b.characterId);
    if (speaking) {
      // the "speaking now" pulse: an outer ring that breathes
      const grow = 3 + 4 * pulse;
      ctx.globalAlpha = 0.35 + 0.5 * pulse;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.roundRect(x - grow, y - grow, w + 2 * grow, h + 2 * grow, Math.min(10, w / 5));
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    if (!ch) continue;
    const role = ch.isLead && ch.role ? (LEAD_ROLE_LABEL[ch.role] ?? 'Lead') : null;
    ctx.font = FONT;
    const nameW = ctx.measureText(ch.label).width;
    ctx.font = SMALL;
    const roleW = role ? ctx.measureText(role).width + 10 : 0;
    const waveW = speaking ? 14 : 0;
    const pillW = nameW + roleW + waveW + 16;
    const pillH = 20;
    const px = Math.max(content.x, Math.min(x + w / 2 - pillW / 2, content.x + content.w - pillW));
    const py = y - pillH - 4 >= content.y ? y - pillH - 4 : y + h + 4;
    ctx.fillStyle = 'rgba(11, 11, 15, 0.82)';
    ctx.beginPath();
    ctx.roundRect(px, py, pillW, pillH, 10);
    ctx.fill();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(px + 8, py + pillH / 2, 3, 0, Math.PI * 2);
    ctx.fill();
    ctx.font = FONT;
    ctx.fillStyle = '#F2F2F5';
    ctx.fillText(ch.label, px + 14, py + pillH / 2 + 0.5);
    if (role) {
      ctx.font = SMALL;
      ctx.fillStyle = '#F5B841';
      ctx.fillText(role, px + 14 + nameW + 8, py + pillH / 2 + 0.5);
    }
    if (speaking) drawWaves(ctx, px + 14 + nameW + roleW + 6, py + pillH / 2, pulse);
  }
}

registerOverlay({ id: 'faces', label: 'Face boxes', shortcut: 'F', draw: drawFaces });

export const shortLabel = shortLabelOf;

/** Binds the overlay to the movie on screen and its characters (refetches boxes after edits:
 * a correction can change which character a track belongs to). */
export function useFaceOverlay(movieId: number): void {
  const q = useCharacters(movieId);
  const updated = q.dataUpdatedAt;
  useEffect(() => {
    faceBoxes.reset((from, to) => fetchFaceBoxes(movieId, from, to));
    return () => faceBoxes.reset(null);
  }, [movieId, updated]);
  useEffect(() => {
    const m = new Map<number, CharacterLabel>();
    for (const c of q.data?.characters ?? [])
      m.set(c.id, {
        label: shortLabel(c),
        rank: c.lead_rank,
        isLead: c.is_lead,
        role: c.lead_role,
      });
    faceBoxes.setCharacters(m);
  }, [q.data]);
}
