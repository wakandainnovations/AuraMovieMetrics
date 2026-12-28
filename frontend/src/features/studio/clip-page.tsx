import { Link, getRouteApi, useNavigate } from '@tanstack/react-router';
import {
  CircleCheck,
  Columns2,
  Info,
  RefreshCw,
  SlidersHorizontal,
  Trash2,
  TriangleAlert,
  Wrench,
} from 'lucide-react';
import { useMemo, useRef, useState } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Badge,
  Button,
  Card,
  CardBody,
  Dialog,
  DialogContent,
  EmotionChip,
  EmptyState,
  Meter,
  ScoreRing,
  Skeleton,
  Timecode,
  toast,
} from '@/components/ui';
import type { EmotionFamilyId } from '@/design/emotions';
import { EMOTION_BY_ID } from '@/design/emotions';
import { OverlayChart } from '@/features/compare/overlay-chart';
import {
  isBusy,
  studioError,
  useClip,
  useStudioActions,
  useStudioMeta,
  type ClipDetail,
  type ClipReview,
  type ClosestRef,
  type FeedbackItem,
  type ReviewGroup,
} from '@/lib/api';
import { formatSpan, formatTimecode } from '@/lib/format';

import { ClipFaces } from './clip-faces';
import { DeclareForm } from './declare-form';
import { CONTENT_LABEL, GROUP_LABEL, ordinal } from './labels';
import { SyncedPlayers } from './players';

/* /studio/clips/:id (P27): one take's review. The clip plays on the left and every note seeks it. */

const route = getRouteApi('/studio/clips/$clipId');

export function ClipPage() {
  const { clipId } = route.useParams();
  const q = useClip(Number(clipId));
  if (q.isError)
    return (
      <Page>
        <EmptyState title="Could not open this clip" description={q.error.message} />
      </Page>
    );
  if (!q.data)
    return (
      <Page wide>
        <Skeleton className="h-96" />
      </Page>
    );
  return <Clip key={q.data.id} clip={q.data} />;
}

