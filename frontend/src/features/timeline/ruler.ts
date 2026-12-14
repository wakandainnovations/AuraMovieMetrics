import { formatTick, peaksPerPixel, ticks, timeToX, type PeakLevel, type Viewport } from './math';
import type { RenderCtx } from './registry';

const LABEL_FONT = '500 10px "JetBrains Mono Variable", ui-monospace, monospace';

/** Time ruler: major ticks with labels, minor ticks between. */
export function drawRuler(rc: RenderCtx): void {
  const { ctx, view, width, height, colors } = rc;
  const tk = ticks(view, width);
  ctx.fillStyle = colors.border;
  ctx.fillRect(0, height - 1, width, 1);
  ctx.fillStyle = colors.borderStrong;
  for (const t of tk.minor) {
    const x = Math.round(timeToX(t, view, width)) + 0.5;
    ctx.fillRect(x - 0.5, height - 5, 1, 4);
  }
  ctx.font = LABEL_FONT;
  ctx.textBaseline = 'top';
  for (const t of tk.major) {
    const x = Math.round(timeToX(t, view, width)) + 0.5;
    ctx.fillStyle = colors.borderStrong;
    ctx.fillRect(x - 0.5, height - 10, 1, 9);
    ctx.fillStyle = colors.muted;
    ctx.fillText(formatTick(t, tk.step), x + 3, 4);
  }
}

/** The whole film at a glance with the visible window outlined (drag it to pan). */
export function drawOverview(rc: RenderCtx, peaks: PeakLevel[] | null): void {
  const { ctx, width, height, duration, colors, view } = rc;
  const full: Viewport = { start: 0, end: duration || 1 };
  ctx.fillStyle = colors.s2;
  ctx.fillRect(0, 0, width, height);
  if (peaks?.length) {
    const px = peaksPerPixel(peaks, full, width);
    const mid = height / 2;
    ctx.fillStyle = colors.borderStrong;
    ctx.globalAlpha = 0.6;
    for (let x = 0; x < px.max.length; x++) {
      if (!px.has[x]) continue;
      const top = mid - px.max[x]! * (mid - 1);
      ctx.fillRect(x, top, 1, Math.max(1, (px.max[x]! - px.min[x]!) * (mid - 1)));
    }
    ctx.globalAlpha = 1;
  }
  const x0 = timeToX(view.start, full, width);
  const x1 = Math.max(x0 + 3, timeToX(view.end, full, width));
  ctx.fillStyle = colors.accent;
  ctx.globalAlpha = 0.16;
  ctx.fillRect(x0, 0, x1 - x0, height);
  ctx.globalAlpha = 1;
  ctx.strokeStyle = colors.accentFg;
  ctx.lineWidth = 1.5;
  ctx.strokeRect(x0 + 0.75, 0.75, x1 - x0 - 1.5, height - 1.5);
}
