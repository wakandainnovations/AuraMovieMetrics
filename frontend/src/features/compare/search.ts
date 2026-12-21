/* /compare?ids=3,7: the films being compared, in order (the first is the baseline for deltas).
 * At most four; anything that is not a positive integer is dropped. */
export interface CompareSearch {
  ids?: string;
}

export const MAX_COMPARE = 4;

export function parseIds(raw: string | undefined): number[] {
  if (!raw) return [];
  const out: number[] = [];
  for (const part of raw.split(',')) {
    const n = Number(part);
    if (Number.isInteger(n) && n > 0 && !out.includes(n)) out.push(n);
  }
  return out.slice(0, MAX_COMPARE);
}

export function validateCompareSearch(raw: Record<string, unknown>): CompareSearch {
  const ids = parseIds(
    typeof raw.ids === 'string' || typeof raw.ids === 'number' ? String(raw.ids) : undefined,
  );
  return ids.length ? { ids: ids.join(',') } : {};
}
