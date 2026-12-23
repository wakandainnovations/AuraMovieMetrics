/** Rating points with a sign; what rounds to zero has none. */
export const signed = (x: number | null | undefined, d = 2) => {
  if (x == null) return '—';
  const t = Math.abs(x).toFixed(d);
  return Number(t) === 0 ? t : `${x > 0 ? '+' : '−'}${t}`;
};
