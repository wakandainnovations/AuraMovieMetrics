import { Link, useNavigate } from '@tanstack/react-router';
import { Crown, Users } from 'lucide-react';
import { useState } from 'react';

import { Avatar, Badge, Button, EmotionChip, Skeleton } from '@/components/ui';
import { EMOTION_BY_ID } from '@/design/emotions';
import { usePeople, type PersonRow } from '@/lib/api';
import { formatSpan, formatTimecode } from '@/lib/format';

/* Cast & Crew (P17): the people in the film. Screen time from the face tracks, dialogue time from
 * the named transcript, the emotional range read off their faces, a presence strip over the film
 * (click to play there) and the actor's record before this film. */

const ROLE: Record<string, { label: string; tone: 'accent' | 'bad' | 'info' | 'neutral' }> = {
  hero: { label: 'Hero', tone: 'accent' },
  heroine: { label: 'Heroine', tone: 'info' },
  villain: { label: 'Villain', tone: 'bad' },
  secondary_villain: { label: 'Henchman', tone: 'bad' },
  comic_relief: { label: 'Comic relief', tone: 'neutral' },
  mentor: { label: 'Mentor', tone: 'neutral' },
  family: { label: 'Family', tone: 'neutral' },
  sidekick: { label: 'Sidekick', tone: 'neutral' },
  supporting: { label: 'Supporting', tone: 'neutral' },
  lead: { label: 'Lead', tone: 'accent' },
};
const FIRST = 12;
const pretty = (s: string) => s.replace(/_/g, ' ');

export function PeopleSection({ movieId }: { movieId: number }) {
  const q = usePeople(movieId);
  const [all, setAll] = useState(false);
  const d = q.data;
  if (q.isError) return null;
  if (!d)
    return (
      <div className="mt-8 space-y-2">
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
    );
  if (!d.characters.length) return null;
  const rows = all ? d.characters : d.characters.slice(0, FIRST);
  const duration = d.duration_s ?? 1;
  return (
    <section aria-labelledby="people-h" className="mt-8">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="people-h" className="flex items-center gap-2 font-display text-lg font-semibold">
            <Users className="size-4 text-ink-subtle" aria-hidden /> People in the film
            <span className="tabular text-sm font-normal text-ink-subtle">
              {d.characters.length}
            </span>
          </h2>
          <p className="text-sm text-ink-muted">
            Ranked by lead score. Screen time is face-visible time; dialogue is{' '}
            {d.dialogue_source === 'provisional'
              ? 'provisional (diarization only)'
              : 'from the named transcript'}
            .
            {!d.scorecard &&
              ' Emotional range and presence appear once the movie scorecard has run.'}
          </p>
        </div>
      </div>
      <ul className="divide-y divide-border overflow-hidden rounded-2xl border border-border bg-surface-1">
        {rows.map((c) => (
          <li key={c.id}>
            <PersonRowView movieId={movieId} c={c} duration={duration} />
          </li>
        ))}
      </ul>
      {d.characters.length > FIRST && (
        <Button
          variant="ghost"
          size="sm"
          className="mt-2"
          onClick={() => setAll((v) => !v)}
          aria-expanded={all}
        >
          {all ? 'Show the top 12' : `Show all ${d.characters.length}`}
        </Button>
      )}
    </section>
  );
}