function Clip({ clip }: { clip: ClipDetail }) {
  const navigate = useNavigate();
  const meta = useStudioMeta();
  const { rerunClip, deleteClip } = useStudioActions();
  const player = useRef<HTMLVideoElement & HTMLAudioElement>(null);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const seek = (t: number) => {
    const el = player.current;
    if (!el) return;
    el.currentTime = t;
    el.scrollIntoView({ block: 'nearest' });
    void el.play()?.catch(() => undefined);
  };
  const typeLabel = (id: string) =>
    meta.data?.scene_types.find((t) => t.id === id)?.label ?? id.replace(/_/g, ' ');
  const busy = isBusy(clip);
  const rv = clip.review;
  const fail = (err: unknown) =>
    toast.error('That did not work', { description: studioError(err).message });
  const others = clip.takes.filter((t) => t.id !== clip.id && t.score != null);
  return (
    <Page wide>
      <PageHeader
        eyebrow={
          <Link to="/studio" search={{ project: clip.project.id }} className="hover:underline">
            {clip.project.title}
          </Link>
        }
        title={`${clip.scene_name}, take ${clip.take}`}
        description={
          <>
            {typeLabel(clip.scene_type)}
            {clip.content !== 'scene' &&
              CONTENT_LABEL[clip.content] !== typeLabel(clip.scene_type) &&
              ` · ${CONTENT_LABEL[clip.content]}`}
            {clip.duration_s != null && ` · ${formatSpan(clip.duration_s)}`} · {clip.file_name}
          </>
        }
        actions={
          <>
            {others.length > 0 && rv && (
              <Button asChild size="sm" variant="secondary">
                <Link
                  to="/studio/compare"
                  search={{ clips: [clip.id, ...others.map((t) => t.id)].slice(0, 4).join(',') }}
                >
                  <Columns2 aria-hidden />
                  Compare takes
                </Link>
              </Button>
            )}
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing(true)}>
              <SlidersHorizontal aria-hidden />
              Edit
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() =>
                rerunClip.mutate({ id: clip.id, what: rv ? 'review' : 'all' }, { onError: fail })
              }
            >
              <RefreshCw aria-hidden />
              {rv ? 'Review again' : 'Analyze again'}
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDeleting(true)}>
              <Trash2 aria-hidden />
              Delete
            </Button>
          </>
        }
      />
      {busy && (
        <Card className="mt-6">
          <CardBody>
            <Meter
              label={
                clip.job?.stage
                  ? `Analyzing: ${clip.job.stage.replace(/_/g, ' ')}`
                  : 'Waiting for a worker'
              }
              showLabel
              value={(clip.job?.progress ?? 0) * 100}
            />
            {clip.job?.stage && clip.job.eta_s != null && (
              <p className="mt-2 text-xs text-ink-subtle">
                About {formatSpan(clip.job.eta_s)} left
              </p>
            )}
          </CardBody>
        </Card>
      )}
      {clip.status === 'failed' && (
        <p
          role="alert"
          className="mt-6 flex items-start gap-2 rounded-lg bg-bad/10 px-3 py-2 text-sm text-bad"
        >
          <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
          The analysis failed. {clip.job?.error}
        </p>
      )}
      {clip.cast_stale && !busy && (
        <div className="mt-6 flex flex-wrap items-center gap-3 rounded-lg bg-info/10 px-3 py-2 text-sm text-ink">
          <Info className="size-4 shrink-0 text-info" aria-hidden />
          The project&rsquo;s cast changed after this review.
          <Button
            size="sm"
            variant="link"
            onClick={() => rerunClip.mutate({ id: clip.id, what: 'cast' }, { onError: fail })}
          >
            Update it
          </Button>
        </div>
      )}
      <div className="mt-6 grid gap-8 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-6 xl:sticky xl:top-20 xl:self-start">
          {clip.play_url &&
            (clip.media === 'video' ? (
              <video
                ref={player}
                src={clip.play_url}
                controls
                playsInline
                aria-label={`${clip.scene_name}, take ${clip.take}`}
                className="aspect-video w-full rounded-2xl bg-black object-contain"
              />
            ) : (
              <audio
                ref={player}
                src={clip.play_url}
                controls
                aria-label={`${clip.scene_name}, take ${clip.take}`}
                className="w-full"
              />
            ))}
          {rv && <Moments review={rv} onSeek={seek} />}
          {rv && rv.curve.length > 1 && <Engagement review={rv} />}
        </div>
        <div className="min-w-0 space-y-6">
          {rv ? (
            <>
              <Verdict clip={clip} review={rv} typeLabel={typeLabel} />
              <Feedback items={rv.feedback.items} source={rv.feedback.source} onSeek={seek} />
            </>
          ) : (
            !busy &&
            clip.status !== 'failed' && (
              <EmptyState title="No review yet" description="Analyze the clip to get one." />
            )
          )}
        </div>
      </div>
      {rv?.groups.map((g) => (
        <Group key={g.kind} group={g} clip={clip} />
      ))}
      {clip.media === 'video' && rv && <ClipFaces clip={clip} />}
      <Dialog open={editing} onOpenChange={setEditing}>
        <DialogContent
          title="Edit this clip"
          description="Only what depends on your change is analyzed again."
        >
          {editing && meta.data && (
            <DeclareForm clip={clip} meta={meta.data} onDone={() => setEditing(false)} />
          )}
        </DialogContent>
      </Dialog>
      <Dialog open={deleting} onOpenChange={setDeleting}>
        <DialogContent
          title="Delete this clip?"
          description="Its analysis is removed. A file you added by path stays where it is; a file you dropped here is our copy and is removed."
          size="sm"
          footer={
            <>
              <Button variant="ghost" onClick={() => setDeleting(false)}>
                Keep it
              </Button>
              <Button
                variant="danger"
                loading={deleteClip.isPending}
                onClick={() =>
                  deleteClip.mutate(clip.id, {
                    onSuccess: () =>
                      void navigate({ to: '/studio', search: { project: clip.project.id } }),
                    onError: fail,
                  })
                }
              >
                Delete clip
              </Button>
            </>
          }
        />
      </Dialog>
    </Page>
  );
}

function Moments({ review, onSeek }: { review: ClipReview; onSeek: (t: number) => void }) {
  const marks = [
    ...(review.key_moment.what === 'start' ? [] : [review.key_moment]),
    ...review.drops
      .filter((d) => d.t !== review.key_moment.t)
      .map((d) => ({ t: d.t, what: 'BGM drop' })),
  ].sort((a, b) => a.t - b.t);
  if (!marks.length) return null;
  return (
    <ul aria-label="Key moments" className="flex flex-wrap gap-2">
      {marks.slice(0, 12).map((m, i) => (
        <li key={i}>
          <Button size="sm" variant="outline" onClick={() => onSeek(Math.max(0, m.t - 1))}>
            <span className="tabular font-mono text-xs">{formatTimecode(m.t)}</span>
            <span className="first-letter:uppercase">{m.what}</span>
          </Button>
        </li>
      ))}
    </ul>
  );
}

