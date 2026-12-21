import { getRouteApi } from '@tanstack/react-router';
import {
  AlertTriangle,
  CheckCircle2,
  CircleSlash,
  Download,
  Info,
  Search,
  Send,
  XCircle,
} from 'lucide-react';
import { useMemo, useState, type FormEvent } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  Field,
  Input,
  Skeleton,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui';
import {
  featuresExportUrl,
  useFeatures,
  usePredict,
  usePredictorInputs,
  usePredictorSchema,
  type FeatureGroupId,
  type FeatureMeta,
  type FeatureValue,
  type Prediction,
  type PredictorInputKey,
  type RevenueBand,
} from '@/lib/api';
import { cn } from '@/lib/cn';

import { formatFeature } from './format';

/* /movies/:id/features (P19, PLAN.md §8): the film's AuraPredictor feature record, versioned by
 * taxonomy/predictor.yaml. The schema check and coverage; downloads (JSON, CSV, parquet; movie,
 * scene and song level; optionally pre-release only); "Send to AuraPredictor", which maps the
 * features onto /v1/predict/upcoming with the release date and budget the user enters and shows
 * the revenue band per assumed rating, our virtual-audience rating picking the band; and every
 * feature with its definition, unit, source stage and pre/post-release availability. */

const route = getRouteApi('/movies/$movieId/features');

const INPUT_LABEL: Record<PredictorInputKey, string> = {
  title: 'Title',
  genre: 'Genre',
  lead_actor: 'Lead actor',
  supporting_actors: 'Supporting actors',
  director: 'Director',
  music_director: 'Music director',
  runtime_min: 'Runtime (min)',
  language: 'Language',
  release_date: 'Release date',
  budget: 'Budget',
};
const EDITABLE: PredictorInputKey[] = [
  'genre',
  'lead_actor',
  'supporting_actors',
  'director',
  'music_director',
  'runtime_min',
  'language',
];

export function FeaturesPage() {
  const { movieId } = route.useParams();
  const id = Number(movieId);
  const features = useFeatures(id);
  const schema = usePredictorSchema();

  if (features.isError)
    return (
      <Page>
        <EmptyState
          icon={<XCircle className="size-6" aria-hidden />}
          title="Features are not available"
          description={features.error.message}
        />
      </Page>
    );
  const d = features.data;
  const v = d?.validation;
  return (
    <Page>
      <PageHeader
        eyebrow="AuraPredictor"
        title="Features"
        description="The film as a versioned feature record for AuraPredictor: content, music, star and crew, craft, the virtual audience, and social reception (post-release only)."
        actions={d ? <ExportMenu movieId={id} /> : null}
      />
      {!d || !schema.data ? (
        <div className="mt-8 space-y-4">
          <Skeleton className="h-16" />
          <Skeleton className="h-64" />
        </div>
      ) : (
        <>
          <section
            aria-label="Schema check"
            className="mt-6 flex flex-wrap items-center gap-3 text-sm"
          >
            <Badge tone="outline">Schema v{d.schema_version}</Badge>
            {v?.valid ? (
              <Badge tone="ok">
                <CheckCircle2 className="mr-1 size-3.5" aria-hidden />
                Valid against the schema
              </Badge>
            ) : (
              <Badge tone="bad">
                <XCircle className="mr-1 size-3.5" aria-hidden />
                {(v?.errors.length ?? 0) +
                  (v?.scene_errors.length ?? 0) +
                  (v?.song_errors.length ?? 0)}{' '}
                schema errors
              </Badge>
            )}
            {v && (
              <span className="text-ink-muted">
                {v.coverage.filled} of {v.coverage.total} movie features measured ·{' '}
                {d.scenes.length} scenes · {d.songs.length} songs
              </span>
            )}
            {!d.stored && (
              <span className="inline-flex items-center gap-1 text-ink-muted">
                <Info className="size-4" aria-hidden />
                Computed on request: the <code className="font-mono text-xs">
                  predictor_export
                </code>{' '}
                stage has not run for this schema version.
              </span>
            )}
          </section>
          {v && !v.valid && (
            <ul aria-label="Schema errors" className="mt-3 space-y-1 text-sm text-bad">
              {[...v.errors, ...v.scene_errors, ...v.song_errors].slice(0, 10).map((e, i) => (
                <li key={i}>
                  <code className="font-mono">{e.key}</code>: {e.error}
                </li>
              ))}
            </ul>
          )}
          <SendToPredictor movieId={id} />
          <FeatureTable
            meta={schema.data.levels.movie}
            groups={schema.data.groups}
            values={d.features}
            provenance={d.provenance}
          />
        </>
      )}
    </Page>
  );
}