function PersonRowView({
  movieId,
  c,
  duration,
}: {
  movieId: number;
  c: PersonRow;
  duration: number;
}) {
  const role = c.story_role ? ROLE[c.story_role] : null;
  const er = c.emotional_range;
  const tr = c.credit?.track_record;
  const name = c.name ?? c.label;
  return (
    <article aria-label={`${name}${c.person ? `, played by ${c.person.name}` : ''}`} className="grid gap-4 p-4 lg:grid-cols-[minmax(220px,1.1fr)_minmax(180px,0.9fr)_minmax(200px,1fr)_minmax(260px,1.4fr)]">
      <div className="flex min-w-0 gap-3">
        <Avatar name={name} src={c.thumb_url ?? c.person?.photo_url ?? null} size={52} leadRank={c.lead_rank} />
        <div className="min-w-0 space-y-0.5">
          <p className="flex flex-wrap items-center gap-1.5 font-medium text-ink">
            <span className="truncate">{name}</span>
            {role && (
              <Badge size="sm" tone={role.tone} title={c.story_why ?? undefined}>
                {c.story_role === 'hero' && <Crown aria-hidden />}
                {role.label}
              </Badge>
            )}
          </p>
          <p className="truncate text-sm text-ink-muted">{c.person ? c.person.name : 'Unidentified'}</p>
          {c.lead_rank != null && <p className="text-2xs text-ink-subtle">Lead #{c.lead_rank}</p>}
        </div>
      </div>
      <dl className="grid grid-cols-2 content-start gap-x-4 gap-y-1 text-xs">
        <dt className="text-ink-subtle">On screen</dt>
        <dd className="tabular font-mono text-ink">{formatSpan(c.screen_time_s)} <span className="text-ink-subtle">{(c.screen_share * 100).toFixed(0)}%</span></dd>
        <dt className="text-ink-subtle">Talking</dt>
        <dd className="tabular font-mono text-ink">{c.dialogue_s != null ? formatSpan(c.dialogue_s) : '—'}{c.dialogue?.lines != null && <span className="whitespace-nowrap text-ink-subtle"> {c.dialogue.lines} lines</span>}</dd>
        <dt className="text-ink-subtle">Scenes</dt>
        <dd className="tabular font-mono text-ink">{c.scenes.length}</dd>
        <dt className="text-ink-subtle">First seen</dt>
        <dd>
          {c.first_appearance_s != null ? (
            <Link to="/movies/$movieId/screening" params={{ movieId: String(movieId) }} search={{ t: Math.round(c.first_appearance_s) }} className="tabular font-mono text-ink underline-offset-2 hover:underline">
              <span className="sr-only">Play at </span>{formatTimecode(c.first_appearance_s)}
            </Link>
          ) : '—'}
        </dd>
      </dl>
      <div className="min-w-0 space-y-1.5">
        <p className="text-xs text-ink-subtle">
          Emotional range{' '}
          {er && er.readings > 0 && (
            <span className="text-ink-muted"><span className="tabular font-mono text-ink">{er.nuances}</span> nuances · {er.families} families</span>
          )}
        </p>
        {er && er.top.length > 0 ? (
          <ul className="flex flex-wrap gap-1" aria-label={`${name}'s most expressed emotions`}>
            {er.top.slice(0, 4).map((n) => (
              <li key={`${n.family}-${n.nuance}`}>
                {n.family in EMOTION_BY_ID ? <EmotionChip family={n.family} nuance={n.nuance} intensity={Math.round(n.share * 100)} size="sm" /> : <Badge size="sm">{pretty(n.nuance)}</Badge>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-2xs text-ink-subtle">{er ? er.rationale : 'Not measured yet'}</p>
        )}
      </div>
      <div className="min-w-0 space-y-2">
        {c.presence ? <PresenceStrip movieId={movieId} name={name} presence={c.presence} duration={duration} /> : <p className="text-2xs text-ink-subtle">Presence appears with the scorecard.</p>}
        {tr ? (
          <p className="text-2xs text-ink-muted">
            Before this film: <span className="tabular font-mono text-ink">{tr.films}</span> films
            {tr.lead_films ? <> ({tr.lead_films} as lead)</> : null}
            {tr.mean_rating != null && <> · avg <span className="tabular font-mono text-ink">{tr.mean_rating.toFixed(1)}</span>/10</>}
            {tr.hit_rate != null && <> · {Math.round(tr.hit_rate * 100)}% hits</>}
          </p>
        ) : c.person ? (
          <p className="text-2xs text-ink-subtle">No track record on file.</p>
        ) : null}
      </div>
    </article>
  ); // prettier-ignore
}

/** On-screen share per slice of the film; a click plays that slice. One series, so no legend. */
function PresenceStrip({
  movieId,
  name,
  presence,
  duration,
}: {
  movieId: number;
  name: string;
  presence: number[];
  duration: number;
}) {
  const navigate = useNavigate();
  const [hover, setHover] = useState<number | null>(null);
  const n = presence.length;
  const H = 28;
  const slice = duration / n;
  const on = presence.filter((p) => p > 0).length;
  const peak = presence.reduce((b, v, i) => (v > (presence[b] ?? 0) ? i : b), 0);
  const at = (e: { clientX: number; currentTarget: SVGSVGElement }) => {
    const r = e.currentTarget.getBoundingClientRect();
    return Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n)));
  };
  return (
    <div className="relative">
      <svg
        role="img"
        aria-label={`${name} is on screen in ${on} of ${n} slices of the film; most present around ${formatTimecode(peak * slice)}`}
        viewBox={`0 0 ${n} ${H}`}
        preserveAspectRatio="none"
        className="block h-7 w-full cursor-pointer rounded bg-surface-2"
        onPointerMove={(e) => setHover(at(e))}
        onPointerLeave={() => setHover(null)}
        onClick={(e) => void navigate({ to: '/movies/$movieId/screening', params: { movieId: String(movieId) }, search: { t: Math.round(at(e) * slice) } })}
      >
        {presence.map((p, i) =>
          p > 0 ? <rect key={i} x={i + 0.1} width={0.8} y={H - Math.max(2, p * H)} height={Math.max(2, p * H)} className="fill-accent" /> : null,
        )}
        {hover != null && <rect x={hover} width={1} y={0} height={H} className="fill-ink/20" />}
      </svg>
      {hover != null && (
        <span className="tabular pointer-events-none absolute -top-6 rounded bg-surface-3 px-1.5 py-0.5 font-mono text-2xs text-ink shadow-2" style={{ left: `${(hover / n) * 100}%` }}>
          {formatTimecode(hover * slice)} · {Math.round((presence[hover] ?? 0) * 100)}%
        </span>
      )}
      <div className="tabular mt-0.5 flex justify-between font-mono text-[10px] text-ink-subtle" aria-hidden>
        <span>0:00</span>
        <span>{formatTimecode(duration)}</span>
      </div>
    </div>
  ); // prettier-ignore
}
