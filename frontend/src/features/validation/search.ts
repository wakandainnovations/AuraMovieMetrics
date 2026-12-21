/* /validation?movie=<id>: which film's validation is shown (default: the first with social data). */
export interface ValidationSearch {
  movie?: number;
}

export function validateValidationSearch(raw: Record<string, unknown>): ValidationSearch {
  const n = Number(raw.movie);
  return Number.isInteger(n) && n > 0 ? { movie: n } : {};
}
