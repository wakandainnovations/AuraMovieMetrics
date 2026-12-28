import { Select, toast } from '@/components/ui';
import { isBusy, studioError, useClipFaces, useStudioActions, type ClipDetail } from '@/lib/api';
import { formatSpan } from '@/lib/format';

/** Who is on screen. Naming a face re-scores this clip and teaches the project's other clips. */
export function ClipFaces({ clip }: { clip: ClipDetail }) {
  const q = useClipFaces(clip.id, !isBusy(clip));
  const { tagFace } = useStudioActions();
  if (!q.data?.clusters.length) return null;
  const { clusters, cast } = q.data;
  return (
    <section aria-label="Faces" className="mt-12">
      <h2 className="font-display text-xl font-semibold text-ink">Who is on screen</h2>
      <p className="mt-1 text-sm text-ink-muted">
        {cast.length
          ? 'Name a face to score the right person’s entry. The project remembers it for the next clip.'
          : 'Add the cast to the project, then name the faces here.'}
      </p>
      <ul className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {clusters.map((c) => {
          const known = c.person && cast.some((p) => p.person_id === c.person?.id);
          return (
            <li key={c.id} className="flex items-center gap-3">
              {c.samples[0]?.thumb_url ? (
                <img
                  src={c.samples[0].thumb_url}
                  alt=""
                  className="size-14 shrink-0 rounded-lg object-cover"
                />
              ) : (
                <span className="size-14 shrink-0 rounded-lg bg-surface-2" />
              )}
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm text-ink">
                  {c.label}
                  <span className="text-ink-subtle"> · {formatSpan(c.screen_s)}</span>
                </p>
                {cast.length > 0 && (
                  <Select
                    size="sm"
                    className="mt-1 w-full"
                    label={`Who is ${c.label}?`}
                    value={known ? String(c.person?.id) : 'none'}
                    onValueChange={(v) =>
                      tagFace.mutate(
                        { id: clip.id, cluster: c.id, person_id: v === 'none' ? null : Number(v) },
                        {
                          onError: (e) =>
                            toast.error('Not saved', { description: studioError(e).message }),
                        },
                      )
                    }
                    options={[
                      { value: 'none', label: 'Not in the cast' },
                      ...cast.map((p) => ({
                        value: String(p.person_id),
                        label: p.character ? `${p.character} (${p.name})` : p.name,
                      })),
                    ]}
                  />
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
