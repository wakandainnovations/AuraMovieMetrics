import type { FeatureMeta, FeatureValue } from '@/lib/api';

/** A feature value for display: lists joined, booleans as Yes/No, null as an em dash. */
export function formatFeature(
  v: FeatureValue | undefined,
  meta?: Pick<FeatureMeta, 'type'>,
): string {
  if (v == null) return '—';
  if (Array.isArray(v)) return v.length ? v.join(', ') : '—';
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  if (typeof v === 'number') {
    if (meta?.type === 'integer') return String(Math.round(v));
    return Number.isInteger(v) ? String(v) : v.toLocaleString('en', { maximumFractionDigits: 3 });
  }
  return String(v).replace(/_/g, ' ');
}