function Engagement({ review }: { review: ClipReview }) {
  const n = review.curve.length;
  const x = useMemo(() => review.curve.map((_, i) => i / Math.max(1, n - 1)), [review.curve, n]);
  return (
    <section>
      <h2 className="text-sm font-semibold text-ink">Engagement over the clip</h2>
      <OverlayChart
        title="Engagement"
        x={x}
        series={[{ id: 1, slot: 0, label: 'This take', values: review.curve }]}
        domain={[0, 100]}
        format={(v) => String(Math.round(v))}
        labels={review.curve.map((_, i) => formatTimecode(i))}
        labelName="Time"
      />
    </section>
  );
}

function Verdict({
  clip,
  review: rv,
  typeLabel,
}: {
  clip: ClipDetail;
  review: ClipReview;
  typeLabel: (id: string) => string;
}) {
  const family = rv.audience.family as EmotionFamilyId | null;
  const other = rv.reads_as.find((r) => r.type !== rv.scene_type);
  const seen = rv.reads_as.find((r) => r.type === rv.scene_type);
  return (
    <section aria-label="Verdict" className="flex flex-wrap items-start gap-6">
      <ScoreRing value={rv.overall.score} label="Clip score" size={112} showLabel />
      <div className="min-w-60 flex-1 space-y-3">
        <p className="text-base text-ink">{rv.feedback.summary}</p>
        <p className="text-sm text-ink-muted">
          {rv.overall.percentile != null
            ? `Better than about ${Math.round(rv.overall.percentile)}% of the references. `
            : ''}
          {rv.groups.map(refsText).join(' ')}
          {rv.groups.some((g) => g.refs.thin) && ' Few references, so read percentiles loosely.'}
        </p>
        <div className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
          {clip.intended_emotion && (
            <>
              Aimed for
              <EmotionChip family={clip.intended_emotion} size="sm" />
            </>
          )}
          {family && EMOTION_BY_ID[family] && (
            <>
              Lands as
              <EmotionChip family={family} size="sm" />
            </>
          )}
        </div>
        {!seen && other && (
          <p className="text-sm text-ink-muted">
            Seen on its own, this reads as {typeLabel(other.type).toLowerCase()}, not{' '}
            {typeLabel(rv.scene_type).toLowerCase()}. {other.why}
          </p>
        )}
        {rv.assumptions.length > 0 && (
          <ul className="space-y-1 text-xs text-ink-subtle">
            {rv.assumptions.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

export function Feedback({
  items,
  source,
  onSeek,
}: {
  items: FeedbackItem[];
  source: 'llm' | 'rules';
  onSeek?: (t: number) => void;
}) {
  const fixes = items.filter((i) => i.kind === 'fix');
  const good = items.filter((i) => i.kind !== 'fix');
  const list = (title: string, rows: FeedbackItem[], icon: JSX.Element) =>
    rows.length > 0 && (
      <section>
        <h2 className="flex items-center gap-2 text-sm font-semibold text-ink">
          {icon}
          {title}
        </h2>
        <ol className="mt-2 divide-y divide-border">
          {rows.map((i) => (
            <li key={i.finding} className="grid grid-cols-[4rem_minmax(0,1fr)] gap-3 py-3">
              <Timecode
                seconds={i.t}
                {...(onSeek ? { onSeek } : {})}
                className="self-start text-xs"
              />
              <div>
                <p className="text-sm font-medium text-ink">{i.title}</p>
                <p className="mt-0.5 text-sm text-ink-muted">{i.text}</p>
                {i.fix && <p className="mt-1 text-sm text-ink">{i.fix}</p>}
              </div>
            </li>
          ))}
        </ol>
      </section>
    );
  return (
    <div className="space-y-6">
      {list('Fix', fixes, <Wrench className="size-4 text-warn" aria-hidden />)}
      {list('Works', good, <CircleCheck className="size-4 text-ok" aria-hidden />)}
      {source === 'rules' && items.length > 0 && (
        <p className="text-xs text-ink-subtle">Written from rules, without a language model.</p>
      )}
    </div>
  );
}

function Group({ group: g, clip }: { group: ReviewGroup; clip: ClipDetail }) {
  const [ref, setRef] = useState<ClosestRef | null>(null);
  return (
    <section aria-label={GROUP_LABEL[g.kind]} className="mt-12">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-display text-xl font-semibold text-ink">
          {GROUP_LABEL[g.kind]}, measured
        </h2>
        <p className="text-sm text-ink-muted">
          {g.score != null && `${Math.round(g.score)} of 100`}
          {g.ref_median != null && `, references sit at ${Math.round(g.ref_median)}`}
        </p>
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[44rem] text-sm">
          <thead>
            <tr className="border-b border-border text-left text-xs text-ink-subtle">
              <th scope="col" className="py-2 pr-4 font-medium">
                What counts
              </th>
              <th scope="col" className="py-2 pr-4 font-medium">
                In this take
              </th>
              <th scope="col" className="py-2 pr-4 text-right font-medium">
                Measured
              </th>
              <th scope="col" className="py-2 pr-4 text-right font-medium">
                References
              </th>
              <th scope="col" className="w-40 py-2 pr-4 font-medium">
                Score
              </th>
              <th scope="col" className="py-2 text-right font-medium">
                Percentile
              </th>
            </tr>
          </thead>
          <tbody>
            {g.criteria.map((c) => (
              <tr key={`${c.part ?? ''}${c.id}`} className="border-b border-border align-top">
                <th scope="row" className="py-2.5 pr-4 text-left font-medium text-ink">
                  {c.label}
                  <span className="block text-xs font-normal text-ink-subtle">{c.why}</span>
                </th>
                <td className="py-2.5 pr-4 text-ink-muted">{c.detail}</td>
                <td className="tabular py-2.5 pr-4 text-right font-mono text-ink">
                  {num(c.value)}
                </td>
                <td className="tabular py-2.5 pr-4 text-right font-mono text-ink-muted">
                  {num(c.ref_median)}
                </td>
                <td className="py-2.5 pr-4">
                  {c.score == null ? (
                    <span className="text-xs text-ink-subtle">Not measurable</span>
                  ) : (
                    <Meter
                      size="sm"
                      label={`${c.label} score`}
                      value={c.score}
                      format={(v) => `${Math.round(v)} of 100`}
                      className="mt-1.5"
                    />
                  )}
                </td>
                <td className="tabular py-2.5 text-right font-mono text-ink">
                  {c.percentile == null ? '–' : ordinal(c.percentile)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {g.closest.length > 0 && (
        <>
          <h3 className="mt-6 text-sm font-semibold text-ink">Closest references</h3>
          <ul className="mt-3 grid gap-4 md:grid-cols-3">
            {g.closest.map((r) => (
              <li key={`${r.movie_id}-${r.idx}`}>
                <Card className="flex h-full flex-col">
                  <CardBody className="flex flex-1 flex-col gap-2">
                    <p className="flex items-center justify-between gap-2 text-sm font-medium text-ink">
                      <span className="truncate">{r.title}</span>
                      {r.label === 'hit' && (
                        <Badge size="sm" tone="ok">
                          Hit
                        </Badge>
                      )}
                    </p>
                    <p className="tabular font-mono text-xs text-ink-subtle">
                      {formatTimecode(r.start_s)} to {formatTimecode(r.end_s)}
                      {r.score != null && ` · scores ${Math.round(r.score)}`}
                    </p>
                    {r.summary && <p className="text-sm text-ink-muted">{r.summary}</p>}
                    {r.alike.length > 0 && (
                      <p className="text-xs text-ink-muted">Alike in: {r.alike.join(', ')}</p>
                    )}
                    {r.differs.length > 0 && (
                      <p className="text-xs text-ink-muted">Differs in: {r.differs.join(', ')}</p>
                    )}
                    <Button
                      size="sm"
                      variant="secondary"
                      className="mt-auto self-start"
                      disabled={!r.play_url}
                      onClick={() => setRef(r)}
                      aria-label={`Play side by side with ${r.title} at ${formatTimecode(r.start_s)}`}
                    >
                      <Columns2 aria-hidden />
                      Play side by side
                    </Button>
                  </CardBody>
                </Card>
              </li>
            ))}
          </ul>
        </>
      )}
      {ref && (
        <Card className="mt-6">
          <CardBody>
            <SyncedPlayers
              label={`This take beside ${ref.title}`}
              items={[
                {
                  id: 'clip',
                  label: `Take ${clip.take}`,
                  src: clip.play_url,
                  media: clip.media,
                  start: 0,
                  duration: clip.duration_s ?? 0,
                  anchor: 0,
                },
                {
                  id: `ref-${ref.movie_id}-${ref.idx}`,
                  label: ref.title,
                  src: ref.play_url,
                  media: 'video',
                  start: ref.start_s,
                  duration: ref.end_s - ref.start_s,
                  anchor: 0,
                },
              ]}
            />
          </CardBody>
        </Card>
      )}
    </section>
  );
}

const REF_NOUN = { scene: 'scenes', song: 'songs', bgm: 'score cues' } as const;
const refsText = ({ kind, refs }: ReviewGroup) =>
  refs.n
    ? `Compared with ${refs.n} ${REF_NOUN[kind]} from ${refs.films} ${refs.label}.`
    : `No reference ${REF_NOUN[kind]} yet.`;

const num = (v: number | null) =>
  v == null ? '–' : Math.abs(v) >= 100 ? v.toFixed(0) : String(Number(v.toPrecision(3)));
