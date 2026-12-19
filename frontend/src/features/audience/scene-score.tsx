import { ChevronDown, Pencil, ThumbsUp, Undo2 } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';

import { Badge, Button, Input, Meter, ScoreRing, scoreTone, toast } from '@/components/ui';
import {
  type AudienceBrief,
  type EngagementBrief,
  useSceneScores,
  useScoreFeedback,
  type RubricScore,
  type SceneScores,
  type SceneScoresBrief,
  type ScoreFeedback,
  type ScoreItem,
} from '@/lib/api';
import { cn } from '@/lib/cn';

/* Scene scores on the Current Scene card (P14). The ring shows the headline emotion score
 * (it sweeps from the last scene's value when the scene changes, or jumps under reduced
 * motion); a row of small stats follows; "Why this score" opens the full breakdown: each
 * score with its rationale and inputs, the rubric's criteria against their targets, and a
 * 👍 (confirm) / ✏️ (correct) control per score that is stored as an annotation. */

const CRAFT_LABEL: Record<string, string> = {
  pacing: 'Pacing',
  cinematography: 'Cinematography',
  bgm_fit: 'BGM fit',
  sound: 'Sound',
  performance: 'Performance',
  dialogue: 'Dialogue',
};

const fmt = (v: number | null | undefined) => (v == null ? '—' : String(Math.round(v)));

