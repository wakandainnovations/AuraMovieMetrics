import { Link, getRouteApi } from '@tanstack/react-router';
import { ArrowDown, ArrowUp, Check, Scale } from 'lucide-react';
import { useMemo, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Badge,
  Card,
  CardBody,
  EmptyState,
  Skeleton,
  Tabs,
  TabsList,
  TabsTrigger,
} from '@/components/ui';
import { OverlayChart } from '@/features/compare/overlay-chart';
import { parseIds } from '@/features/compare/search';
import { useTakeComparison, type CompareReason, type TakeComparison } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';

import { Feedback } from './clip-page';
import { GROUP_LABEL } from './labels';
import { SyncedPlayers } from './players';

/* /studio/compare?clips=1,2 (P27): takes on one clock, their criteria side by side, and which to
 * use. The recommendation counts only what could be measured in every take. */

const route = getRouteApi('/studio/compare');

export function TakesPage() {
  const search = route.useSearch();
  const ids = useMemo(() => parseIds(search.clips), [search.clips]);
  const q = useTakeComparison(ids);
  const project = q.data?.clips[0]?.project_id;
  return (
    <Page wide>
      <PageHeader
        eyebrow={
          <Link to="/studio" search={project ? { project } : {}} className="hover:underline">
            Director Studio
          </Link>
        }
        title="Compare takes"
      />
      {ids.length < 2 ? (
        <EmptyState
          className="mt-10"
          icon={<Scale className="size-6" aria-hidden />}
          title="Pick two to four takes"
          description="Tick them on their project’s page."
        />
      ) : q.isError ? (
        <EmptyState
          className="mt-10"
          title="Could not compare these clips"
          description={q.error.message}
        />
      ) : !q.data ? (
        <Skeleton className="mt-8 h-96" />
      ) : (
        <Takes data={q.data} />
      )}
    </Page>
  );
}

