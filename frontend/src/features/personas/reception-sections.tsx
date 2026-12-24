import { Badge } from '@/components/ui';
import type { FanSplit, PersonaTraits, SummaryLine } from '@/lib/api';

import { fmt, humanize, signed } from './format';
import { Section } from './persona-sections';

/* What real audiences said about released films (the audience summaries), whether a film was
 * carried by its fans, and who has a following. */

const DRIVER: Record<FanSplit['driver'], string> = {
  fans: 'Mostly its fans',
  critics: 'Fans were harsher',
  everyone: 'Fans and others agree',
  not_enough_data: 'Too few posts to tell',
};

function Lines({ items, label }: { items: SummaryLine[]; label: string }) {
  if (!items.length) return null;
  return (
    <div>
      <p className="font-medium text-ink">{label}</p>
      <ul className="list-disc space-y-0.5 pl-4">
        {items.map((x) => (
          <li key={`${x.film}-${x.text}`}>
            {x.text}{' '}
            <span className="text-ink-subtle">
              {x.film && `${x.film}, `}
              {fmt(x.posts)} posts
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ReceptionSection({ t }: { t: PersonaTraits }) {
  const r = t.reception;
  if (!r || r.films.length === 0) return null;
  const aspects = r.aspects.filter((a) => a.status === 'ok');
  return (
    <Section
      title="What this audience praises and criticises"
      id="reception"
      description={`From the summaries of genuine posts about ${r.films.length} released films. Each film counts once, however many posts it has.`}
    >
      {aspects.length === 0 ? (
        <p className="text-sm text-ink-subtle">Not enough films per aspect yet.</p>
      ) : (
        <ul className="divide-y divide-border" aria-label="Aspects of released films">
          {aspects.map((a) => (
            <li key={a.key}>
              <details className="py-2 text-sm">
                <summary className="cursor-pointer rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg">
                  <span className="font-medium text-ink">{a.label}</span>{' '}
                  <span className="tabular text-ink-muted">
                    liked in {a.liked_in}, disliked in {a.disliked_in} of {a.films} films
                  </span>
                </summary>
                <div className="mt-2 grid gap-3 text-xs text-ink-muted md:grid-cols-2">
                  <Lines items={a.praise} label="Praised" />
                  <Lines items={a.criticism} label="Criticised" />
                </div>
              </details>
            </li>
          ))}
        </ul>
      )}
      <h3 className="mt-2 text-sm font-medium text-ink">The film, or its fans?</h3>
      <p className="text-xs text-ink-subtle">
        Net sentiment after the release (−1 to +1), by accounts that also post as fans and by
        everyone else.
        {r.fan_gap.mean != null &&
          ` On average fans are ${signed(r.fan_gap.mean)} against the others (${r.fan_gap.films} films).`}
      </p>
      <div
        role="region"
        aria-label="Fans against everyone else"
        tabIndex={0}
        className="max-h-80 overflow-auto rounded-xl border border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
      >
        <table className="w-full text-xs">
          <caption className="sr-only">Films by who liked them</caption>
          <thead className="sticky top-0 bg-surface-2 text-left text-ink-muted">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">
                Film
              </th>
              <th scope="col" className="px-3 py-2 text-right font-medium">
                Fans
              </th>
              <th scope="col" className="px-3 py-2 text-right font-medium">
                Others
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Who liked it
              </th>
            </tr>
          </thead>
          <tbody>
            {r.films.map((f) => (
              <tr key={f.key} className="border-t border-border">
                <th scope="row" className="px-3 py-2 text-left font-normal text-ink">
                  {f.film}
                </th>
                <td className="tabular px-3 py-2 text-right" title={`${f.fan_posts} posts`}>
                  {f.fan_net == null ? '—' : signed(f.fan_net)}
                </td>
                <td className="tabular px-3 py-2 text-right" title={`${f.other_posts} posts`}>
                  {f.other_net == null ? '—' : signed(f.other_net)}
                </td>
                <td className="px-3 py-2 text-ink-muted">{DRIVER[f.driver]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

export function FanbaseSection({ t }: { t: PersonaTraits }) {
  const f = t.fanbase;
  if (!f || f.rows.length === 0) return null;
  return (
    <Section
      title="Fanbases"
      id="fanbases"
      description="Heroes, heroines, directors and music directors by the number of accounts posting as their fans. A following changes a rating only once it is shown to predict Whistle."
    >
      <ol className="grid gap-x-6 gap-y-1 text-sm md:grid-cols-2" aria-label="Largest fanbases">
        {f.rows.slice(0, 20).map((r) => (
          <li key={r.key} className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 truncate text-ink">
              {r.name}{' '}
              {r.roles.map((role) => (
                <Badge key={role} tone="outline" size="sm">
                  {role === 'lead'
                    ? r.gender === 'female'
                      ? 'Heroine'
                      : r.gender === 'male'
                        ? 'Hero'
                        : 'Lead'
                    : humanize(role)}
                </Badge>
              ))}
            </span>
            <span className="tabular shrink-0 text-xs text-ink-muted">
              {fmt(r.accounts)} fans · {fmt(r.fan_posts)} posts
            </span>
          </li>
        ))}
      </ol>
    </Section>
  );
}
