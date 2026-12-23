import { Skeleton } from '@/components/ui';
import { signed } from '@/features/outlook/format';
import { PersonaSelect } from '@/features/outlook/persona-select';
import { usePersonaOutlooks, usePersonas, type CompareMovie } from '@/lib/api';

/* The compared films under one audience persona (P25): rating, hit chance and every term. */

const NONE = 'none';

export function PersonaCompare({
  movies,
  persona,
  onPersona,
}: {
  movies: CompareMovie[];
  persona: string | undefined;
  onPersona: (id: string | undefined) => void;
}) {
  const list = usePersonas();
  const enabled = (list.data?.items ?? []).filter((p) => p.enabled);
  const chosen = enabled.find((p) => p.id === persona);
  const qs = usePersonaOutlooks(
    movies.map((m) => m.id),
    chosen?.id,
  );
  const terms = new Map<string, string>();
  for (const q of qs)
    for (const t of q.data?.persona_rating.breakdown ?? []) terms.set(t.id, t.label);
  const pick = (i: number, id: string) =>
    qs[i]?.data?.persona_rating.breakdown.find((t) => t.id === id);

  return (
    <section aria-labelledby="cmp-persona" className="mt-8">
      <h2 id="cmp-persona" className="font-display text-xl font-semibold text-ink">
        For one audience
      </h2>
      <PersonaSelect
        className="mt-3"
        label="Audience"
        value={chosen?.id ?? NONE}
        onChange={(id) => onPersona(id === NONE ? undefined : id)}
        options={[
          { id: NONE, label: 'No audience' },
          ...enabled.map((p) => ({ id: p.id, label: p.label })),
        ]}
      />
      {chosen && (
        <div className="mt-4 overflow-x-auto rounded-xl border border-border">
          <table className="w-full text-sm">
            <caption className="sr-only">Films rated by the {chosen.label} audience</caption>
            <thead className="bg-surface-2 text-xs text-ink-muted">
              <tr>
                <td className="px-4 py-2" />
                {movies.map((m) => (
                  <th key={m.id} scope="col" className="px-4 py-2 text-right font-medium">
                    {m.title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-border">
                <th scope="row" className="px-4 py-2 text-left font-medium text-ink">
                  Rating
                </th>
                {qs.map((q, i) => (
                  <td
                    key={movies[i]?.id ?? i}
                    className="px-4 py-2 text-right tabular-nums text-ink"
                  >
                    {q.isPending ? (
                      <Skeleton className="ml-auto h-5 w-12" />
                    ) : q.isError ? (
                      <span className="text-xs text-ink-muted">{q.error.message}</span>
                    ) : (
                      <>
                        <strong className="text-lg">
                          {q.data.persona_rating.rating.value.toFixed(1)}
                        </strong>{' '}
                        <span className="text-xs text-ink-muted">
                          {q.data.persona_rating.rating.low.toFixed(1)}–
                          {q.data.persona_rating.rating.high.toFixed(1)}
                        </span>
                      </>
                    )}
                  </td>
                ))}
              </tr>
              <tr className="border-t border-border">
                <th scope="row" className="px-4 py-2 text-left font-medium text-ink">
                  Hit chance
                </th>
                {qs.map((q, i) => (
                  <td
                    key={movies[i]?.id ?? i}
                    className="px-4 py-2 text-right tabular-nums text-ink"
                  >
                    {q.data ? `${Math.round(q.data.persona_rating.hit.hit * 100)}%` : '—'}
                  </td>
                ))}
              </tr>
              {[...terms].map(([id, label]) => (
                <tr key={id} className="border-t border-border">
                  <th scope="row" className="px-4 py-2 text-left font-normal text-ink-muted">
                    {label}
                  </th>
                  {movies.map((m, i) => {
                    const t = pick(i, id);
                    return (
                      <td key={m.id} className="px-4 py-2 text-right tabular-nums text-ink">
                        {t?.status === 'ok' ? signed(t.points) : '—'}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
