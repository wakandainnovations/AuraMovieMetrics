import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Flag,
  Minus,
  ThumbsDown,
  ThumbsUp,
} from 'lucide-react';
import { useState, type ReactNode } from 'react';

import {
  Badge,
  Card,
  CardBody,
  DataTable,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  type Column,
} from '@/components/ui';
import type {
  TraitEffect,
  TraitLevel,
  PersonaPeopleBlock,
  PersonaPersonRow,
  PersonaTraits,
  PersonaVersionSummary,
  TraitPostExample,
  TraitPostStats,
  TraitTasteItem,
} from '@/lib/api';

import { fmt, humanize, pct, pts, signed } from './format';
import type { SegmentId } from './search';

/* The persona detail sections. Every number is shown with its count, and every trait that is
 * below the minimum counts says "not enough data" rather than showing a value. */

export function Section({
  title,
  description,
  children,
  id,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  id?: string;
}) {
  const hid = `persona-${id ?? title.toLowerCase().replace(/[^a-z]+/g, '-')}`;
  return (
    <Card>
      <section aria-labelledby={hid}>
        <CardBody className="flex flex-col gap-3">
          <div>
            <h2 id={hid} className="text-base font-semibold text-ink">
              {title}
            </h2>
            {description && <p className="mt-0.5 text-xs text-ink-subtle">{description}</p>}
          </div>
          {children}
        </CardBody>
      </section>
    </Card>
  );
}

const NED = <span className="text-xs text-ink-subtle">not enough data</span>;

function Delta({ v, kind }: { v: number | null | undefined; kind: 'rating' | 'hit' | 'net' }) {
  if (v == null) return <span className="text-ink-subtle">—</span>;
  const Icon = v > 0.005 ? ArrowUpRight : v < -0.005 ? ArrowDownRight : Minus;
  const tone = v > 0.005 ? 'text-ok' : v < -0.005 ? 'text-bad' : 'text-ink-muted';
  return (
    <span className={`tabular inline-flex items-center gap-0.5 ${tone}`}>
      <Icon className="size-3.5" aria-hidden />
      {kind === 'hit' ? pts(v) : signed(v)}
    </span>
  );
}

const eff = (e: TraitEffect | undefined) => (e && e.status === 'ok' ? (e.delta ?? null) : null);
const net = (s: TraitPostStats | undefined) => (s && s.status === 'ok' ? (s.net ?? null) : null);