/** The headline + quick stats, from the scene segment (no extra request). */
export function SceneScoreSummary({
  movieId,
  sceneIdx,
  brief,
  engagement,
  audience,
}: {
  movieId: number;
  sceneIdx: number;
  brief: SceneScoresBrief | null | undefined;
  engagement?: EngagementBrief | null | undefined;
  audience?: AudienceBrief | null | undefined;
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  if (!brief) return null;
  const eng = engagement
    ? `Engagement ${Math.round(engagement.mean)} avg, ${Math.round(engagement.min)}–${Math.round(engagement.max)}`
    : null;
  return (
    <section aria-label="Scene scores" className="space-y-2 rounded-lg bg-surface-2 p-2">
      <div className="flex items-center gap-3">
        <ScoreRing value={brief.emotion} size={64} label="Emotion score" showLabel />
        <dl className="grid flex-1 grid-cols-2 gap-x-3 gap-y-0.5 text-2xs">
          {brief.rubric && (
            <Stat label={brief.rubric.label} value={fmt(brief.rubric.value)} title="Rubric score for this scene type" />
          )}
          <Stat label="Craft" value={fmt(brief.craft)} />
          <Stat label="Memorable" value={fmt(brief.memorability)} />
          <Stat label="Novelty" value={fmt(brief.novelty)} />
          <Stat label="Skippable" value={brief.skippable == null ? '—' : `${Math.round(brief.skippable)}%`} />
        </dl>
      </div>
      {(eng || audience) && (
        <p className="text-2xs text-ink-muted">
          {eng}
          {eng && audience && ' · '}
          {audience && (
            <span title={audience.rationale}>
              audience feels <span className="text-ink">{audience.family}</span>
              {audience.nuance && ` (${audience.nuance.replace(/_/g, ' ')})`}
            </span>
          )}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-1">
        {brief.drag && (
          <Badge tone="warn" size="sm" title="Long for its type, sagging engagement or a falling curve">
            Drag
          </Badge>
        )}
        <Button
          size="sm"
          variant="ghost"
          className="ml-auto h-7 px-2 text-xs"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((o) => !o)}
        >
          Why this score
          <ChevronDown aria-hidden className={cn('transition-transform duration-fast', open && 'rotate-180')} />
        </Button>
      </div>
      {open && (
        <div id={panelId}>
          <ScoreBreakdown movieId={movieId} sceneIdx={sceneIdx} />
        </div>
      )}
    </section>
  ); // prettier-ignore
}

function Stat({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-2" title={title}>
      <dt className="truncate text-ink-subtle">{label}</dt>
      <dd className="tabular font-mono text-ink">{value}</dd>
    </div>
  );
}

// ------------------------------------------------------------------ breakdown
export function ScoreBreakdown({ movieId, sceneIdx }: { movieId: number; sceneIdx: number }) {
  const q = useSceneScores(movieId, sceneIdx);
  if (q.isLoading) return <p className="text-xs text-ink-subtle">Loading the breakdown…</p>;
  if (q.isError || !q.data)
    return <p className="text-xs text-bad">Could not load the breakdown.</p>;
  if (!q.data.available)
    return <p className="text-xs text-ink-subtle">Not scored yet: run scene_scores (P14).</p>;
  const s = q.data.scores as SceneScores;
  const fb = q.data.feedback;
  const rows: { key: string; label: string; item: ScoreItem; unit?: string | undefined }[] = [
    { key: 'emotion', label: 'Emotion', item: s.emotion },
    { key: 'memorability', label: 'Memorability', item: s.memorability },
    { key: 'novelty', label: 'Novelty', item: s.novelty },
    { key: 'skippable', label: 'Skippable', item: s.skippable, unit: '%' },
    { key: 'drag', label: 'Drag', item: s.drag },
    { key: 'craft_overall', label: 'Craft (overall)', item: s.craft_overall },
    ...Object.entries(s.craft).map(([k, item]) => ({
      key: `craft.${k}`,
      label: `Craft · ${CRAFT_LABEL[k] ?? k}`,
      item,
    })),
  ];
  return (
    <div className="space-y-2">
      {s.rubrics.map((r) => (
        <RubricCard key={r.id} rubric={r} movieId={movieId} sceneIdx={sceneIdx} feedback={fb} />
      ))}
      <ul aria-label="Score breakdown" className="space-y-1.5">
        {rows.map((r) => (
          <li key={r.key}>
            <ScoreRow
              label={r.label}
              scoreKey={r.key}
              item={r.item}
              unit={r.unit}
              movieId={movieId}
              sceneIdx={sceneIdx}
              feedback={fb}
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

function ScoreRow({
  label,
  scoreKey,
  item,
  unit,
  movieId,
  sceneIdx,
  feedback,
}: {
  label: string;
  scoreKey: string;
  item: ScoreItem;
  unit?: string | undefined;
  movieId: number;
  sceneIdx: number;
  feedback: ScoreFeedback[];
}) {
  const v = item.value;
  const flag = scoreKey === 'drag' ? (item.flag ? 'flagged' : 'not flagged') : null;
  return (
    <div className="rounded-md border border-border/60 p-1.5">
      <div className="flex items-center gap-2">
        <span className="flex-1 truncate text-xs font-medium text-ink">{label}</span>
        {flag && <Badge tone={item.flag ? 'warn' : 'neutral'} size="sm">{flag}</Badge>}
        <span className="tabular font-mono text-xs" style={{ color: v == null ? undefined : scoreTone(v).color }}>
          {v == null ? '—' : `${Math.round(v)}${unit ?? ''}`}
        </span>
      </div>
      {v != null && <Meter value={v} label={label} size="sm" className="mt-1" />}
      <p className="mt-1 text-2xs text-ink-muted">{item.rationale}</p>
      <Inputs inputs={item.inputs} />
      <FeedbackControls movieId={movieId} sceneIdx={sceneIdx} scoreKey={scoreKey} label={label} value={v} feedback={feedback} />
    </div>
  ); // prettier-ignore
}

function Inputs({ inputs }: { inputs: Record<string, unknown> }) {
  const entries = Object.entries(inputs ?? {});
  if (!entries.length) return null;
  return (
    <details className="mt-1 text-2xs">
      <summary className="cursor-pointer text-ink-subtle hover:text-ink">Inputs</summary>
      <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5">
        {entries.map(([k, val]) => (
          <Pair key={k} k={k} v={val} />
        ))}
      </dl>
    </details>
  );
}

function Pair({ k, v }: { k: string; v: unknown }): ReactNode {
  const text =
    v == null
      ? '—'
      : typeof v === 'number'
        ? String(Math.round(v * 1000) / 1000)
        : typeof v === 'string' || typeof v === 'boolean'
          ? String(v)
          : JSON.stringify(v);
  return (
    <>
      <dt className="text-ink-subtle">{k.replace(/_/g, ' ')}</dt>
      <dd className="break-all font-mono text-ink-muted">{text}</dd>
    </>
  );
}

function RubricCard({
  rubric,
  movieId,
  sceneIdx,
  feedback,
}: {
  rubric: RubricScore;
  movieId: number;
  sceneIdx: number;
  feedback: ScoreFeedback[];
}) {
  const key = `rubric:${rubric.id}`;
  return (
    <div className="rounded-md border border-border/60 p-1.5">
      <div className="flex items-center gap-2">
        <span className="flex-1 truncate text-xs font-medium text-ink">
          Rubric · {rubric.label}
        </span>
        <span className="text-2xs text-ink-subtle">
          {Math.round(rubric.coverage * 100)}% measured
        </span>
        <span className="tabular font-mono text-xs">{fmt(rubric.value)}</span>
      </div>
      <p className="mt-1 text-2xs text-ink-muted">
        {rubric.rationale}
        {rubric.benchmark.source === 'heuristic' && ' · targets are heuristic until benchmarks are learned'}
      </p>
      <table className="mt-1 w-full text-2xs">
        <caption className="sr-only">{rubric.label} criteria</caption>
        <thead className="text-left text-ink-subtle">
          <tr>
            <th scope="col" className="font-normal">Criterion</th>
            <th scope="col" className="font-normal">Value</th>
            <th scope="col" className="font-normal">Target</th>
            <th scope="col" className="text-right font-normal">Score</th>
          </tr>
        </thead>
        <tbody>
          {rubric.criteria.map((c) => (
            <tr key={c.id} title={`${c.why}${c.detail ? `\n${c.detail}` : ''}`} className="border-t border-border/40">
              <th scope="row" className="py-0.5 pr-1 font-normal text-ink">{c.label}</th>
              <td className="font-mono text-ink-muted">{c.value == null ? 'n/a' : Math.round(c.value * 100) / 100}</td>
              <td className="font-mono text-ink-muted">
                {c.mode === 'up' ? '≥' : c.mode === 'down' ? '≤' : ''}
                {c.mode === 'up' ? c.target[0] : c.mode === 'down' ? c.target[1] : c.target.join('–')}
              </td>
              <td className="text-right font-mono">{fmt(c.score)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <FeedbackControls movieId={movieId} sceneIdx={sceneIdx} scoreKey={key} label={`${rubric.label} rubric`} value={rubric.value} feedback={feedback} />
    </div>
  ); // prettier-ignore
}

// ------------------------------------------------------------------ 👍 / ✏️ feedback
function FeedbackControls({
  movieId,
  sceneIdx,
  scoreKey,
  label,
  value,
  feedback,
}: {
  movieId: number;
  sceneIdx: number;
  scoreKey: string;
  label: string;
  value: number | null;
  feedback: ScoreFeedback[];
}) {
  const { add, remove } = useScoreFeedback(movieId, sceneIdx);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [note, setNote] = useState('');
  const mine = feedback.filter((f) => f.score === scoreKey);
  const last = mine[mine.length - 1];
  const inputId = useId();
  const fail = (e: unknown) => toast.error(`Feedback not saved: ${(e as Error).message}`);
  const submit = () => {
    const n = Number(draft);
    if (draft.trim() === '' || !Number.isFinite(n) || n < 0 || n > 100) return;
    add.mutate(
      { score: scoreKey, verdict: 'correct', value: n, ...(note.trim() ? { note: note.trim() } : {}) },
      { onSuccess: () => setEditing(false), onError: fail },
    );
  }; // prettier-ignore
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1 text-2xs">
      {last ? (
        <>
          <span className="text-ink-muted">
            {last.verdict === 'confirm' ? '👍 Confirmed' : `✏️ Corrected to ${fmt(last.value)}`}
          </span>
          <Button
            size="sm"
            variant="ghost"
            className="h-6 px-1.5 text-2xs"
            aria-label={`Undo feedback on ${label}`}
            onClick={() => remove.mutate(last.id, { onError: fail })}
          >
            <Undo2 aria-hidden /> Undo
          </Button>
        </>
      ) : editing ? (
        <form
          className="flex w-full flex-wrap items-center gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
          onKeyDown={(e) => e.key === 'Escape' && setEditing(false)}
        >
          <label htmlFor={inputId} className="sr-only">
            Your value for {label} (0 to 100)
          </label>
          <Input id={inputId} type="number" min={0} max={100} step={1} autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} className="h-7 w-16 px-2 text-xs" />
          <Input aria-label={`Note on ${label} (optional)`} placeholder="Why? (optional)" value={note} onChange={(e) => setNote(e.target.value)} className="h-7 min-w-0 flex-1 px-2 text-xs" />
          <Button type="submit" size="sm" variant="primary" className="h-7 px-2 text-xs" loading={add.isPending}>Save</Button>
          <Button type="button" size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => setEditing(false)}>Cancel</Button>
        </form>
      ) : (
        <>
          <Button
            size="sm"
            variant="ghost"
            className="h-6 px-1.5 text-2xs"
            aria-label={`Confirm ${label}`}
            disabled={value == null}
            onClick={() => add.mutate({ score: scoreKey, verdict: 'confirm' }, { onError: fail })}
          >
            <ThumbsUp aria-hidden /> Agree
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-6 px-1.5 text-2xs"
            aria-label={`Correct ${label}`}
            onClick={() => {
              setDraft(value == null ? '' : String(Math.round(value)));
              setEditing(true);
            }}
          >
            <Pencil aria-hidden /> Correct
          </Button>
        </>
      )}
    </div>
  ); // prettier-ignore
}
