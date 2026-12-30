import { Check, Minus, X } from 'lucide-react';

import { EmptyState, Skeleton } from '@/components/ui';
import { ReportSection } from '@/features/report/report-ui';
import { useAudienceCheck, type AudienceCheck, type PointsSaid } from '@/lib/api';

/* Our scores against what the film's real audience liked and disliked, aspect by aspect. */

type Checked = Extract<AudienceCheck, { status: 'ok' }>;
type Aspect = Checked['aspects'][number];

const AUDIENCE: Record<Aspect['audience'], string> = {
  liked: 'Liked',
  disliked: 'Disliked',
  mixed: 'Mixed',
  few: 'Too few posts',
};
const FANS: Record<NonNullable<Checked['fans']>['driver'], string> = {
  fans: 'Its fans were clearly warmer than everyone else, so part of this praise is for the people in it.',
  critics: 'Its fans were harsher than everyone else.',
  everyone: 'Fans and everyone else felt the same, so this is about the film itself.',
  not_enough_data: 'There are too few fan posts to tell fans and other viewers apart.',
};

function Agreement({ a }: { a: Aspect }) {
  const [Icon, text, tone] =
    a.agree == null
      ? [Minus, a.score == null ? 'Not measured' : 'Not clear', 'text-ink-subtle']
      : a.agree
        ? [Check, 'Agrees', 'text-ok']
        : [X, 'Differs', 'text-bad'];
  return (
    <span className={`inline-flex items-center gap-1 ${tone}`}>
      <Icon aria-hidden className="size-4" /> {text}
    </span>
  );
}

const SAID: Record<PointsSaid['items'][number]['status'], string> = {
  said: 'Yes',
  opposite: 'We said the opposite',
  missed: 'Missed',
  unknown: 'Not compared',
};

/** Whether our strengths and fixes already said what the audience said. */
function Said({ p }: { p: PointsSaid['items'][number] | undefined }) {
  if (!p) return <span className="text-ink-subtle">—</span>;
  const tone =
    p.status === 'said' ? 'text-ok' : p.status === 'unknown' ? 'text-ink-subtle' : 'text-bad';
  return (
    <>
      <span className={tone}>{SAID[p.status]}</span>
      {(p.ours ?? p.why) && (
        <span className="block text-xs text-ink-muted">{p.ours ? `“${p.ours}”` : p.why}</span>
      )}
    </>
  );
}

export function AudienceCheckSection({ movieId }: { movieId: number }) {
  const q = useAudienceCheck(movieId);
  const d = q.data;
  if (d?.status === 'not_released') return null; // no audience to compare with
  return (
    <ReportSection
      id="audience-check"
      eyebrow="Checked against real viewers"
      title="Did the audience agree?"
      lede="Our scores beside what viewers said after the release. None of it feeds this film’s rating. It teaches the next ones."
    >
      {q.isPending ? (
        <Skeleton className="h-40" />
      ) : q.isError || !d ? (
        <EmptyState title="Could not load the audience check" description={q.error?.message} />
      ) : d.status !== 'ok' ? (
        <EmptyState title="No audience summary yet" description={d.why} />
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-ink">
            We agree with the audience on{' '}
            <strong className="tabular-nums">
              {d.agreed} of {d.compared}
            </strong>{' '}
            aspects that both sides judged. {d.liked} posts praised the film and {d.disliked}{' '}
            criticised it. {d.fans && FANS[d.fans.driver]}
          </p>
          {d.points && (
            <p className="text-sm text-ink">
              Our strengths and fixes had already said{' '}
              <strong className="tabular-nums">
                {d.points.said} of {d.points.compared}
              </strong>{' '}
              clear audience points. We said the opposite on {d.points.opposite} and missed{' '}
              {d.points.missed}.{' '}
              <span className="text-ink-muted">
                We listed {d.points.ours} points. A summary covers only a few of them, so the rest
                do not count against us.
              </span>
            </p>
          )}
          <div className="overflow-x-auto rounded-2xl border border-border bg-surface-1">
            <table className="w-full text-sm">
              <caption className="sr-only">Our scores against the audience</caption>
              <thead className="bg-surface-2 text-left text-xs text-ink-muted">
                <tr>
                  {[
                    'Aspect',
                    'Audience',
                    'Our score',
                    'Match',
                    'Did we say it?',
                    'What they said',
                  ].map((h) => (
                    <th key={h} scope="col" className="px-4 py-2 font-medium">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {d.aspects.map((a) => (
                  <tr key={a.aspect} className="border-t border-border align-top">
                    <th scope="row" className="px-4 py-2 text-left font-normal text-ink">
                      {a.label}
                    </th>
                    <td className="whitespace-nowrap px-4 py-2 text-ink">
                      {AUDIENCE[a.audience]}{' '}
                      <span className="text-xs tabular-nums text-ink-muted">
                        {a.liked} for, {a.disliked} against
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2 tabular-nums text-ink">
                      {a.score == null ? '—' : Math.round(a.score)}{' '}
                      <span className="text-xs text-ink-muted">
                        {a.verdict === 'works'
                          ? 'Works'
                          : a.verdict === 'needs_work'
                            ? 'Needs work'
                            : ''}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2">
                      <Agreement a={a} />
                    </td>
                    <td className="min-w-48 px-4 py-2">
                      <Said p={d.points?.items.find((p) => p.aspect === a.aspect)} />
                    </td>
                    <td className="min-w-64 px-4 py-2 text-xs text-ink-muted">
                      {(a.audience === 'disliked' ? a.criticism : a.praise)[0]?.text ??
                        a.criticism[0]?.text}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-xs text-ink-subtle">
            “Works” means our score is at least {d.good_at}, the target the fixes above aim for, or
            50 (better than ordinary) for story, supporting cast, emotion, visuals, action, comedy
            and villain. For the direction the score is the share of viewers we expect to praise it,
            and 60 counts as liked.
          </p>
        </div>
      )}
    </ReportSection>
  );
}
