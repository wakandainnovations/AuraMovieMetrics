/**
 * The "faces" canvas overlay (P09; F toggles it): a box per face on screen, interpolated between
 * the 4-per-second samples, with the character's name in a pill above it and a lead marker.
 * Characters keep their rank color (design/characters.ts); extras and unclustered faces get a
 * thin grey box and no name. The overlay sits on the picture, so it always uses the dark
 * palette with dark label pills (legible on any frame), whatever the app theme.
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

export function drawFaces(ctx: CanvasRenderingContext2D, { t, content }: OverlayDrawArgs): void {
  faceBoxes.ensure(t);
  const boxes = faceBoxes.at(t);
  if (PROBE) (window as ProbeWindow).__ammFaceProbe = { t, boxes };
  if (!boxes.length) return;
  ctx.textBaseline = 'middle';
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
    ctx.globalAlpha = 1;
    if (!ch) continue;
    const role = ch.isLead && ch.role ? (LEAD_ROLE_LABEL[ch.role] ?? 'Lead') : null;
    ctx.font = FONT;
    const nameW = ctx.measureText(ch.label).width;
    ctx.font = SMALL;
    const roleW = role ? ctx.measureText(role).width + 10 : 0;
    const pillW = nameW + roleW + 16;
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
