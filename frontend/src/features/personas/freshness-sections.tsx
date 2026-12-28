import { CircleOff, Info } from 'lucide-react';

import { FreshnessBadge } from '@/features/archetypes/freshness-status';
import type { BreakEffect, FreshnessValidation, PersonaTraits } from '@/lib/api';

import { fmt, humanize, pct, pts, signed } from './format';
import { Section } from './persona-sections';

/* P24: the Overdue / Saturated board with its validation on history and the three spot checks,
 * and the hero image-break table. When freshness does not credibly predict this audience's
 * ratings or hits, the notice above the board says its weight is 0. */

const TH = 'px-2 py-1.5 text-left text-2xs font-medium uppercase tracking-wide text-ink-subtle';
const TD = 'px-2 py-1.5 align-top';
const NUM = 'tabular text-right';

export function FreshnessSection({ t }: { t: PersonaTraits }) {
  const f = t.freshness;
  if (!f || f.status !== 'ok') {
    return (
      <Section title="Overdue / Saturated" id="freshness">
        <p className="text-sm text-ink-muted">
          {f?.note ?? 'This version was built before freshness existed. Rebuild to add it.'}
        </p>
      </Section>
    );
  }
  const composite = f.board.some((r) => r.by_language);
  const Icon = f.active ? Info : CircleOff;
  return (
    <Section title="Overdue / Saturated" id="freshness" description={f.rule}>
      <p
        role="note"
        className={`flex items-start gap-2 rounded-lg p-3 text-sm ${f.active ? 'bg-ok/10 text-ink' : 'bg-warn/10 text-ink'}`}
      >
        <Icon
          className={`mt-0.5 size-4 shrink-0 ${f.active ? 'text-ok' : 'text-warn'}`}
          aria-hidden
        />
        {f.note}
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm" aria-label="Archetypes by freshness">
          <thead>
            <tr className="border-b border-border">
              <th className={TH}>Archetype</th>
              <th className={TH}>Status</th>
              <th className={`${TH} text-right`}>Freshness</th>
              <th className={TH}>Last hit</th>
              <th className={`${TH} text-right`}>Gap</th>
              <th className={`${TH} text-right`}>12 mo</th>
              <th className={`${TH} text-right`}>36 mo</th>
              {composite ? (
                <th className={TH}>By language</th>
              ) : (
                <th className={`${TH} text-right`}>Share (usual)</th>
              )}
            </tr>
          </thead>
          <tbody>
            {f.board.map((r) => (
              <tr key={r.id} className="border-b border-border/50" title={r.rationale}>
                <th scope="row" className={`${TD} text-left font-medium text-ink`}>
                  {r.label}
                </th>
                <td className={TD}>
                  <FreshnessBadge status={r.status} />
                </td>
                <td className={`${TD} ${NUM} text-ink`}>{fmt(r.index, 2)}</td>
                <td className={`${TD} text-ink-muted`}>
                  {r.last_hit ? (
                    <>
                      {r.last_hit.title}{' '}
                      <span className="tabular text-xs text-ink-subtle">
                        {r.last_hit.release.slice(0, 7)}
                        {r.last_hit.language ? ` · ${humanize(r.last_hit.language)}` : ''}
                      </span>
                    </>
                  ) : (
                    <span className="text-xs text-ink-subtle">no hit on record</span>
                  )}
                </td>
                <td className={`${TD} ${NUM} text-ink-muted`}>
                  {r.gap_months == null ? '—' : `${fmt(r.gap_months)} mo`}
                </td>
                <td className={`${TD} ${NUM} text-ink-muted`}>{r.releases_12m}</td>
                <td className={`${TD} ${NUM} text-ink-muted`}>{r.releases_36m}</td>
                {composite ? (
                  <td className={`${TD} text-xs text-ink-muted`}>
                    {Object.entries(r.by_language ?? {})
                      .map(([l, s]) => `${humanize(l)} ${s.index == null ? '—' : fmt(s.index, 2)}`)
                      .join(' · ')}
                  </td>
                ) : (
                  <td className={`${TD} ${NUM} text-ink-muted`}>
                    {pct(r.share_12m)}{' '}
                    <span className="text-ink-subtle">({pct(r.usual_share)})</span>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Does it predict anything?</h3>
          <ul className="space-y-1.5 text-xs text-ink-muted" aria-label="Freshness validation">
            {(['rating', 'hit'] as const).map((k) => (
              <Validation key={k} target={k} v={f.validation[k]} />
            ))}
          </ul>
          <p className="mt-1 text-2xs text-ink-subtle">
            Each past film is scored with earlier films only. {fmt(f.history.tagged)} of{' '}
            {fmt(f.history.films)} films since {f.history.from.slice(0, 4)} have archetypes.
          </p>
        </div>
        {f.spot_checks.length > 0 && (
          <div>
            <h3 className="mb-1 text-sm font-medium text-ink">Spot checks, as of release</h3>
            <ul className="space-y-1.5 text-xs text-ink-muted" aria-label="Freshness spot checks">
              {f.spot_checks.map((c) => (
                <li key={c.film}>
                  <span className="text-ink">{c.title}</span>
                  {c.status === 'ok' ? (
                    <>
                      {' '}
                      ({c.release?.slice(0, 7)}):{' '}
                      {c.index == null
                        ? 'not scored, no earlier hit of its type'
                        : `${c.overdue ? 'overdue' : 'not overdue'}, freshness ${fmt(c.index, 2)}`}
                      . {c.archetypes?.map((a) => `${a.label} ${pct(a.weight)}`).join(', ')}
                    </>
                  ) : (
                    `: ${c.status === 'not_tagged' ? 'no archetypes' : 'not in the data'}`
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Section>
  );
}

function Validation({
  target,
  v,
}: {
  target: 'rating' | 'hit';
  v: FreshnessValidation | undefined;
}) {
  const name = target === 'rating' ? 'Rating' : 'Hit rate';
  if (!v || v.status !== 'ok')
    return (
      <li>
        <span className="text-ink">{name}</span>: not enough data (n={v?.n ?? 0}); weight 0
      </li>
    );
  const show = (x: number | null | undefined) => (target === 'rating' ? signed(x) : pts(x));
  return (
    <li title={v.reason}>
      <span className="text-ink">{name}</span>: fully fresh vs not fresh {show(v.effect)} (95% CI{' '}
      {show(v.ci_low)} to {show(v.ci_high)}, n={v.n}).{' '}
      {v.credible ? `Weight ${v.weight.toFixed(2)}.` : 'Not credible: weight 0.'}
    </li>
  );
}

function Break({ e, kind }: { e: BreakEffect; kind: 'rating' | 'hit' }) {
  if (e.status !== 'ok') return <span className="text-xs text-ink-subtle">not enough data</span>;
  const v = e.delta ?? null;
  const tone = v == null || Math.abs(v) < 0.005 ? 'text-ink-muted' : v > 0 ? 'text-ok' : 'text-bad';
  return (
    <span className={`whitespace-nowrap ${tone}`}>
      {kind === 'rating' ? signed(v) : pts(v)}{' '}
      <span className="text-xs text-ink-subtle">
        ({e.n_outside} vs {e.n_inside})
      </span>
    </span>
  );
}

export function ImageBreakSection({ t }: { t: PersonaTraits }) {
  const b = t.image_break;
  if (!b) return null;
  return (
    <Section
      title="Hero image break"
      id="image-break"
      description={`How this audience takes a hero outside their usual type, against films inside it. ${b.rule}`}
    >
      {b.rows.length === 0 ? (
        <p className="text-sm text-ink-muted">
          No hero has enough films both inside and outside their usual type.
        </p>
      ) : (
        <div className="max-h-[420px] overflow-auto" tabIndex={0} role="region" aria-label="Heroes">
          <table className="w-full text-sm" aria-label="Hero image break">
            <thead className="sticky top-0 bg-surface-1">
              <tr className="border-b border-border">
                <th className={TH}>Hero</th>
                <th className={TH}>Usual type</th>
                <th className={`${TH} text-right`}>Rating outside</th>
                <th className={`${TH} text-right`}>Hit rate outside</th>
                <th className={TH}>Breaks</th>
                <th className={TH}>Sub-audiences</th>
              </tr>
            </thead>
            <tbody>
              {b.rows.map((r) => {
                const segs = Object.values(r.segments).filter((s) => s.status === 'ok');
                return (
                  <tr key={r.key} className="border-b border-border/50" title={r.rationale}>
                    <th scope="row" className={`${TD} text-left font-medium text-ink`}>
                      {r.name}{' '}
                      <span className="tabular text-xs font-normal text-ink-subtle">
                        {r.films} films
                      </span>
                    </th>
                    <td className={`${TD} text-xs text-ink-muted`}>
                      {r.usual.map((u) => `${u.label} ${pct(u.share)}`).join(', ') ||
                        'no single type today'}
                    </td>
                    <td className={`${TD} ${NUM}`}>
                      <Break e={r.rating} kind="rating" />
                    </td>
                    <td className={`${TD} ${NUM}`}>
                      <Break e={r.hit} kind="hit" />
                    </td>
                    <td className={`${TD} text-xs text-ink-muted`}>
                      {r.outside_films
                        .slice(-3)
                        .map((x) => `${x.title} (${x.release.slice(0, 4)})`)
                        .join(', ')}
                    </td>
                    <td className={`${TD} text-xs text-ink-muted`}>
                      {segs.length
                        ? segs.map((s) => `${s.label} ${signed(s.delta)}`).join(' · ')
                        : 'not enough posts'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}