// ---------------------------------------------------------------------------------------------
export function ProfileSection({ t }: { t: PersonaTraits }) {
  const p = t.profile;
  return (
    <Section
      title="Profile"
      id="profile"
      description={
        p.method === 'llm'
          ? 'Written by the LLM from the computed traits only; each claim cites the traits it rests on.'
          : 'Written from the computed traits (no LLM).'
      }
    >
      <p className="text-sm text-ink">{p.summary}</p>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {(
          [
            ['Rewards', p.loves, ThumbsUp, 'text-ok'],
            ['Punishes', p.punishes, ThumbsDown, 'text-bad'],
          ] as const
        ).map(([label, claims, Icon, tone]) => (
          <div key={label}>
            <h3 className={`mb-1 inline-flex items-center gap-1 text-sm font-medium ${tone}`}>
              <Icon className="size-4" aria-hidden /> {label}
            </h3>
            {claims.length === 0 ? (
              <p className="text-xs text-ink-subtle">Nothing with enough evidence.</p>
            ) : (
              <ul
                className="space-y-2 text-sm text-ink-muted"
                aria-label={`${t.persona.label} ${label.toLowerCase()}`}
              >
                {claims.map((c) => (
                  <li key={c.text}>
                    {c.text}
                    <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">
                      {c.cites.map((k) => (
                        <Badge key={k} size="sm" tone="outline" title="The trait this claim cites">
                          {k}
                        </Badge>
                      ))}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
export function BaseSection({ t }: { t: PersonaTraits }) {
  const r = t.base.rating;
  const h = t.base.hit;
  return (
    <Section
      title="Base rates"
      id="base"
      description="Every like and dislike is measured against these."
    >
      <dl className="grid grid-cols-2 gap-2 text-sm">
        <div className="rounded-lg bg-surface-2 p-2">
          <dt className="text-2xs uppercase tracking-wide text-ink-subtle">Rating (n={r.n})</dt>
          <dd className="tabular text-lg text-ink">
            {r.status === 'ok' ? fmt(r.weighted, 2) : NED}
          </dd>
          {r.status === 'ok' && (
            <dd className="tabular text-2xs text-ink-subtle">
              flat {fmt(r.flat, 2)} · IQR {fmt(r.p25, 1)}–{fmt(r.p75, 1)}
            </dd>
          )}
        </div>
        <div className="rounded-lg bg-surface-2 p-2">
          <dt className="text-2xs uppercase tracking-wide text-ink-subtle">Hit rate (n={h.n})</dt>
          <dd className="tabular text-lg text-ink">{h.status === 'ok' ? pct(h.weighted) : NED}</dd>
          {h.shares && (
            <dd className="tabular text-2xs text-ink-subtle">
              hit {pct(h.shares.hit)} · avg {pct(h.shares.avg)} · flop {pct(h.shares.flop)}
            </dd>
          )}
        </div>
      </dl>
      <p className="text-xs text-ink-muted">{t.base.rationale}</p>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
function TasteList({ items, label }: { items: TraitTasteItem[]; label: string }) {
  if (items.length === 0)
    return <p className="text-xs text-ink-subtle">Nothing clears the minimum counts.</p>;
  return (
    <ol className="space-y-2" aria-label={label}>
      {items.map((x, i) => (
        <li key={x.key} className="text-sm">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-ink">
              <span className="tabular mr-1 text-ink-subtle">{i + 1}.</span>
              {x.label}
            </span>
            <span className="flex items-baseline gap-2 text-xs">
              <Delta v={x.delta} kind={x.target} />
              <span className="tabular text-ink-subtle">n={x.n}</span>
            </span>
          </div>
          <p className="text-xs text-ink-subtle">{x.evidence}</p>
        </li>
      ))}
    </ol>
  );
}

export function LikesSection({ t }: { t: PersonaTraits }) {
  return (
    <Section
      title="Likes and dislikes"
      id="likes"
      description="Ranked by the recency-weighted, shrunk difference from the base. Ratings and box office are separate targets."
    >
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {(['rating', 'hit'] as const).map((tgt) => (
          <div key={tgt} className="space-y-4">
            <h3 className="text-sm font-medium text-ink">
              {tgt === 'rating' ? 'In ratings' : 'At the box office'}
            </h3>
            <div>
              <h4 className="mb-1 inline-flex items-center gap-1 text-xs font-medium text-ok">
                <ThumbsUp className="size-3.5" aria-hidden /> Likes
              </h4>
              <TasteList
                items={t.likes[tgt]}
                label={`Likes ${tgt === 'rating' ? 'in ratings' : 'at the box office'}`}
              />
            </div>
            <div>
              <h4 className="mb-1 inline-flex items-center gap-1 text-xs font-medium text-bad">
                <ThumbsDown className="size-3.5" aria-hidden /> Dislikes
              </h4>
              <TasteList
                items={t.dislikes[tgt]}
                label={`Dislikes ${tgt === 'rating' ? 'in ratings' : 'at the box office'}`}
              />
            </div>
          </div>
        ))}
      </div>
    </Section>
  );
}

export function RatingVsHitSection({ t }: { t: PersonaTraits }) {
  return (
    <Section
      title="Rating vs box office"
      id="rating-vs-hit"
      description="Where what this audience rates well and what it turns into hits disagree."
    >
      {t.rating_vs_hit.length === 0 ? (
        <p className="text-xs text-ink-subtle">No trait where ratings and hits clearly disagree.</p>
      ) : (
        <ul className="space-y-1 text-sm text-ink-muted" aria-label="Rating and hit disagreements">
          {t.rating_vs_hit.map((d) => (
            <li key={d.key}>
              <AlertTriangle className="mr-1 inline size-3.5 text-warn" aria-hidden />
              {d.text}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
const PEOPLE_TABS = [
  ['heroes', 'Heroes'],
  ['directors', 'Directors'],
  ['music_directors', 'Music directors'],
  ['supporting', 'Supporting cast'],
] as const;

function trendText(r: PersonaPersonRow) {
  const a = r.trend.net_last_12m;
  const b = r.trend.net_earlier;
  if (a == null || b == null) return null;
  return a - b;
}

function peopleColumns(kind: string): Column<PersonaPersonRow>[] {
  const cols: Column<PersonaPersonRow>[] = [
    {
      id: 'name',
      header: 'Name',
      width: 'minmax(140px, 2fr)',
      sortValue: (r) => r.name,
      cell: (r) => (
        <span className="flex flex-col">
          <span className="text-ink" title={r.rationale ?? undefined}>
            {r.name}
          </span>
          {r.flags && r.flags.length > 0 && (
            <span className="text-2xs text-ink-subtle">{r.flags.map(humanize).join(' · ')}</span>
          )}
        </span>
      ),
    },
    {
      id: 'films',
      header: 'Films',
      align: 'right',
      width: '56px',
      sortValue: (r) => r.films,
      cell: (r) => <span className="tabular">{r.films}</span>,
    },
    {
      id: 'rating',
      header: 'Rating',
      align: 'right',
      width: '76px',
      sortValue: (r) => r.mean_rating,
      cell: (r) => <span className="tabular">{fmt(r.mean_rating, 2)}</span>,
    },
    {
      id: 'hit',
      header: 'Hit rate',
      align: 'right',
      width: '72px',
      sortValue: (r) => r.hit_rate,
      cell: (r) => <span className="tabular">{pct(r.hit_rate)}</span>,
    },
    {
      id: 'posts',
      header: 'Posts ↑↓/n',
      align: 'right',
      width: '96px',
      sortValue: (r) => r.opinion_posts,
      cell: (r) => (
        <span className="tabular">
          {r.positive}↑ {r.negative}↓ / {r.opinion_posts}
        </span>
      ),
    },
    {
      id: 'net',
      header: 'Net',
      align: 'right',
      width: '96px',
      sortValue: (r) => r.net_sentiment,
      cell: (r) => <Delta v={r.sentiment.status === 'ok' ? r.net_sentiment : null} kind="net" />,
    },
    {
      id: 'fandom',
      header: 'Fandom',
      align: 'right',
      width: '76px',
      sortValue: (r) => r.fandom_posts,
      cell: (r) => <span className="tabular">{r.fandom_posts}</span>,
    },
  ];
  if (kind === 'heroes') {
    cols.push({
      id: 'rival',
      header: (
        <abbr title="Negative posts about this hero by fans of another hero (kept out of net sentiment)">
          Rival-fan neg.
        </abbr>
      ),
      align: 'right',
      width: '92px',
      sortValue: (r) => r.rival_fan_negativity,
      cell: (r) => (
        <span
          className="tabular"
          title={
            Object.entries(r.rival_fandoms)
              .map(([h, n]) => `${n} from ${h} fans`)
              .join(', ') || undefined
          }
        >
          {r.rival_fan_negativity}
        </span>
      ),
    });
  }
  cols.push(
    {
      id: 'trend',
      header: 'Trend (12m)',
      align: 'right',
      width: '76px',
      sortValue: (r) => trendText(r),
      cell: (r) => <Delta v={trendText(r)} kind="net" />,
    },
    {
      id: 'support',
      header: 'Support',
      align: 'right',
      width: '80px',
      sortValue: (r) => r.support,
      cell: (r) => (r.status === 'ok' ? <Delta v={r.support} kind="net" /> : NED),
    },
  );
  return cols;
}

type PeopleTab = { id: string; label: string; kind: string; block: PersonaPeopleBlock };

/** Heroes and heroines get a table each where the cast data says who is who. */
function peopleTabs(t: PersonaTraits): PeopleTab[] {
  return PEOPLE_TABS.flatMap(([k, label]): PeopleTab[] => {
    const block = t.people[k];
    const women = new Set(block.rows.filter((r) => r.gender === 'female').map((r) => r.key));
    if (k !== 'heroes' || women.size === 0) return [{ id: k, label, kind: k, block }];
    const pick = (female: boolean) => ({
      ...block,
      rows: block.rows.filter((r) => women.has(r.key) === female),
      top: block.top.filter((r) => women.has(r.key) === female),
    });
    return [
      { id: 'heroes', label: 'Heroes', kind: k, block: pick(false) },
      { id: 'heroines', label: 'Heroines', kind: k, block: pick(true) },
    ];
  });
}

export function PeopleSection({ t }: { t: PersonaTraits }) {
  const tabs = peopleTabs(t);
  return (
    <Section
      title="People"
      id="people"
      description="Support combines the rating and hit effect of their films with genuine opinion-post sentiment. Fan posts and rival-fan negativity are counted apart, never as dislike."
    >
      <Tabs defaultValue="heroes">
        <TabsList aria-label="People tables">
          {tabs.map(({ id, label, block }) => (
            <TabsTrigger key={id} value={id}>
              {label} <span className="tabular text-2xs text-ink-subtle">{block.rows.length}</span>
            </TabsTrigger>
          ))}
        </TabsList>
        {tabs.map(({ id, label, kind, block: b }) => {
          return (
            <TabsContent key={id} value={id}>
              {b.top.length > 0 && (
                <p className="mb-2 text-xs text-ink-muted">
                  Top supported: {b.top.map((x) => `${x.name} (${signed(x.support)})`).join(', ')}{' '}
                  <span className="text-ink-subtle">· {b.top_rule}</span>
                </p>
              )}
              <DataTable
                label={label}
                rows={b.rows}
                columns={peopleColumns(kind)}
                rowKey={(r) => r.key}
                initialSort={{ id: 'support', dir: 'desc' }}
                height={Math.min(420, 52 * (b.rows.length + 1) + 8)}
                empty={
                  <p className="p-4 text-sm text-ink-subtle">No one with enough films or posts.</p>
                }
              />
            </TabsContent>
          );
        })}
      </Tabs>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
export function GenresSection({ t }: { t: PersonaTraits }) {
  const cols: Column<PersonaTraits['genres'][number]>[] = [
    {
      id: 'genre',
      header: 'Genre',
      width: 'minmax(120px, 1.5fr)',
      sortValue: (g) => g.genre,
      cell: (g) => (
        <span className="text-ink" title={g.rationale}>
          {g.genre}
        </span>
      ),
    },
    {
      id: 'films',
      header: 'Films',
      align: 'right',
      width: '64px',
      sortValue: (g) => g.films,
      cell: (g) => <span className="tabular">{g.films}</span>,
    },
    {
      id: 'share',
      header: 'Share',
      align: 'right',
      width: '64px',
      sortValue: (g) => g.volume.share,
      cell: (g) => <span className="tabular">{pct(g.volume.share)}</span>,
    },
    {
      id: 'volume',
      header: 'Last 12m / earlier',
      align: 'right',
      width: '120px',
      sortValue: (g) => g.volume.last_12m,
      cell: (g) => (
        <span className="tabular">
          {g.volume.last_12m} / {g.volume.earlier}
        </span>
      ),
    },
    {
      id: 'rating',
      header: 'Rating',
      align: 'right',
      width: '88px',
      sortValue: (g) => eff(g.rating),
      cell: (g) => (eff(g.rating) == null ? NED : <Delta v={eff(g.rating)} kind="rating" />),
    },
    {
      id: 'hit',
      header: 'Hit rate',
      align: 'right',
      width: '88px',
      sortValue: (g) => eff(g.hit),
      cell: (g) => (eff(g.hit) == null ? NED : <Delta v={eff(g.hit)} kind="hit" />),
    },
    {
      id: 'posts',
      header: 'Posts (net)',
      align: 'right',
      width: '104px',
      sortValue: (g) => g.posts.posts,
      cell: (g) => (
        <span className="tabular">
          {g.posts.posts} <Delta v={net(g.posts)} kind="net" />
        </span>
      ),
    },
  ];
  return (
    <Section
      title="Genres"
      id="genres"
      description="Rating and hit effects (shrunk towards the base), release volume and its trend, and post sentiment per genre."
    >
      <DataTable
        label="Genres"
        rows={t.genres}
        columns={cols}
        rowKey={(g) => g.key}
        initialSort={{ id: 'films', dir: 'desc' }}
        height={Math.min(420, 52 * (t.genres.length + 1) + 8)}
      />
      {t.genre_pairs.length > 0 && (
        <p className="text-xs text-ink-muted">
          Genre blends:{' '}
          {t.genre_pairs
            .map(
              (g) =>
                `${g.label} (${eff(g.rating) == null ? 'n/a' : signed(eff(g.rating))}, ${g.films} films)`,
            )
            .join(' · ')}
        </p>
      )}
    </Section>
  );
}

function LevelTable({ levels, label }: { levels: TraitLevel[]; label: string }) {
  return (
    <table className="w-full text-sm">
      <caption className="sr-only">{label}</caption>
      <thead>
        <tr className="text-left text-2xs uppercase tracking-wide text-ink-subtle">
          <th scope="col" className="py-1 font-medium">
            {label}
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Films
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Rating
          </th>
          <th scope="col" className="py-1 text-right font-medium">
            Hit rate
          </th>
        </tr>
      </thead>
      <tbody>
        {levels.map((l) => (
          <tr key={l.key} className="border-t border-border" title={l.rationale}>
            <th scope="row" className="py-1 text-left font-normal text-ink">
              {humanize(l.level)}
            </th>
            <td className="tabular py-1 text-right">{l.films}</td>
            <td className="py-1 text-right">
              {eff(l.rating) == null ? NED : <Delta v={eff(l.rating)} kind="rating" />}
            </td>
            <td className="py-1 text-right">
              {eff(l.hit) == null ? NED : <Delta v={eff(l.hit)} kind="hit" />}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function FormatSection({ t }: { t: PersonaTraits }) {
  const blocks = Object.entries(t.format);
  return (
    <Section
      title="Format and release"
      id="format"
      description="Runtime, songs, certificate, remakes, festival timing and release clashes."
    >
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {blocks.map(([k, b]) => (
          <LevelTable key={k} levels={b.levels} label={b.label} />
        ))}
        <div>
          <LevelTable levels={t.release_context.levels} label="Release clash" />
          <p className="mt-1 text-2xs text-ink-subtle">Clash: {t.release_context.definition}</p>
          {t.release_context.films.length > 0 && (
            <details className="mt-1 text-xs text-ink-muted">
              <summary className="cursor-pointer rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg">
                {t.release_context.films.length} films released against a big film
              </summary>
              <ul className="mt-1 space-y-0.5">
                {t.release_context.films.map((f) => (
                  <li key={f.film}>
                    {f.film} ({f.release}) vs {f.with.join(', ')} · rating {fmt(f.rating, 1)} ·{' '}
                    {f.hit_label ?? 'no label'}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
export function CrossLanguageSection({ t }: { t: PersonaTraits }) {
  const c = t.cross_language;
  return (
    <Section
      title="Cross-language taste"
      id="cross"
      description="What posts from this audience's regions say about films in other languages, and dubbed releases."
    >
      {c.languages.length === 0 ? (
        <p className="text-xs text-ink-subtle">No cross-language posts.</p>
      ) : (
        <ul className="space-y-2 text-sm" aria-label="Other languages">
          {c.languages.map((l) => (
            <li key={l.key}>
              <div className="flex items-baseline justify-between">
                <span className="text-ink">{humanize(l.language)}</span>
                <span className="text-xs">
                  {l.status === 'ok' ? <Delta v={l.net} kind="net" /> : NED}{' '}
                  <span className="tabular text-ink-subtle">n={l.posts}</span>
                </span>
              </div>
              <p className="text-xs text-ink-subtle">
                {l.rationale} Most talked about:{' '}
                {l.top_films.map((f) => `${f.film} (${f.posts})`).join(', ')}
              </p>
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-ink-muted">
        Dubbed releases: {c.dubbed_summary.n}
        {c.dubbed_summary.n > 0 &&
          ` · mean rating ${fmt(c.dubbed_summary.mean_rating, 2)} vs ${fmt(c.dubbed_summary.base, 2)} · hits ${pct(c.dubbed_summary.hit_share)}`}
      </p>
    </Section>
  );
}

function Examples({ items, label }: { items: TraitPostExample[]; label: string }) {
  if (items.length === 0) return null;
  return (
    <details className="text-xs text-ink-muted">
      <summary className="cursor-pointer rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg">
        {items.length} example{items.length === 1 ? '' : 's'}
      </summary>
      <ul className="mt-1 space-y-1" aria-label={label}>
        {items.map((e) => (
          <li key={e.uid} className="rounded-lg bg-surface-2 px-2 py-1">
            <q className="text-ink">{e.text}</q>
            <span className="block text-2xs text-ink-subtle">
              {e.platform} · {e.at ?? 'undated'} · {e.label ?? 'unlabelled'}
              {e.author_fan_of &&
                e.author_fan_of.length > 0 &&
                ` · author posts as a fan of ${e.author_fan_of.join(', ')}`}
              {e.permalink && (
                <>
                  {' · '}
                  <a
                    href={e.permalink}
                    target="_blank"
                    rel="noreferrer"
                    className="underline hover:text-ink"
                  >
                    open
                  </a>
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}

const NEUTRAL = { tone: 'neutral', text: 'neutral' } as const;
const VERDICT: Record<string, { tone: 'ok' | 'bad' | 'neutral' | 'outline'; text: string }> = {
  rewards: { tone: 'ok', text: 'rewards' },
  punishes: { tone: 'bad', text: 'punishes' },
  neutral: { tone: 'neutral', text: 'neutral' },
  not_enough_data: { tone: 'outline', text: 'not enough data' },
};

export function ThemesSection({ t }: { t: PersonaTraits }) {
  return (
    <Section
      title="Sensitive themes"
      id="themes"
      description="What this audience reacts to, from the posts' own words, not what it is. Every verdict carries its post count and examples."
    >
      <ul className="space-y-3" aria-label="Themes">
        {t.themes.map((th) => {
          const v = VERDICT[th.verdict] ?? NEUTRAL;
          return (
            <li key={th.key} className="text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-ink">{th.label}</span>
                <span className="flex items-baseline gap-2 text-xs">
                  <Badge size="sm" tone={v.tone}>
                    {v.text}
                  </Badge>
                  {th.status === 'ok' && <Delta v={th.net} kind="net" />}
                  <span className="tabular text-ink-subtle">n={th.posts}</span>
                </span>
              </div>
              <p className="text-xs text-ink-subtle">{th.rationale}</p>
              <Examples items={th.examples} label={`${th.label} examples`} />
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

export function EmotionsSection({ t }: { t: PersonaTraits }) {
  return (
    <Section
      title="Emotions and aspects"
      id="emotions"
      description="Emotions in genuine posts, topic mix, and the liked / disliked aspects from film_audience_feedback."
    >
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Emotions</h3>
          <ul className="space-y-1 text-xs" aria-label="Emotions">
            {t.emotions.map((e) => (
              <li key={e.key} className="flex justify-between gap-2" title={e.rationale}>
                <span className="text-ink-muted">{humanize(e.emotion)}</span>
                <span className="tabular">
                  {pct(e.share)} · <Delta v={net(e)} kind="net" />
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Topics</h3>
          <ul className="space-y-1 text-xs" aria-label="Topics">
            {t.aspects.topics.map((a) => (
              <li key={a.key} className="flex justify-between gap-2">
                <span className="text-ink-muted">{humanize(a.topic)}</span>
                <span className="tabular">
                  {pct(a.share)} · <Delta v={net(a)} kind="net" />
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Aspects</h3>
          {t.aspects.feedback.length === 0 ? (
            <p className="text-xs text-ink-subtle">No audience feedback rows.</p>
          ) : (
            <ul className="space-y-1 text-xs" aria-label="Aspects">
              {t.aspects.feedback.map((a) => (
                <li key={a.key} className="flex justify-between gap-2">
                  <span className="text-ink-muted">{humanize(a.aspect)}</span>
                  <span className="tabular">
                    {a.liked}↑ {a.disliked}↓ · {a.films} film{a.films === 1 ? '' : 's'}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
export function SegmentSection({
  t,
  segment,
}: {
  t: PersonaTraits;
  segment: Exclude<SegmentId, 'all'> | SegmentId;
}) {
  const s = t.segments[segment];
  if (!s) return <Section title="Sub-audience">{NED}</Section>;
  const list = <T extends TraitPostStats & { key: string }>(
    rows: T[],
    name: (r: T) => string,
    label: string,
  ) =>
    rows.length === 0 ? (
      <p className="text-xs text-ink-subtle">Nothing with enough posts.</p>
    ) : (
      <ul className="space-y-1 text-xs" aria-label={label}>
        {rows.map((r) => (
          <li key={r.key} className="flex justify-between gap-2">
            <span className="text-ink-muted">{name(r)}</span>
            <span className="tabular">
              {r.status === 'ok' ? <Delta v={r.net} kind="net" /> : NED}{' '}
              <span className="text-ink-subtle">n={r.posts}</span>
            </span>
          </li>
        ))}
      </ul>
    );
  return (
    <Section title={`${s.label} sub-audience`} id="segment" description={s.description}>
      <p className="text-sm text-ink-muted">
        {fmt(s.posts)} genuine opinion posts · net {s.status === 'ok' ? signed(s.net) : 'n/a'}{' '}
        (persona {signed(t.base.sentiment.weighted)}){s.rationale ? ` · ${s.rationale}` : ''}
      </p>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Genres</h3>
          {list(s.genres, (r) => r.genre, `${s.label} genres`)}
        </div>
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Heroes</h3>
          {list(
            s.heroes
              .filter((h) => h.opinion_posts > 0)
              .map((h) => ({
                ...h.sentiment,
                key: h.key,
                name: h.name,
                posts: h.opinion_posts,
                net: h.net_sentiment,
              })),
            (r) => r.name,
            `${s.label} heroes`,
          )}
        </div>
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Themes</h3>
          {list(s.themes, (r) => r.label, `${s.label} themes`)}
        </div>
        <div>
          <h3 className="mb-1 text-sm font-medium text-ink">Emotions</h3>
          {list(s.emotions, (r) => humanize(r.emotion), `${s.label} emotions`)}
        </div>
      </div>
      <p className="text-2xs text-ink-subtle">
        Film-side rating and hit traits are shared by the whole persona; sub-audiences are told
        apart by their posts.
      </p>
    </Section>
  );
}

export function SplitsSection({ t }: { t: PersonaTraits }) {
  const [showAgree, setShowAgree] = useState(false);
  const rows = showAgree ? t.segment_agreements : t.segment_splits;
  return (
    <Section
      title="Where they split"
      id="splits"
      description="Traits where sub-audiences' net sentiment differs most."
    >
      <div className="flex gap-2 text-xs" role="group" aria-label="Show splits or agreements">
        <button
          type="button"
          aria-pressed={!showAgree}
          onClick={() => setShowAgree(false)}
          className={`rounded px-2 py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg ${!showAgree ? 'bg-surface-3 text-ink' : 'text-ink-muted'}`}
        >
          Splits ({t.segment_splits.length})
        </button>
        <button
          type="button"
          aria-pressed={showAgree}
          onClick={() => setShowAgree(true)}
          className={`rounded px-2 py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg ${showAgree ? 'bg-surface-3 text-ink' : 'text-ink-muted'}`}
        >
          Agreements ({t.segment_agreements.length})
        </button>
      </div>
      {rows.length === 0 ? (
        <p className="text-xs text-ink-subtle">
          None with enough posts in two or more sub-audiences.
        </p>
      ) : (
        <ul
          className="space-y-2 text-xs text-ink-muted"
          aria-label={showAgree ? 'Agreements' : 'Splits'}
        >
          {rows.slice(0, 8).map((s) => (
            <li key={s.key}>
              <span className="text-ink">{s.text}</span>
              <span className="tabular block text-2xs text-ink-subtle">
                {Object.entries(s.segments)
                  .map(([k, v]) => `${humanize(k)} ${signed(v.net)} (n=${v.n})`)
                  .join(' · ')}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

// ---------------------------------------------------------------------------------------------
export function ChangesSection({ version }: { version: PersonaVersionSummary }) {
  const d = version.diff;
  return (
    <Section
      title="Changed this month"
      id="changes"
      description={d?.from_version ? `Since version ${d.from_version}` : undefined}
    >
      {!d || d.items.length === 0 ? (
        <p className="text-xs text-ink-subtle">
          {d?.summary === 'First version.'
            ? 'First version: nothing to compare yet.'
            : 'No changes above the thresholds.'}
        </p>
      ) : (
        <ul
          className="space-y-1 text-xs text-ink-muted"
          aria-label="Changes since the previous version"
        >
          {d.items.slice(0, 12).map((i) => (
            <li key={`${i.key}:${i.target ?? ''}:${i.text}`}>{i.text}</li>
          ))}
        </ul>
      )}
    </Section>
  );
}

export function FlagsSection({ t }: { t: PersonaTraits }) {
  const f = t.flags;
  return (
    <Section
      title="Fan wars and bombing"
      id="flags"
      description="Posts and ratings kept out of the traits (or down-weighted), with the evidence."
    >
      <div className="space-y-3 text-sm">
        <div>
          <h3 className="inline-flex items-center gap-1 font-medium text-ink">
            <Flag className="size-3.5 text-warn" aria-hidden /> Rival-fan negativity{' '}
            <span className="tabular text-ink-subtle">({f.rival_fan.posts})</span>
          </h3>
          <p className="text-2xs text-ink-subtle">{f.rival_fan.rule}</p>
          <ul className="mt-1 space-y-1" aria-label="Rival-fan negativity by hero">
            {f.rival_fan.by_hero.map((h) => (
              <li key={h.hero} className="text-xs text-ink-muted">
                {h.hero}
                {h.kind === 'film' ? ' (film)' : ''}: {h.posts} posts (
                {Object.entries(h.rival_fandoms)
                  .map(([k, n]) => `${n} from ${k} fans`)
                  .join(', ')}
                )
                <Examples items={h.examples} label={`Rival-fan posts about ${h.hero}`} />
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="inline-flex items-center gap-1 font-medium text-ink">
            <Flag className="size-3.5 text-warn" aria-hidden /> Coordinated bursts{' '}
            <span className="tabular text-ink-subtle">
              ({f.bursts.clusters} clusters, {f.bursts.posts} posts)
            </span>
          </h3>
          <p className="text-2xs text-ink-subtle">{f.bursts.rule}</p>
          <ul className="mt-1 space-y-1" aria-label="Coordinated bursts">
            {f.bursts.items.map((b) => (
              <li key={`${b.target}:${b.from}`} className="text-xs text-ink-muted">
                {b.target}: {b.posts} {b.direction} posts by {b.authors} authors, {b.from} → {b.to}{' '}
                ({pct(b.low_history_share)} low-history)
                <Examples items={b.examples} label={`Burst posts about ${b.target}`} />
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h3 className="inline-flex items-center gap-1 font-medium text-ink">
            <Flag className="size-3.5 text-warn" aria-hidden /> Rating-side bombing{' '}
            <span className="tabular text-ink-subtle">({f.rating_bombing.films.length})</span>
          </h3>
          <p className="text-2xs text-ink-subtle">{f.rating_bombing.rule}</p>
          <ul className="mt-1 space-y-1" aria-label="Rating-bombed films">
            {f.rating_bombing.films.map((b) => (
              <li key={b.film} className="text-xs text-ink-muted">
                {b.film}: rated {fmt(b.rating_10, 1)}, expected {fmt(b.expected, 1)} (
                {signed(b.residual)}); vote band {fmt(b.vote_band)} vs{' '}
                {fmt(b.median_band_for_budget)} typical · weight {b.weight}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Section>
  );
}

export function CoverageSection({ t }: { t: PersonaTraits }) {
  const c = t.coverage;
  const rows: [string, ReactNode][] = [
    ['Films in window', fmt(c.films)],
    ['Rated films', fmt(c.rated_films)],
    ['Hit-labelled films', fmt(c.hit_labelled_films)],
    ['Candidate posts', fmt(c.candidate_posts)],
    ['Genuine opinion posts', fmt(c.genuine_opinion_posts)],
    ['Fan posts (fandom strength)', fmt(c.fan_posts)],
    [
      'Films with posts',
      `${fmt(c.films_with_posts)}${c.share_films_with_posts != null ? ` (${pct(c.share_films_with_posts)})` : ''}`,
    ],
    ['Fan-war drops', fmt(c.fan_war_dropped)],
    ['Burst drops', fmt(c.burst_dropped)],
    ['Excluded (promo, press…)', fmt(c.excluded)],
    ['Invalid (dropped)', fmt(c.dropped_invalid)],
  ];
  return (
    <Section title="Coverage" id="coverage" description={c.note}>
      <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 text-xs">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-ink-muted">{k}</dt>
            <dd className="tabular text-right text-ink">{v}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-ink-muted">
        Posts per sub-audience:{' '}
        {Object.entries(c.posts_per_segment)
          .map(([k, n]) => `${humanize(k)} ${fmt(n)}`)
          .join(' · ')}
      </p>
      {Object.keys(c.language_weights).length > 1 && (
        <p className="text-xs text-ink-muted">
          Language weights:{' '}
          {Object.entries(c.language_weights)
            .map(([k, w]) => `${humanize(k)} ${pct(w)}`)
            .join(' · ')}
        </p>
      )}
      {c.text_signals && (
        <p className="text-xs text-ink-muted">
          Text signals (names, themes, sub-audience cues): {fmt(c.text_signals.with_text)} posts
          with text, {fmt(c.text_signals.from_capture)} from captures after the source deleted the
          text, {fmt(c.text_signals.text_lost_uncaptured)} deleted before any capture (labels only).
        </p>
      )}
      {c.unresolved_aliases && c.unresolved_aliases.length > 0 && (
        <p className="text-2xs text-ink-subtle">
          Aliases with no film in the window: {c.unresolved_aliases.join(', ')}
        </p>
      )}
    </Section>
  );
}
