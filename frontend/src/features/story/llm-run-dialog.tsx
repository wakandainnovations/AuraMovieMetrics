import { BrainCircuit, CircleAlert } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';

import {
  Button,
  Dialog,
  DialogClose,
  DialogContent,
  DialogTrigger,
  Field,
  Input,
  Meter,
  Skeleton,
} from '@/components/ui';
import { toast } from '@/components/ui/toast';
import {
  ApiError,
  useLlmBudget,
  useLlmEstimate,
  useRunLlm,
  type LlmEstimate,
  type StageEstimate,
} from '@/lib/api';

import { usd } from './story-vocab';

/* "Understand scenes" (P13): a dry-run cost estimate of the four LLM stages, shown before
 * anything is sent, with the movie's spend so far and its budget (editable). Running queues
 * a job; the server re-checks the estimate against the budget and the confirmed amount. */

const STAGE_LABEL: Record<string, string> = {
  refine_scenes: 'Refine scene boundaries',
  scene_understanding: 'Scene understanding',
  roles: 'Roles & key segments',
  movie_synthesis: 'Movie synthesis',
};

const nf = new Intl.NumberFormat('en');

function StageRow({ s }: { s: StageEstimate }) {
  const live = s.calls - s.cached_calls;
  return (
    <tr className="border-t border-border/60 align-top">
      <th scope="row" className="py-1.5 pr-2 text-left font-normal">
        <span className="text-ink">{STAGE_LABEL[s.stage] ?? s.stage}</span>
        <span className="block text-2xs text-ink-subtle">
          {s.provider === 'claude' ? s.model : `${s.provider} · ${s.model}`}
          {s.note && ` · ${s.note}`}
        </span>
      </th>
      <td className="tabular py-1.5 pr-2 text-right font-mono">
        {nf.format(live)}
        {s.cached_calls > 0 && (
          <span className="block text-2xs text-ink-subtle">+{nf.format(s.cached_calls)} cached</span>
        )}
      </td>
      <td className="tabular py-1.5 pr-2 text-right font-mono">{nf.format(s.images)}</td>
      <td className="tabular py-1.5 pr-2 text-right font-mono">
        {nf.format(Math.round(s.input_tokens / 1000))}k / {nf.format(Math.round(s.output_tokens / 1000))}k
      </td>
      <td className="tabular py-1.5 text-right font-mono text-ink">{usd(s.cost_usd)}</td>
    </tr>
  ); // prettier-ignore
}

export function EstimateTable({ est }: { est: LlmEstimate }) {
  return (
    <table className="w-full text-xs text-ink-muted">
      <caption className="sr-only">Estimated LLM calls and cost per stage</caption>
      <thead className="text-2xs uppercase tracking-wider text-ink-subtle">
        <tr>
          <th scope="col" className="pb-1 text-left font-medium">Stage</th>
          <th scope="col" className="pb-1 pr-2 text-right font-medium">Calls</th>
          <th scope="col" className="pb-1 pr-2 text-right font-medium">Frames</th>
          <th scope="col" className="pb-1 pr-2 text-right font-medium">Tokens in / out</th>
          <th scope="col" className="pb-1 text-right font-medium">Cost</th>
        </tr>
      </thead>
      <tbody>
        {est.stages.map((s) => (
          <StageRow key={s.stage} s={s} />
        ))}
      </tbody>
      <tfoot>
        <tr className="border-t border-border-strong">
          <th scope="row" colSpan={4} className="pt-1.5 text-left font-medium text-ink">
            Estimated total
          </th>
          <td className="tabular pt-1.5 text-right font-mono font-semibold text-ink">{usd(est.total_usd)}</td>
        </tr>
      </tfoot>
    </table>
  ); // prettier-ignore
}