function ExportMenu({ movieId }: { movieId: number }) {
  const [pre, setPre] = useState(false);
  const links: {
    label: string;
    fmt: 'json' | 'csv' | 'parquet';
    level: 'movie' | 'scene' | 'song';
  }[] = [
    { label: 'JSON', fmt: 'json', level: 'movie' },
    { label: 'CSV', fmt: 'csv', level: 'movie' },
    { label: 'Parquet', fmt: 'parquet', level: 'movie' },
    { label: 'Scenes CSV', fmt: 'csv', level: 'scene' },
    { label: 'Songs CSV', fmt: 'csv', level: 'song' },
  ];
  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Download features">
      <label className="mr-1 inline-flex items-center gap-2 text-sm text-ink-muted">
        <input
          type="checkbox"
          className="size-4 accent-[rgb(var(--accent))]"
          checked={pre}
          onChange={(e) => setPre(e.target.checked)}
        />
        Pre-release only
      </label>
      {links.map((l) => (
        <Button key={l.label} asChild variant="outline" size="sm">
          <a href={featuresExportUrl(movieId, l.fmt, l.level, pre)} download>
            <Download className="size-4" aria-hidden />
            {l.label}
          </a>
        </Button>
      ))}
    </div>
  );
}

// -- Send to AuraPredictor -------------------------------------------------------------------
function inputText(v: unknown): string {
  if (v == null) return '';
  return Array.isArray(v) ? v.join(', ') : String(v);
}

function SendToPredictor({ movieId }: { movieId: number }) {
  const q = usePredictorInputs(movieId);
  const predict = usePredict(movieId);
  const [edits, setEdits] = useState<Partial<Record<PredictorInputKey, string>>>({});
  const data = q.data;
  const result: Prediction | null | undefined = predict.data ?? data?.last;

  if (!data) return <Skeleton className="mt-8 h-48" />;
  const value = (k: PredictorInputKey) => edits[k] ?? inputText(data.inputs[k]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const overrides: Partial<Record<PredictorInputKey, unknown>> = {};
    for (const k of EDITABLE) {
      const typed = edits[k];
      if (typed === undefined || typed === inputText(data.inputs[k])) continue;
      overrides[k] =
        k === 'supporting_actors'
          ? typed
              .split(',')
              .map((s) => s.trim())
              .filter(Boolean)
          : k === 'runtime_min'
            ? Number(typed)
            : typed;
    }
    const budget = value('budget');
    predict.mutate({
      release_date: value('release_date') || null,
      budget: budget === '' ? null : Number(budget),
      overrides,
    });
  };

  return (
    <Card className="mt-8">
      <CardBody>
        <section aria-labelledby="send-title">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="send-title" className="font-display text-xl font-semibold text-ink">
              Send to AuraPredictor
            </h2>
            <p className="text-sm text-ink-muted">
              Virtual-audience rating{' '}
              <strong className="text-ink">
                {data.rating != null ? `${data.rating.toFixed(1)}/10` : '—'}
              </strong>{' '}
              picks the revenue band.
            </p>
          </div>
          <p className="mt-1 text-sm text-ink-muted">
            Inputs for <code className="font-mono text-xs">{data.endpoint}</code>, from the
            features. Enter the release date and budget; edit anything that is wrong.
          </p>
          <form onSubmit={submit} className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <Field id="ap-release_date" label="Release date" hint={data.sources.release_date}>
              <Input
                id="ap-release_date"
                type="date"
                required
                value={value('release_date')}
                onChange={(e) => setEdits((s) => ({ ...s, release_date: e.target.value }))}
              />
            </Field>
            <Field
              id="ap-budget"
              label={`Budget${data.budget_unit ? ` (${data.budget_unit})` : ''}`}
              hint={data.budget_unit ? undefined : 'In the unit AuraPredictor expects'}
              optional
            >
              <Input
                id="ap-budget"
                type="number"
                min={0}
                step="any"
                value={value('budget')}
                onChange={(e) => setEdits((s) => ({ ...s, budget: e.target.value }))}
              />
            </Field>
            {EDITABLE.map((k) => (
              <Field
                key={k}
                id={`ap-${k}`}
                label={INPUT_LABEL[k]}
                hint={
                  data.sources[k] ?? (data.missing.includes(k) ? 'Not found: enter it' : undefined)
                }
              >
                <Input
                  id={`ap-${k}`}
                  value={value(k)}
                  type={k === 'runtime_min' ? 'number' : 'text'}
                  invalid={data.missing.includes(k) && !edits[k]}
                  onChange={(e) => setEdits((s) => ({ ...s, [k]: e.target.value }))}
                />
              </Field>
            ))}
            <div className="flex items-end sm:col-span-2 lg:col-span-3">
              <Button type="submit" variant="primary" loading={predict.isPending}>
                <Send className="size-4" aria-hidden />
                Send to AuraPredictor
              </Button>
            </div>
          </form>
          {predict.isError && (
            <p role="alert" className="mt-4 text-sm text-bad">
              {predict.error.message}
            </p>
          )}
          {result && <PredictionResult p={result} />}
        </section>
      </CardBody>
    </Card>
  );
}

