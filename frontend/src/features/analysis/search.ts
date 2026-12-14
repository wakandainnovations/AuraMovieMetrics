export interface MonitorSearch {
  job?: number;
}

/** `?job=<id>` on /analysis and /movies/:id/analysis. */
export function validateMonitorSearch(raw: Record<string, unknown>): MonitorSearch {
  const n = Number(raw.job);
  return Number.isInteger(n) && n > 0 ? { job: n } : {};
}
