import { Link2, Quote } from 'lucide-react';

import { Badge } from '@/components/ui';
import type { LineImpact, SceneLLM, SceneTypeCall } from '@/lib/api';
import { cn } from '@/lib/cn';
import { useTheme } from '@/lib/theme';

import {
  IMPACT_LABEL,
  NARRATIVE_LABEL,
  genreColor,
  impactKinds,
  typeGroupColor,
  words,
} from './story-vocab';

/* LLM scene understanding in the UI (P13): scene type badges with their reasons, the genre mix
 * bar, the scene's summary / narrative function / expressed vs induced emotion, and dialogue
 * impact chips on transcript lines. Colour is never the only cue: every bar segment and chip
 * carries its name in text, and every call its "why" in a tooltip / details. */

// ------------------------------------------------------------------ scene type badges
export function SceneTypeBadges({ types, max = 4 }: { types: SceneTypeCall[]; max?: number }) {
  const theme = useTheme();
  if (!types.length) return null;
  return (
    <ul className="flex flex-wrap gap-1" aria-label="Scene types">
      {types.slice(0, max).map((t) => (
        <li key={t.type}>
          <Badge
            tone="outline"
            title={[t.why, t.source === 'roles' ? 'Marked by the roles stage' : null]
              .filter(Boolean)
              .join('\n') || undefined}
          >
            <span
              aria-hidden
              className="size-2 rounded-full"
              style={{ background: typeGroupColor(t.group, theme) }}
            />
            {t.label ?? words(t.type)} {Math.round(t.confidence * 100)}%
          </Badge>
        </li>
      ))}
    </ul>
  ); // prettier-ignore
}

// ------------------------------------------------------------------ genre mix
export function GenreMixBar({
  mix,
  className,
}: {
  mix: Record<string, number>;
  className?: string;
}) {
  const theme = useTheme();
  const parts = Object.entries(mix)
    .filter(([, w]) => w > 0.005)
    .sort((a, b) => b[1] - a[1]);
  if (!parts.length) return null;
  const total = parts.reduce((s, [, w]) => s + w, 0) || 1;
  const text = parts.map(([g, w]) => `${words(g)} ${Math.round((100 * w) / total)}%`).join(', ');
  return (
    <figure className={cn('space-y-1', className)}>
      <div
        role="img"
        aria-label={`Genre mix: ${text}`}
        className="flex h-2 w-full overflow-hidden rounded-full bg-surface-3"
      >
        {parts.map(([g, w]) => (
          <span
            key={g}
            className="h-full border-r border-base last:border-r-0"
            style={{ width: `${(100 * w) / total}%`, background: genreColor(g, theme) }}
            title={`${words(g)} ${Math.round((100 * w) / total)}%`}
          />
        ))}
      </div>
      <figcaption className="flex flex-wrap gap-x-2 gap-y-0.5 text-2xs text-ink-muted">
        {parts.slice(0, 4).map(([g, w]) => (
          <span key={g} className="inline-flex items-center gap-1 capitalize">
            <span aria-hidden className="size-2 rounded-full" style={{ background: genreColor(g, theme) }} />
            {words(g)} <span className="tabular font-mono">{Math.round((100 * w) / total)}%</span>
          </span>
        ))}
      </figcaption>
    </figure>
  ); // prettier-ignore
}

// ------------------------------------------------------------------ the scene's story
function EmotionLine({ label, e }: { label: string; e: SceneLLM['expressed'] }) {
  if (!e?.family) return null;
  return (
    <div className="flex items-baseline gap-2">
      <dt className="w-16 shrink-0 text-ink-subtle">{label}</dt>
      <dd className="min-w-0" title={e.why}>
        <span className="capitalize text-ink">{e.family}</span>
        {e.nuance && <span className="text-ink-muted"> · {e.nuance}</span>}
        <span className="tabular ml-1 font-mono text-ink-subtle">{Math.round(e.intensity)}</span>
      </dd>
    </div>
  );
}

/** Summary, narrative function, expressed vs induced emotion, tonality and setup/payoff links. */
export function SceneStory({
  llm,
  onScene,
}: {
  llm: SceneLLM;
  /** Jump to a linked scene (1-based number, as the model cites it). */
  onScene?: (n: number) => void;
}) {
  return (
    <section aria-label="Scene understanding" className="space-y-1.5 text-xs">
      <p className="leading-snug text-ink">{llm.summary}</p>
      {llm.narrative_function && (
        <p className="flex flex-wrap items-center gap-1" title={llm.narrative_why ?? undefined}>
          <Badge tone="accent" size="sm">
            {NARRATIVE_LABEL[llm.narrative_function] ?? words(llm.narrative_function)}
          </Badge>
          {llm.narrative_secondary.slice(0, 2).map((n) => (
            <Badge key={n} tone="neutral" size="sm">
              {NARRATIVE_LABEL[n] ?? words(n)}
            </Badge>
          ))}
          {llm.tonality.slice(0, 3).map((t) => (
            <span key={t} className="text-2xs capitalize text-ink-subtle">
              {t}
            </span>
          ))}
        </p>
      )}
      <dl className="space-y-0.5 text-2xs">
        <EmotionLine label="On screen" e={llm.expressed} />
        <EmotionLine label="Audience" e={llm.induced} />
      </dl>
      {llm.links.length > 0 && (
        <ul aria-label="Links to earlier scenes" className="space-y-0.5 text-2xs text-ink-muted">
          {llm.links.slice(0, 3).map((l) => (
            <li key={`${l.scene}-${l.kind}`} className="flex items-start gap-1">
              <Link2 aria-hidden className="mt-0.5 size-3 shrink-0 text-ink-subtle" />
              <span>
                <span className="capitalize">{l.kind}</span> of{' '}
                {onScene ? (
                  <button type="button" onClick={() => onScene(l.scene)}
                    className="rounded-sm text-accent-fg underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60">
                    scene {l.scene}
                  </button>
                ) : (
                  `scene ${l.scene}`
                )}
                : {l.why}
              </span>
            </li>
          ))}
        </ul>
      )}
      {llm.model && (
        <p className="text-2xs text-ink-subtle">
          {llm.model}
          {llm.prompt && ` · ${llm.prompt}`}
        </p>
      )}
    </section>
  ); // prettier-ignore
}

// ------------------------------------------------------------------ dialogue impact chips
export function ImpactChips({
  impact,
  max = 2,
  min = 0.5,
}: {
  impact: LineImpact | null | undefined;
  max?: number;
  min?: number;
}) {
  const kinds = impactKinds(impact, min).slice(0, max);
  if (!kinds.length) return null;
  return (
    <span className="ml-1.5 inline-flex gap-1 align-middle" data-testid="line-impact">
      {kinds.map(([k, v]) => (
        <Badge key={k} tone={k === 'threat' ? 'bad' : k === 'humor' ? 'ok' : 'info'} size="sm"
          title={`${IMPACT_LABEL[k] ?? words(k)} ${Math.round(v * 100)}%${impact?.why ? ` · ${impact.why}` : ''}`}>
          {k === 'quotable' && <Quote aria-hidden />}
          {IMPACT_LABEL[k] ?? words(k)}
        </Badge>
      ))}
    </span>
  ); // prettier-ignore
}
