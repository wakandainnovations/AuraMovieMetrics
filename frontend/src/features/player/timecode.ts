/** `mm:ss`, or SMPTE-style `h:mm:ss:ff` when `fps` is given (hours always shown with frames, so
 * `0:14:48:00` never reads as 14 hours). Robust to frame-centered times. */
export function formatFrameTimecode(seconds: number, fps?: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '--:--';
  const whole = Math.floor(seconds + 1e-9);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  const base = h > 0 || fps ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  if (!fps) return base;
  const ff = Math.min(Math.ceil(fps) - 1, Math.floor((seconds - whole) * fps + 1e-6));
  return `${base}:${pad(Math.max(0, ff))}`;
}