const money = (x: number | null, cur: string | null) =>
  x == null
    ? '—'
    : `${x.toLocaleString('en', { maximumFractionDigits: 1 })}${cur ? ` ${cur}` : ''}`;

function bandRating(b: RevenueBand): string {
  if (b.rating_lo == null) return 'any rating';
  return b.rating_lo === b.rating_hi ? `${b.rating_lo}` : `${b.rating_lo}–${b.rating_hi}`;
}

function PredictionResult({ p }: { p: Prediction }) {
  if (p.status !== 'ok') {
    const Icon = p.status === 'unavailable' ? CircleSlash : AlertTriangle;
    const title =
      p.status === 'unavailable'
        ? 'AuraPredictor is not running'
        : p.status === 'incomplete'
          ? 'Some inputs are missing'
          : 'AuraPredictor could not predict';
    return (
      <div role="status" className="mt-6 flex gap-3 rounded-xl bg-warn/10 p-4 text-sm">
        <Icon className="mt-0.5 size-5 shrink-0 text-warn" aria-hidden />
        <div>
          <p className="font-medium text-ink">{title}</p>
          <p className="text-ink-muted">{p.message}</p>
        </div>
      </div>
    );
  }
  const chosen = p.chosen != null ? p.bands[p.chosen] : null;
  return (
    <div role="status" className="mt-6">
      {chosen && (
        <p className="text-sm text-ink">
          Revenue band for our rating:{' '}
          <strong className="font-display text-lg">{money(chosen.revenue, chosen.currency)}</strong>
          {chosen.low != null && chosen.high != null && (
            <span className="text-ink-muted">
              {' '}
              (range {money(chosen.low, null)}–{money(chosen.high, chosen.currency)})
            </span>
          )}
          {chosen.tier && <Badge className="ml-2">{chosen.tier}</Badge>}
        </p>
      )}
      {p.why && <p className="mt-1 text-sm text-ink-muted">{p.why}.</p>}
      <table className="mt-4 w-full max-w-2xl text-sm">
        <caption className="sr-only">Revenue band per assumed rating</caption>
        <thead className="text-left text-xs uppercase tracking-wide text-ink-subtle">
          <tr>
            <th scope="col" className="py-2 pr-4 font-medium">
              Rating
            </th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">
              Revenue
            </th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">
              Low
            </th>
            <th scope="col" className="py-2 pr-4 text-right font-medium">
              High
            </th>
            <th scope="col" className="py-2 font-medium">
              Tier
            </th>
          </tr>
        </thead>
        <tbody>
          {p.bands.map((b, i) => (
            <tr
              key={i}
              aria-current={i === p.chosen ? 'true' : undefined}
              className={cn('border-t border-border', i === p.chosen && 'bg-accent/10 font-medium')}
            >
              <td className="py-2 pr-4">
                {bandRating(b)}
                {i === p.chosen && (
                  <Badge tone="accent" size="sm" className="ml-2">
                    Our rating
                  </Badge>
                )}
              </td>
              <td className="py-2 pr-4 text-right tabular-nums">{money(b.revenue, null)}</td>
              <td className="py-2 pr-4 text-right tabular-nums">{money(b.low, null)}</td>
              <td className="py-2 pr-4 text-right tabular-nums">{money(b.high, null)}</td>
              <td className="py-2">{b.tier ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="mt-3 text-xs text-ink-muted">
        <summary className="cursor-pointer">Request sent</summary>
        <pre className="mt-2 overflow-x-auto rounded-lg bg-surface-2 p-3 font-mono">
          {JSON.stringify(p.request, null, 2)}
        </pre>
      </details>
    </div>
  );
}

// -- the feature table -----------------------------------------------------------------------
function FeatureTable({
  meta,
  groups,
  values,
  provenance,
}: {
  meta: FeatureMeta[];
  groups: Record<FeatureGroupId, { label: string; description: string }>;
  values: Record<string, FeatureValue>;
  provenance: Record<string, { source: string; rationale?: string }>;
}) {
  const [group, setGroup] = useState<'all' | FeatureGroupId>('all');
  const [q, setQ] = useState('');
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return meta.filter(
      (f) =>
        (group === 'all' || f.group === group) &&
        (!needle || f.key.includes(needle) || f.definition.toLowerCase().includes(needle)),
    );
  }, [meta, group, q]);
  return (
    <section aria-labelledby="features-title" className="mt-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 id="features-title" className="font-display text-xl font-semibold text-ink">
          Movie features
        </h2>
        <div role="search" className="w-64">
          <Input
            aria-label="Search features"
            placeholder="Search features"
            leading={<Search className="size-4" aria-hidden />}
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
      </div>
      <Tabs value={group} onValueChange={(v) => setGroup(v as typeof group)} className="mt-4">
        <TabsList aria-label="Feature group">
          <TabsTrigger value="all">All</TabsTrigger>
          {(Object.keys(groups) as FeatureGroupId[]).map((g) => (
            <TabsTrigger key={g} value={g}>
              {groups[g].label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value={group} className="mt-0">
          {group !== 'all' && (
            <p className="mt-2 text-sm text-ink-muted">{groups[group].description}</p>
          )}
          <div className="mt-4 overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-sm">
              <caption className="sr-only">Movie features ({rows.length})</caption>
              <thead className="bg-surface-2 text-left text-xs uppercase tracking-wide text-ink-subtle">
                <tr>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Feature
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Value
                  </th>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Unit
                  </th>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Available
                  </th>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Source stage
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((f) => {
                  const why = provenance[f.key]?.rationale;
                  return (
                    <tr key={f.key} className="border-t border-border align-top">
                      <th scope="row" className="px-4 py-2 text-left font-normal">
                        <code className="font-mono text-xs text-ink">{f.key}</code>
                        <p className="text-xs text-ink-muted">{f.definition}</p>
                        {why && <p className="mt-0.5 text-xs text-ink-subtle">Why: {why}</p>}
                      </th>
                      <td className="px-4 py-2 text-right tabular-nums text-ink">
                        {formatFeature(values[f.key], f)}
                        {values[f.key] == null && <span className="sr-only"> (not measured)</span>}
                      </td>
                      <td className="px-4 py-2 text-ink-muted">{f.unit || '—'}</td>
                      <td className="px-4 py-2">
                        {f.avail === 'pre' ? (
                          <Badge size="sm">Pre-release</Badge>
                        ) : (
                          <Badge size="sm" tone="outline">
                            Post-release
                          </Badge>
                        )}
                      </td>
                      <td className="px-4 py-2 font-mono text-xs text-ink-muted">{f.source}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </TabsContent>
      </Tabs>
    </section>
  );
}
