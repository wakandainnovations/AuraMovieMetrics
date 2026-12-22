import { Link } from '@tanstack/react-router';
import { CircleOff, Clock, RefreshCw, UsersRound } from 'lucide-react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Badge, Button, Card, CardBody, EmptyState, Skeleton, toast } from '@/components/ui';
import { ApiError, usePersonas, useRebuildPersona, type PersonaCard } from '@/lib/api';

import { fmt, pct, signed } from './format';

/* Personas (P23): one card per audience in personas.yaml. Each enabled persona shows its newest
 * version's headline (rated films, base rating, hit rate, top like and hero, the profile
 * summary); disabled personas are listed but never built. Rebuild queues a job that shows in the
 * Analysis Monitor; the scheduler also rebuilds monthly on its own. */

export function PersonasPage() {
  const q = usePersonas();
  const rebuild = useRebuildPersona();
  const data = q.data;

  const onRebuild = (p: PersonaCard) =>
    rebuild.mutate(
      { id: p.id, force: !p.rebuild_due },
      {
        onSuccess: (r) =>
          toast.success(`Rebuild queued (job #${r.job_id})`, {
            description: 'It runs on the worker; follow it in the Analysis Monitor.',
          }),
        onError: (e) =>
          toast.error(e instanceof ApiError ? e.message : 'Could not queue a rebuild'),
      },
    );

  return (
    <Page>
      <PageHeader
        eyebrow="Audience"
        title="Personas"
        description={
          data
            ? `What each regional audience rewards and punishes, from the last ${data.window_years} years of rated films and genuine social posts. Rebuilt ${data.cadence}; every version is kept.`
            : 'What each regional audience rewards and punishes.'
        }
        actions={
          data?.active_job ? (
            <Badge tone="info">
              <Clock aria-hidden /> Rebuild {data.active_job.status} · job #{data.active_job.id}
            </Badge>
          ) : null
        }
      />
      {q.isPending ? (
        <div className="mt-8 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-56" />
          ))}
        </div>
      ) : q.isError || !data ? (
        <EmptyState
          className="mt-8"
          icon={<UsersRound />}
          title="Personas are unavailable"
          description="The API did not answer. Is the backend running?"
        />
      ) : (
        <ul aria-label="Personas" className="mt-8 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {data.items.map((p) => (
            <li key={p.id}>
              <PersonaCardView
                p={p}
                onRebuild={() => onRebuild(p)}
                busy={rebuild.isPending || data.active_job != null}
              />
            </li>
          ))}
        </ul>
      )}
    </Page>
  );
}

function PersonaCardView({
  p,
  onRebuild,
  busy,
}: {
  p: PersonaCard;
  onRebuild: () => void;
  busy: boolean;
}) {
  const v = p.latest;
  const h = v?.headline;
  return (
    <Card className="flex h-full flex-col" interactive={p.enabled && v != null}>
      <CardBody className="flex flex-1 flex-col gap-3">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold text-ink">
              {p.enabled && v ? (
                <Link
                  to="/personas/$personaId"
                  params={{ personaId: p.id }}
                  className="rounded hover:text-accent-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
                >
                  {p.label}
                </Link>
              ) : (
                p.label
              )}
            </h2>
            <p className="text-xs text-ink-subtle">
              {p.composite.length > 0
                ? `Composite: ${p.composite.join(' + ')} (market-size weighted)`
                : p.languages.join(', ')}
            </p>
          </div>
          {!p.enabled ? (
            <Badge tone="outline">
              <CircleOff aria-hidden /> Disabled
            </Badge>
          ) : v ? (
            <Badge tone="neutral" className="tabular">
              {v.version}
            </Badge>
          ) : (
            <Badge tone="warn">Not built</Badge>
          )}
        </div>
        {h ? (
          <>
            <dl className="grid grid-cols-3 gap-2 text-sm">
              <Stat label="Rated films" value={fmt(h.rated_films)} />
              <Stat label="Base rating" value={fmt(h.rating_base, 2)} />
              <Stat label="Hit rate" value={pct(h.hit_rate)} />
            </dl>
            <p className="line-clamp-3 text-sm text-ink-muted">{h.summary}</p>
            <ul className="space-y-1 text-xs text-ink-muted">
              {h.top_like && (
                <li>
                  Top rating like: <span className="text-ink">{h.top_like.label}</span>{' '}
                  <span className="tabular">
                    ({signed(h.top_like.delta)}, n={h.top_like.n})
                  </span>
                </li>
              )}
              {h.top_hero && (
                <li>
                  Most supported hero: <span className="text-ink">{h.top_hero}</span>
                </li>
              )}
              <li>
                {fmt(h.genuine_opinion_posts)} genuine opinion posts · window {v.window_start} →{' '}
                {v.window_end}
              </li>
            </ul>
          </>
        ) : (
          <p className="text-sm text-ink-muted">
            {p.enabled
              ? 'No version yet. The scheduler builds it on start-up, or rebuild now.'
              : 'Defined in personas.yaml but switched off until there is enough data.'}
          </p>
        )}
        <div className="mt-auto flex items-center justify-between gap-2 pt-2">
          <span className="text-xs text-ink-subtle">{p.enabled ? p.rebuild_reason : ''}</span>
          {p.enabled && (
            <Button size="sm" variant="ghost" onClick={onRebuild} disabled={busy}>
              <RefreshCw aria-hidden /> {p.rebuild_due ? 'Build' : 'Rebuild'}
              <span className="sr-only"> {p.label}</span>
            </Button>
          )}
        </div>
      </CardBody>
    </Card>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-surface-2 px-2 py-1.5">
      <dt className="text-2xs uppercase tracking-wide text-ink-subtle">{label}</dt>
      <dd className="tabular text-base text-ink">{value}</dd>
    </div>
  );
}