function BudgetEditor({ movieId, est }: { movieId: number; est: LlmEstimate }) {
  const id = useId();
  const save = useLlmBudget(movieId);
  const [value, setValue] = useState(String(est.budget_usd));
  const n = Number(value);
  const invalid = value.trim() === '' || !Number.isFinite(n) || n < 0;
  const custom = Math.abs(est.budget_usd - est.budget_default_usd) > 1e-9;
  return (
    <form
      className="flex items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!invalid) save.mutate(n);
      }}
    >
      <div className="w-40">
        <Field id={id} label="Budget for this movie" error={invalid ? 'Enter an amount ≥ 0' : undefined}>
          <Input id={id} type="number" inputMode="decimal" min={0} step={0.5} value={value}
            invalid={invalid} leading="$" onChange={(e) => setValue(e.target.value)} />
        </Field>
      </div>
      <Button type="submit" variant="outline" size="sm" disabled={invalid || save.isPending || n === est.budget_usd}>
        Save
      </Button>
      {custom && (
        <Button type="button" variant="ghost" size="sm" disabled={save.isPending} onClick={() => save.mutate(null)}>
          Use default ({usd(est.budget_default_usd)})
        </Button>
      )}
    </form>
  ); // prettier-ignore
}

export function LlmRunDialog({
  movieId,
  trigger,
  onJobCreated,
}: {
  movieId: number;
  trigger?: ReactNode;
  onJobCreated?: (jobId: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const est = useLlmEstimate(movieId, open);
  const run = useRunLlm(movieId);
  const e = est.data;
  const after = e ? e.spent_usd + e.total_usd : 0;
  const error = run.error instanceof ApiError ? run.error.message : null;
  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) run.reset(); }}>
      <DialogTrigger asChild>
        {trigger ?? (
          <Button variant="outline" size="sm">
            <BrainCircuit aria-hidden /> LLM understanding
          </Button>
        )}
      </DialogTrigger>
      <DialogContent
        size="lg"
        title="LLM scene understanding"
        description="A dry-run estimate: nothing is sent until you run it. Answers are cached, so a re-run only pays for what changed."
        footer={
          <>
            <DialogClose asChild>
              <Button variant="ghost">Cancel</Button>
            </DialogClose>
            <Button variant="primary" disabled={!e || !e.within_budget || run.isPending}
              onClick={() => e && run.mutate(e.total_usd, {
                onSuccess: (r) => {
                  toast.success(`Queued job #${r.job.id}`, { description: `Estimated ${usd(r.estimate.total_usd)}` });
                  setOpen(false);
                  onJobCreated?.(r.job.id);
                },
              })}>
              <BrainCircuit aria-hidden />
              {e ? `Run for ≈ ${usd(e.total_usd)}` : 'Run'}
            </Button>
          </>
        }
      >
        {est.isError ? (
          <p role="alert" className="text-sm text-bad">Could not estimate the cost: {(est.error as Error).message}</p>
        ) : !e ? (
          <Skeleton className="h-48" />
        ) : (
          <div className="space-y-4">
            {!e.llm_key_set && (
              <p className="flex items-start gap-2 rounded-lg bg-warn/10 p-3 text-xs text-warn">
                <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
                No Anthropic API key is set, so these stages run on the local Ollama model (no API
                cost, lower quality).
              </p>
            )}
            <EstimateTable est={e} />
            <div className="space-y-1.5">
              <Meter value={Math.min(after, e.budget_usd)} max={e.budget_usd || 1}
                label="Spend on this movie after the run, against its budget" showLabel
                {...(e.within_budget ? {} : { color: 'rgb(var(--bad))' })}
                format={() => `${usd(e.spent_usd)} spent + ${usd(e.total_usd)} = ${usd(after)} of ${usd(e.budget_usd)}`} />
              {!e.within_budget && (
                <p role="alert" className="text-xs text-bad">
                  This run would pass the movie's budget. Raise the budget to run it.
                </p>
              )}
            </div>
            <BudgetEditor key={e.budget_usd} movieId={movieId} est={e} />
            <p className="text-2xs text-ink-subtle">{e.note}</p>
            {error && <p role="alert" className="text-xs text-bad">{error}</p>}
          </div>
        )}
      </DialogContent>
    </Dialog>
  ); // prettier-ignore
}