function Takes({ data }: { data: TakeComparison }) {
  const [align, setAlign] = useState<'key' | 'start'>('key');
  const { clips, recommendation: rec } = data;
  const sameScene = new Set(clips.map((c) => c.scene_name)).size === 1;
  const name = (c: (typeof clips)[number]) =>
    sameScene ? `Take ${c.take}` : `${c.scene_name}, take ${c.take}`;
  const mark = (c: (typeof clips)[number]) => data.marks[c.id] ?? null;
  // the take the reasons are about, also when the call is too close
  const lead =
    clips.find((c) => c.id === rec.clip_id) ??
    [...clips].sort((a, b) => (mark(b) ?? 0) - (mark(a) ?? 0))[0];
  const leadName = lead ? name(lead) : 'It';
  const hasKey = clips.every((c) => c.key_moment.what !== 'start');
  const byKey = hasKey && align === 'key';
  const anchor = (c: (typeof clips)[number]) => (byKey ? c.key_moment.t : 0);

  const curves = clips.filter((c) => c.curve.length > 1);
  const lo = Math.floor(Math.min(...clips.map((c) => -anchor(c))));
  const hi = Math.ceil(Math.max(...clips.map((c) => c.curve.length - 1 - anchor(c))));
  const secs = Array.from({ length: Math.max(2, hi - lo + 1) }, (_, i) => lo + i);
  const groups = [...new Set(data.criteria.map((c) => c.group))];
  return (
    <>
      <section
        aria-label="Recommendation"
        className="mt-6 rounded-2xl bg-surface-1 p-6 shadow-1 ring-1 ring-border"
      >
        <p className="flex items-start gap-3 font-display text-xl font-semibold text-ink">
          {rec.clip_id != null ? (
            <Check className="mt-1 size-5 shrink-0 text-ok" aria-hidden />
          ) : (
            <Scale className="mt-1 size-5 shrink-0 text-ink-subtle" aria-hidden />
          )}
          {rec.text}
        </p>
        <div className="mt-4 grid gap-6 md:grid-cols-2">
          <Reasons title={`Where ${leadName} is ahead`} rows={rec.reasons} up />
          <Reasons title={`Where ${leadName} is behind`} rows={rec.cautions} />
        </div>
        <p className="mt-4 text-xs text-ink-subtle">
          Like for like, on the {data.shared} criteria measured in every take:{' '}
          {clips.map((c) => `${name(c)} ${mark(c)?.toFixed(1) ?? 'not scored'}`).join(', ')}. A
          take’s own score also counts what only it could be measured on.
        </p>
      </section>
      <section className="mt-8">
        {hasKey && (
          <Tabs
            value={align}
            onValueChange={(v) => setAlign(v as 'key' | 'start')}
            className="mb-4"
          >
            <TabsList aria-label="Line up by">
              <TabsTrigger value="key">Line up the key moment</TabsTrigger>
              <TabsTrigger value="start">Line up the start</TabsTrigger>
            </TabsList>
          </Tabs>
        )}
        <SyncedPlayers
          label="Takes side by side"
          items={clips.map((c) => ({
            id: String(c.id),
            label: name(c),
            note: `${c.score == null ? 'Not scored' : `Scores ${Math.round(c.score)}`}${
              c.key_moment.what === 'start'
                ? ''
                : `, ${c.key_moment.what} at ${formatTimecode(c.key_moment.t)}`
            }`,
            src: c.play_url,
            media: c.media,
            start: 0,
            duration: c.duration_s ?? 0,
            anchor: anchor(c),
          }))}
        />
      </section>
      {curves.length > 1 && (
        <section className="mt-10">
          <h2 className="font-display text-xl font-semibold text-ink">Engagement</h2>
          <OverlayChart
            title="Engagement of the takes"
            x={secs.map((_, i) => i / (secs.length - 1))}
            series={clips.map((c, slot) => ({
              id: c.id,
              slot,
              label: name(c),
              values: secs.map((s) => c.curve[Math.round(s + anchor(c))] ?? null),
            }))}
            domain={[0, 100]}
            format={(v) => String(Math.round(v))}
            labels={secs.map((s) => `${s < 0 ? '−' : ''}${formatTimecode(Math.abs(s))}`)}
            labelName="Time"
          />
        </section>
      )}
      {groups.map((g) => (
        <section key={g} aria-label={GROUP_LABEL[g]} className="mt-10">
          <h2 className="font-display text-xl font-semibold text-ink">{GROUP_LABEL[g]}</h2>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[40rem] text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs text-ink-subtle">
                  <th scope="col" className="py-2 pr-4 font-medium">
                    What counts
                  </th>
                  {clips.map((c) => (
                    <th key={c.id} scope="col" className="py-2 pr-4 font-medium">
                      {name(c)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.criteria
                  .filter((r) => r.group === g)
                  .map((r) => (
                    <tr key={`${r.part ?? ''}${r.id}`} className="border-b border-border align-top">
                      <th scope="row" className="py-2.5 pr-4 text-left font-medium text-ink">
                        {r.label}
                      </th>
                      {clips.map((c) => {
                        const v = r.values[c.id];
                        const best = r.best === c.id && (r.spread ?? 0) >= 5;
                        return (
                          <td key={c.id} className="py-2.5 pr-4">
                            <span className="flex items-center gap-2">
                              <span
                                className={cn(
                                  'tabular font-mono',
                                  best ? 'font-semibold text-ink' : 'text-ink-muted',
                                )}
                              >
                                {v?.score == null ? '–' : Math.round(v.score)}
                              </span>
                              {best && (
                                <Badge size="sm" tone="ok">
                                  Best
                                </Badge>
                              )}
                            </span>
                            <span className="block text-xs text-ink-subtle">{v?.detail}</span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}
      <section className="mt-10">
        <h2 className="font-display text-xl font-semibold text-ink">Notes on each take</h2>
        <ul className="mt-3 grid gap-4 md:grid-cols-2">
          {clips.map((c) => (
            <li key={c.id}>
              <Card>
                <CardBody>
                  <Link
                    to="/studio/clips/$clipId"
                    params={{ clipId: String(c.id) }}
                    className="font-medium text-accent-fg underline-offset-4 hover:underline"
                  >
                    {name(c)}
                  </Link>
                  <p className="mb-4 mt-1 text-sm text-ink">{c.feedback.summary}</p>
                  <Feedback items={c.feedback.items.slice(0, 4)} source={c.feedback.source} />
                </CardBody>
              </Card>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}

function Reasons({ title, rows, up }: { title: string; rows: CompareReason[]; up?: boolean }) {
  if (!rows.length) return null;
  return (
    <div>
      <h3 className="text-sm font-semibold text-ink">{title}</h3>
      <ul className="mt-2 space-y-2 text-sm text-ink-muted">
        {rows.map((r) => (
          <li key={r.id} className="flex gap-2">
            {up ? (
              <ArrowUp className="mt-0.5 size-4 shrink-0 text-ok" aria-hidden />
            ) : (
              <ArrowDown className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden />
            )}
            <span>
              <span className="font-medium text-ink">{r.label}</span> {Math.round(Math.abs(r.gap))}{' '}
              points {up ? 'better' : 'worse'}: {r.detail}, against {r.other}.
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
