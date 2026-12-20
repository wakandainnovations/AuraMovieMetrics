import { Check, Download, ListChecks, MessageSquarePlus, Trash2, X } from 'lucide-react';
import { useMemo, useState } from 'react';

import { Badge, Button, Sheet, SheetContent, Skeleton, toast } from '@/components/ui';
import { EmotionIcon } from '@/components/ui/emotion-icon';
import { EMOTION_BY_ID, EMOTION_FAMILIES, emotionColor, type EmotionFamilyId } from '@/design/emotions'; // prettier-ignore
import { usePlaybackDerived, usePlayer } from '@/features/player/context';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import {
  annotationsExportUrl,
  useAnnotations,
  useRatingActions,
  useRatings,
  useSegments,
  type AnnotationRow,
  type Rating,
  type RatingsResponse,
  type Segment,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { useScreening } from './context';
import { useScreeningPrefs } from './prefs';

/* Feedback mode (P16, R): rate the scene on screen yourself, a 1–5 intensity and the emotion you
 * felt (optionally its nuance), to build ground truth. After saving, the card shows the model's
 * reading next to yours. The annotations sheet lists every human annotation on the film (ratings,
 * score 👍/✏️, scene, speaker and face edits) with jump-to and CSV / JSON export. */

const DEFAULT_LABELS = ['Flat', 'Mild', 'Moderate', 'Strong', 'Overwhelming'];
const pretty = (s: string) => s.replace(/_/g, ' ');

function useCurrentScene(movieId: number): Segment | null {
  const scenes = useSegments(movieId, 'scene').data?.items;
  const index = useMemo(() => buildIntervalIndex(scenes ?? []), [scenes]);
  const i = usePlaybackDerived((t) => itemAt(index, t), 4, [index]);
  return scenes?.[i] ?? null;
}

export function FeedbackCard() {
  const { movieId } = useScreening();
  const scene = useCurrentScene(movieId);
  const ratings = useRatings(movieId);
  const [sheet, setSheet] = useState(false);
  const close = () => useScreeningPrefs.getState().set({ feedback: false });
  const idx = typeof scene?.data.idx === 'number' ? scene.data.idx : null;
  const mine = ratings.data?.items.find((r) => r.scene_idx === idx) ?? null;

  return (
    <section
      aria-labelledby="feedback-title"
      data-testid="feedback-card"
      className="animate-pop-in rounded-xl bg-surface-1 p-3 ring-1 ring-accent/50"
    >
      <header className="mb-2 flex items-center gap-2">
        <MessageSquarePlus aria-hidden className="size-4 text-accent-fg" />
        <h2 id="feedback-title" className="flex-1 text-xs font-semibold text-ink">
          Rate this scene
        </h2>
        <button
          type="button"
          onClick={() => setSheet(true)}
          className="flex h-6 items-center gap-1 rounded-md px-1.5 text-2xs text-ink-muted transition-colors duration-fast hover:bg-surface-2 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
        >
          <ListChecks aria-hidden className="size-3.5" /> Annotations
        </button>
        <button
          type="button"
          onClick={close}
          aria-label="Leave feedback mode (R)"
          className="grid size-6 place-items-center rounded-md text-ink-subtle hover:bg-surface-2 hover:text-ink"
        >
          <X aria-hidden className="size-3.5" />
        </button>
      </header>
      {ratings.isLoading ? (
        <Skeleton className="h-40" />
      ) : !scene || idx == null ? (
        <p className="text-xs text-ink-subtle">
          Play or seek into a scene to rate it. Scenes come from P05.
        </p>
      ) : (
        <RatingForm
          key={`${idx}:${mine?.id ?? 'new'}`}
          movieId={movieId}
          scene={scene}
          sceneIdx={idx}
          mine={mine}
          labels={ratings.data?.labels ?? DEFAULT_LABELS}
        />
      )}
      {ratings.data && ratings.data.summary.n > 0 && <Agreement data={ratings.data} />}
      <AnnotationsSheet open={sheet} onOpenChange={setSheet} />
    </section>
  );
}

function RatingForm({
  movieId,
  scene,
  sceneIdx,
  mine,
  labels,
}: {
  movieId: number;
  scene: Segment;
  sceneIdx: number;
  mine: Rating | null;
  labels: string[];
}) {
  const theme = useTheme();
  const { rate, remove } = useRatingActions(movieId);
  const [intensity, setIntensity] = useState<number | null>(mine?.intensity ?? null);
  const [family, setFamily] = useState<EmotionFamilyId | null>(mine?.family ?? null);
  const [nuance, setNuance] = useState<string | null>(mine?.nuance ?? null);
  const [note, setNote] = useState(mine?.note ?? '');
  const [editing, setEditing] = useState(!mine);

  const save = () => {
    if (intensity == null || !family) return;
    rate.mutate(
      { scene_idx: sceneIdx, intensity, family, nuance, note: note.trim() || null },
      {
        onSuccess: () => {
          setEditing(false);
          toast.success(`Scene ${sceneIdx + 1} rated`);
        },
        onError: (e) => toast.error(`Could not save the rating: ${e.message}`),
      },
    );
  };
  const name = `rating-${sceneIdx}`;
  const label = scene.label ?? `Scene ${sceneIdx + 1}`;

  if (!editing && mine)
    return (
      <div className="space-y-2">
        <SceneLine idx={sceneIdx} label={label} scene={scene} />
        <ModelVsYou r={mine} labels={labels} />
        <div className="flex gap-1">
          <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
            Change
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={remove.isPending}
            onClick={() => remove.mutate(mine.id)}
            aria-label={`Delete your rating of scene ${sceneIdx + 1}`}
          >
            <Trash2 aria-hidden /> Delete
          </Button>
        </div>
      </div>
    );

  return (
    <form
      className="space-y-2.5"
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      <SceneLine idx={sceneIdx} label={label} scene={scene} />
      <fieldset>
        <legend className="mb-1 text-2xs uppercase tracking-wider text-ink-subtle">
          How strong is the emotion?
        </legend>
        <div className="grid grid-cols-5 gap-1">
          {[1, 2, 3, 4, 5].map((v) => (
            <label
              key={v}
              title={labels[v - 1]}
              className={cn(
                'flex cursor-pointer flex-col items-center rounded-lg py-1 text-xs ring-1 transition-colors duration-fast has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent-fg',
                intensity === v
                  ? 'bg-accent/15 text-ink ring-accent'
                  : 'text-ink-muted ring-border hover:bg-surface-2',
              )}
            >
              <input
                type="radio"
                name={`${name}-intensity`}
                value={v}
                checked={intensity === v}
                onChange={() => setIntensity(v)}
                className="sr-only"
              />
              <span className="tabular font-mono text-sm font-semibold">{v}</span>
              <span className="text-[10px] leading-tight">{labels[v - 1]}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend className="mb-1 text-2xs uppercase tracking-wider text-ink-subtle">
          What did you feel?
        </legend>
        <div className="grid grid-cols-3 gap-1">
          {EMOTION_FAMILIES.map((f) => (
            <label
              key={f.id}
              className={cn(
                'flex cursor-pointer items-center gap-1 rounded-lg px-1.5 py-1 text-2xs ring-1 transition-colors duration-fast has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent-fg',
                family === f.id
                  ? 'bg-surface-3 text-ink ring-border-strong'
                  : 'text-ink-muted ring-border hover:bg-surface-2',
              )}
            >
              <input
                type="radio"
                name={`${name}-family`}
                value={f.id}
                checked={family === f.id}
                onChange={() => {
                  setFamily(f.id);
                  setNuance((n) => (n && f.nuances.includes(n) ? n : null));
                }}
                className="sr-only"
              />
              <EmotionIcon
                family={f.id}
                aria-hidden
                className="size-3.5 shrink-0"
                style={{ color: emotionColor(f.id, theme) }}
              />
              <span className="truncate" title={f.label}>
                {f.label.split(' / ')[0]}
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      {family && (
        <label className="flex items-center gap-2 text-2xs text-ink-subtle">
          Nuance
          <select
            value={nuance ?? ''}
            onChange={(e) => setNuance(e.target.value || null)}
            className="h-7 flex-1 rounded-lg border border-border bg-surface-2 px-2 text-xs capitalize text-ink"
          >
            <option value="">Any {EMOTION_BY_ID[family].label.toLowerCase()}</option>
            {EMOTION_BY_ID[family].nuances.map((n) => (
              <option key={n} value={n}>
                {pretty(n)}
              </option>
            ))}
          </select>
        </label>
      )}
      <input
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder="Note (optional)"
        aria-label="Note"
        maxLength={1000}
        className="h-8 w-full rounded-lg border border-border bg-surface-2 px-2 text-xs text-ink placeholder:text-ink-subtle"
      />
      <div className="flex items-center gap-1">
        <Button type="submit" size="sm" disabled={intensity == null || !family || rate.isPending}>
          <Check aria-hidden /> {mine ? 'Update rating' : 'Save rating'}
        </Button>
        {mine && (
          <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(false)}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

function SceneLine({ idx, label, scene }: { idx: number; label: string; scene: Segment }) {
  return (
    <p className="flex items-baseline gap-1.5 text-xs">
      <span className="font-semibold text-ink">Scene {idx + 1}</span>
      <span className="truncate capitalize text-ink-muted">{label}</span>
      <span className="tabular ml-auto shrink-0 font-mono text-2xs text-ink-subtle">
        {formatTimecode(scene.start_s)}–{formatTimecode(scene.end_s)}
      </span>
    </p>
  );
}

/** Model vs your rating, side by side. */
export function ModelVsYou({ r, labels }: { r: Rating; labels: string[] }) {
  const theme = useTheme();
  const modelFam = (r.model.audience.family ?? r.model.expressed.family) as EmotionFamilyId | null;
  const fam = (f: EmotionFamilyId | null) =>
    f && EMOTION_BY_ID[f] ? (
      <span className="inline-flex items-center gap-1">
        <EmotionIcon family={f} aria-hidden className="size-3" style={{ color: emotionColor(f, theme) }} />
        {EMOTION_BY_ID[f].label}
      </span>
    ) : (
      <span className="text-ink-subtle">—</span>
    ); // prettier-ignore
  const mark = (ok: boolean | null) =>
    ok == null ? null : ok ? (
      <Badge tone="ok" size="sm">agrees</Badge>
    ) : (
      <Badge tone="warn" size="sm">differs</Badge>
    ); // prettier-ignore
  return (
    <table className="w-full text-2xs" data-testid="model-vs-you">
      <caption className="sr-only">The model's reading of the scene next to yours</caption>
      <thead>
        <tr className="text-left text-ink-subtle">
          <th scope="col" className="font-normal" />
          <th scope="col" className="font-normal">Model</th>
          <th scope="col" className="font-normal">You</th>
          <th scope="col" className="font-normal"><span className="sr-only">Agreement</span></th>
        </tr>
      </thead>
      <tbody className="text-ink">
        <tr>
          <th scope="row" className="py-0.5 text-left font-normal text-ink-subtle">Intensity</th>
          <td>
            {r.model.band != null ? (
              <>
                <span className="tabular font-mono">{r.model.band}</span> {labels[r.model.band - 1]}
                <span className="text-ink-subtle"> ({Math.round(r.model.score ?? 0)})</span>
              </>
            ) : (
              <span className="text-ink-subtle">not scored</span>
            )}
          </td>
          <td><span className="tabular font-mono">{r.intensity}</span> {labels[r.intensity - 1]}</td>
          <td className="text-right">{mark(r.agree.intensity)}</td>
        </tr>
        <tr>
          <th scope="row" className="py-0.5 text-left font-normal text-ink-subtle">Emotion</th>
          <td>{fam(modelFam)}</td>
          <td>
            {fam(r.family)}
            {r.nuance && <span className="capitalize text-ink-muted"> · {pretty(r.nuance)}</span>}
          </td>
          <td className="text-right">{mark(r.agree.family)}</td>
        </tr>
      </tbody>
    </table>
  ); // prettier-ignore
}

function Agreement({ data }: { data: RatingsResponse }) {
  const s = data.summary;
  const pct = (v: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`);
  return (
    <p className="mt-2 border-t border-border pt-2 text-2xs text-ink-muted" role="status">
      {s.n} scene{s.n === 1 ? '' : 's'} rated · intensity agrees {pct(s.intensity_agreement)}
      {s.intensity_mae != null && ` (±${s.intensity_mae})`} · emotion agrees{' '}
      {pct(s.family_agreement)}
    </p>
  );
}

// ---------------------------------------------------------------- annotations sheet
const TYPE_LABEL: Record<string, string> = {
  scene_emotion: 'Your rating',
  scene_score: 'Score feedback',
  scene: 'Scene edit',
  speaker: 'Speaker',
  face_cluster: 'Face identity',
  credit: 'Credit',
};

function describe(a: AnnotationRow): string {
  const nv = a.new_value ?? {};
  if (a.target_type === 'scene_emotion') {
    const f = nv.family as EmotionFamilyId | undefined;
    return `${nv.intensity ?? '?'} / 5 · ${f && EMOTION_BY_ID[f] ? EMOTION_BY_ID[f].label : f ?? ''}${nv.nuance ? ` (${pretty(String(nv.nuance))})` : ''}`; // prettier-ignore
  }
  if (a.target_type === 'scene_score')
    return `${pretty(a.field)}: ${a.verdict === 'confirm' ? '👍 looks right' : `✏️ ${nv.value ?? ''}`}`;
  return `${pretty(a.field)} · ${a.verdict}`;
}

export function AnnotationsSheet({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const { movieId } = useScreening();
  const player = usePlayer();
  const q = useAnnotations(movieId, open);
  const { remove } = useRatingActions(movieId);
  const [type, setType] = useState<string>('');
  const items = (q.data?.items ?? []).filter((a) => !type || a.target_type === type);
  const counts = q.data?.counts ?? {};
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        title="Annotations"
        description="Your ratings and corrections on this film: ground truth for calibration."
      >
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <select
            value={type}
            onChange={(e) => setType(e.target.value)}
            aria-label="Filter by type"
            className="h-8 rounded-lg border border-border bg-surface-2 px-2 text-xs text-ink"
          >
            <option value="">All ({q.data?.items.length ?? 0})</option>
            {Object.entries(counts).map(([k, n]) => (
              <option key={k} value={k}>
                {TYPE_LABEL[k] ?? pretty(k)} ({n})
              </option>
            ))}
          </select>
          <span className="flex-1" />
          <Button asChild size="sm" variant="outline">
            <a href={annotationsExportUrl(movieId, 'csv')} download>
              <Download aria-hidden /> CSV
            </a>
          </Button>
          <Button asChild size="sm" variant="ghost">
            <a href={annotationsExportUrl(movieId, 'json')} download>
              <Download aria-hidden /> JSON
            </a>
          </Button>
        </div>
        {q.isLoading ? (
          <Skeleton className="h-40" />
        ) : q.isError ? (
          <p className="text-sm text-bad">Could not load the annotations.</p>
        ) : !items.length ? (
          <p className="text-sm text-ink-muted">
            Nothing yet. Press <kbd className="font-mono">R</kbd> in the Screening Room to rate
            scenes, or use 👍 / ✏️ on any score.
          </p>
        ) : (
          <ul className="divide-y divide-border" aria-label="Annotations">
            {items.map((a) => (
              <li key={`${a.target_type}:${a.id}`} className="flex items-center gap-3 py-2 text-sm">
                <div className="min-w-0 flex-1">
                  <p className="text-2xs uppercase tracking-wider text-ink-subtle">
                    {TYPE_LABEL[a.target_type] ?? pretty(a.target_type)}
                    {a.scene_idx != null && ` · scene ${a.scene_idx + 1}`}
                  </p>
                  <p className="truncate text-ink">{describe(a)}</p>
                  {a.note && <p className="truncate text-xs text-ink-muted">{a.note}</p>}
                </div>
                {a.at_s != null && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="tabular font-mono"
                    onClick={() => {
                      if (a.at_s != null) player.seek(a.at_s);
                      onOpenChange(false);
                    }}
                    aria-label={`Jump to ${formatTimecode(a.at_s)}`}
                  >
                    {formatTimecode(a.at_s)}
                  </Button>
                )}
                {a.target_type === 'scene_emotion' && (
                  <button
                    type="button"
                    disabled={remove.isPending}
                    onClick={() => remove.mutate(a.id)}
                    aria-label="Delete this rating"
                    className="grid size-7 place-items-center rounded-md text-ink-subtle hover:bg-surface-2 hover:text-bad"
                  >
                    <Trash2 aria-hidden className="size-3.5" />
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </SheetContent>
    </Sheet>
  );
}
