import { Bell, Download, Film, Inbox, Play, Plus, Settings2, Trash2 } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Avatar,
  Badge,
  Button,
  Card,
  CardBody,
  CardDescription,
  CardHeader,
  CardTitle,
  DataTable,
  Dialog,
  DialogClose,
  DialogContent,
  DialogTrigger,
  EmotionChip,
  EmptyState,
  Field,
  IconButton,
  Input,
  Kbd,
  MOD,
  Meter,
  Popover,
  PopoverContent,
  PopoverTrigger,
  ScoreRing,
  Select,
  Sheet,
  SheetContent,
  SheetTrigger,
  Skeleton,
  Sparkline,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Timecode,
  toast,
  Tooltip,
  type Column,
} from '@/components/ui';
import { EMOTION_FAMILIES, EMOTION_STACK_ORDER, nuanceShade, type Theme } from '@/design/emotions';
import { COLOR_TOKENS, MOTION, SURFACE_TOKENS, TEXT_TOKENS, Z_LAYERS } from '@/design/tokens';
import { contrast } from '@/lib/color';
import { ThemeScope, useTheme } from '@/lib/theme';

type Mode = 'both' | Theme;

const SECTIONS = [
  ['tokens', 'Color tokens'],
  ['emotions', 'Emotion palette'],
  ['type', 'Typography'],
  ['buttons', 'Buttons'],
  ['inputs', 'Inputs & Select'],
  ['overlays', 'Tabs & overlays'],
  ['feedback', 'Badges & toasts'],
  ['data', 'Data display'],
  ['people', 'Avatar & timecode'],
  ['states', 'Skeleton & empty'],
  ['table', 'DataTable'],
  ['motion', 'Motion & layers'],
] as const;

/** Storybook-like gallery of the design system (route /dev/ui). */
export function DevUiPage() {
  const [mode, setMode] = useState<Mode>('both');
  return (
    <Page wide>
      <PageHeader
        eyebrow="Design system"
        title="Screening Room components"
        description="Every token and component, rendered in both themes. Source of truth: src/design and src/components/ui; documented in docs/DESIGN.md."
        actions={
          <Select
            label="Theme preview"
            value={mode}
            onValueChange={setMode}
            options={[
              { value: 'both', label: 'Dark + Light' },
              { value: 'dark', label: 'Dark only' },
              { value: 'light', label: 'Light only' },
            ]}
            className="w-44"
          />
        }
      />
      <nav aria-label="Gallery sections" className="mt-6 flex flex-wrap gap-2">
        {SECTIONS.map(([id, label]) => (
          <a
            key={id}
            href={`#${id}`}
            className="rounded-full bg-surface-2 px-3 py-1 text-xs text-ink-muted transition-colors duration-fast hover:bg-surface-3 hover:text-ink"
          >
            {label}
          </a>
        ))}
      </nav>
      <div className="mt-8 space-y-12">
        <Section id="tokens" title="Color tokens" mode={mode}>
          <TokenSwatches />
        </Section>
        <Section id="emotions" title="Emotion palette" mode={mode}>
          <EmotionPalette />
        </Section>
        <Section id="type" title="Typography" mode={mode}>
          <TypeScale />
        </Section>
        <Section id="buttons" title="Buttons" mode={mode}>
          <Buttons />
        </Section>
        <Section id="inputs" title="Inputs & Select" mode={mode}>
          <Inputs />
        </Section>
        <Section
          id="overlays"
          title="Tabs, tooltip, popover, dialog, sheet"
          mode={mode}
          note="Portaled overlays (tooltip, popover, dialog, sheet) follow the app theme; toggle it in the top bar."
        >
          <Overlays />
        </Section>
        <Section id="feedback" title="Badges, chips & toasts" mode={mode}>
          <Feedback />
        </Section>
        <Section id="data" title="ScoreRing, Sparkline, Meter, Card" mode={mode}>
          <DataDisplay />
        </Section>
        <Section id="people" title="Avatar, Timecode, Kbd" mode={mode}>
          <People />
        </Section>
        <Section id="states" title="Skeleton & EmptyState" mode={mode}>
          <States />
        </Section>
        <Section id="table" title="DataTable (1,000 rows, sortable, virtualized)" mode={mode}>
          <TableDemo />
        </Section>
        <Section id="motion" title="Motion & z-layers" mode={mode}>
          <MotionDemo />
        </Section>
      </div>
    </Page>
  );
}

function Section({
  id,
  title,
  mode,
  note,
  children,
}: {
  id: string;
  title: string;
  mode: Mode;
  note?: string;
  children: ReactNode;
}) {
  const themes: Theme[] = mode === 'both' ? ['dark', 'light'] : [mode];
  return (
    <section id={id} aria-labelledby={`${id}-h`} className="scroll-mt-24">
      <h2 id={`${id}-h`} className="mb-1 font-display text-xl font-semibold">
        {title}
      </h2>
      {note && <p className="mb-3 text-xs text-ink-subtle">{note}</p>}
      <div className={mode === 'both' ? 'grid gap-4 2xl:grid-cols-2' : ''}>
        {themes.map((t) => (
          <ThemeScope key={t} theme={t} className="rounded-2xl p-5 ring-1 ring-border">
            <p className="mb-4 text-2xs font-medium uppercase tracking-[0.18em] text-ink-subtle">
              {t} theme
            </p>
            {children}
          </ThemeScope>
        ))}
      </div>
    </section>
  );
}

function Row({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3 py-2">
      {label && <span className="w-28 shrink-0 text-xs text-ink-subtle">{label}</span>}
      {children}
    </div>
  );
}

function TokenSwatches() {
  const theme = useTheme();
  const t = COLOR_TOKENS[theme];
  const worst = (hex: string) => Math.min(...SURFACE_TOKENS.map((s) => contrast(hex, t[s])));
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-4 gap-2">
        {SURFACE_TOKENS.map((s) => (
          <div
            key={s}
            className="rounded-lg p-3 text-xs ring-1 ring-border"
            style={{ background: t[s] }}
          >
            <p className="font-medium">{s}</p>
            <p className="tabular font-mono text-ink-subtle">{t[s]}</p>
          </div>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {TEXT_TOKENS.map((k) => (
          <div
            key={k}
            className="flex items-center gap-2 rounded-lg bg-surface-1 p-2 text-xs ring-1 ring-border"
          >
            <span className="size-6 shrink-0 rounded" style={{ background: t[k] }} />
            <div className="min-w-0">
              <p className="font-medium" style={{ color: t[k] }}>
                {k}
              </p>
              <p className="tabular font-mono text-ink-subtle">≥ {worst(t[k]).toFixed(1)}:1</p>
            </div>
          </div>
        ))}
        {(['accent', 'border', 'border-strong'] as const).map((k) => (
          <div
            key={k}
            className="flex items-center gap-2 rounded-lg bg-surface-1 p-2 text-xs ring-1 ring-border"
          >
            <span className="size-6 shrink-0 rounded" style={{ background: t[k] }} />
            <div>
              <p className="font-medium">{k}</p>
              <p className="tabular font-mono text-ink-subtle">{t[k]}</p>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function EmotionPalette() {
  const theme = useTheme();
  const surfaces = SURFACE_TOKENS.map((s) => COLOR_TOKENS[theme][s]);
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {EMOTION_FAMILIES.map((f) => {
          const c = f.color[theme];
          const min = Math.min(...surfaces.map((s) => contrast(c, s)));
          return (
            <div key={f.id} className="rounded-xl bg-surface-1 p-3 ring-1 ring-border">
              <EmotionChip family={f.id} intensity={72} />
              <p className="tabular mt-2 font-mono text-2xs text-ink-subtle">
                {c} · ≥ {min.toFixed(1)}:1 on every surface
              </p>
              <div
                className="mt-2 flex gap-[2px]"
                aria-label={`${f.label} nuance shades`}
                role="img"
              >
                {f.nuances.map((n) => (
                  <Tooltip key={n} content={n.replace(/_/g, ' ')}>
                    <span
                      className="h-4 flex-1 first:rounded-l last:rounded-r"
                      style={{ background: nuanceShade(n, theme) }}
                    />
                  </Tooltip>
                ))}
              </div>
            </div>
          );
        })}
      </div>
      <div>
        <p className="mb-1.5 text-xs text-ink-subtle">
          Fixed stack order (stream graph, stacked bars): adjacent pairs validated under
          protan/deutan simulation.
        </p>
        <div className="flex h-8 gap-[2px] overflow-hidden rounded-lg">
          {EMOTION_STACK_ORDER.map((id) => (
            <span
              key={id}
              className="flex-1"
              style={{ background: `rgb(var(--emo-${id}))` }}
              title={id}
            />
          ))}
        </div>
      </div>
      <Row label="Nuance chips">
        <EmotionChip family="heroism" nuance="goosebumps" intensity={94} />
        <EmotionChip family="sadness" nuance="heartbreak" intensity={61} />
        <EmotionChip family="fear" nuance="dread" intensity={38} size="sm" />
        <EmotionChip family="boredom" nuance="restlessness" intensity={22} size="sm" hideValue />
        <EmotionChip family="love" nuance="longing" />
      </Row>
    </div>
  );
}

function TypeScale() {
  return (
    <div className="space-y-3">
      <p className="font-display text-4xl font-semibold tracking-tight">Kaala Samudram</p>
      <p className="font-display text-2xl font-semibold">Display serif: Fraunces, for titles</p>
      <p className="text-lg font-semibold">Inter: UI headings, 18/600</p>
      <p className="text-sm text-ink">
        Inter body 14/400. The virtual audience leaned in at the interval block.
      </p>
      <p className="text-sm text-ink-muted">Muted secondary text for descriptions and metadata.</p>
      <p className="text-xs text-ink-subtle">Subtle 12px captions, still AA on every surface.</p>
      <p className="tabular font-mono text-sm">
        JetBrains Mono, tabular: 01:42:07:12 · 86.4 · 1,204
      </p>
    </div>
  );
}

function Buttons() {
  const [loading, setLoading] = useState(false);
  return (
    <div>
      <Row label="Variants">
        <Button variant="primary">
          <Play aria-hidden /> Primary
        </Button>
        <Button>Secondary</Button>
        <Button variant="outline">Outline</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="danger">
          <Trash2 aria-hidden /> Danger
        </Button>
        <Button variant="link">Link</Button>
      </Row>
      <Row label="Sizes & states">
        <Button size="sm" variant="primary">
          Small
        </Button>
        <Button size="lg" variant="primary">
          Large
        </Button>
        <Button disabled>Disabled</Button>
        <Button
          variant="primary"
          loading={loading}
          onClick={() => {
            setLoading(true);
            window.setTimeout(() => setLoading(false), 1500);
          }}
        >
          {loading ? 'Saving…' : 'Click to load'}
        </Button>
      </Row>
      <Row label="IconButton">
        <IconButton label="Notifications">
          <Bell />
        </IconButton>
        <IconButton label="Settings" variant="secondary" shortcut={<Kbd>,</Kbd>}>
          <Settings2 />
        </IconButton>
        <IconButton label="Add" variant="primary">
          <Plus />
        </IconButton>
        <IconButton label="Download" size="sm">
          <Download />
        </IconButton>
      </Row>
    </div>
  );
}

function Inputs() {
  const [profile, setProfile] = useState<'fast' | 'standard' | 'deep'>('standard');
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
      <Field id="g-path" label="Movie file" hint="Absolute path on this machine">
        <Input
          id="g-path"
          placeholder="/Volumes/Films/movie.mkv"
          leading={<Film />}
          className="font-mono"
        />
      </Field>
      <Field id="g-bad" label="TMDB id" error="TMDB id is a positive whole number.">
        <Input id="g-bad" defaultValue="abc" invalid />
      </Field>
      <Field id="g-profile" label="Profile">
        <Select
          id="g-profile"
          value={profile}
          onValueChange={setProfile}
          className="w-full"
          options={[
            { value: 'fast', label: 'Fast' },
            { value: 'standard', label: 'Standard' },
            { value: 'deep', label: 'Deep' },
          ]}
        />
      </Field>
      <Field id="g-dis" label="Disabled">
        <Input id="g-dis" disabled placeholder="Not editable" />
      </Field>
    </div>
  );
}

function Overlays() {
  return (
    <div className="space-y-4">
      <Tabs defaultValue="arc">
        <TabsList>
          <TabsTrigger value="arc">Emotional arc</TabsTrigger>
          <TabsTrigger value="acts">Acts</TabsTrigger>
          <TabsTrigger value="songs">Songs</TabsTrigger>
        </TabsList>
        <TabsContent value="arc" className="text-sm text-ink-muted">
          The arc rises through the hero intro and peaks at the interval.
        </TabsContent>
        <TabsContent value="acts" className="text-sm text-ink-muted">
          Three acts, interval at 1:21:40.
        </TabsContent>
        <TabsContent value="songs" className="text-sm text-ink-muted">
          Five songs; two are placement risks.
        </TabsContent>
      </Tabs>
      <Row>
        <Tooltip content="Re-run this stage" shortcut={<Kbd>R</Kbd>}>
          <Button variant="outline">Hover for tooltip</Button>
        </Tooltip>
        <Popover>
          <PopoverTrigger asChild>
            <Button variant="outline">Open popover</Button>
          </PopoverTrigger>
          <PopoverContent>
            <p className="font-semibold">Scene 42 · Interval block</p>
            <p className="mt-1 text-ink-muted">Audience: goosebumps 94, adulation 81.</p>
          </PopoverContent>
        </Popover>
        <Dialog>
          <DialogTrigger asChild>
            <Button variant="outline">Open dialog</Button>
          </DialogTrigger>
          <DialogContent
            title="Re-run emotion stage?"
            description="Downstream stages (audience, scores) re-run too."
            size="sm"
            footer={
              <>
                <DialogClose asChild>
                  <Button variant="ghost">Cancel</Button>
                </DialogClose>
                <DialogClose asChild>
                  <Button variant="primary" onClick={() => toast.success('Re-run queued')}>
                    Re-run
                  </Button>
                </DialogClose>
              </>
            }
          >
            <p className="text-sm text-ink-muted">
              Cached model outputs are reused where the config hash matches.
            </p>
          </DialogContent>
        </Dialog>
        <Sheet>
          <SheetTrigger asChild>
            <Button variant="outline">Open sheet</Button>
          </SheetTrigger>
          <SheetContent title="Scene details" description="Scene 42 · 1:21:40 – 1:24:05">
            <div className="space-y-3">
              <EmotionChip family="heroism" nuance="goosebumps" intensity={94} />
              <Meter value={81} label="Engagement" showLabel />
              <Meter
                value={0.62}
                max={1}
                label="Confidence"
                showLabel
                format={(v) => v.toFixed(2)}
              />
            </div>
          </SheetContent>
        </Sheet>
      </Row>
    </div>
  );
}

function Feedback() {
  return (
    <div>
      <Row label="Badge tones">
        <Badge>Neutral</Badge>
        <Badge tone="accent">Accent</Badge>
        <Badge tone="ok">OK</Badge>
        <Badge tone="warn">Warn</Badge>
        <Badge tone="bad">Bad</Badge>
        <Badge tone="info">Info</Badge>
        <Badge tone="outline">Outline</Badge>
        <Badge tone="accent" size="sm">
          Small
        </Badge>
      </Row>
      <Row label="Emotion chips">
        {EMOTION_FAMILIES.slice(0, 6).map((f, i) => (
          <EmotionChip key={f.id} family={f.id} intensity={90 - i * 12} size="sm" />
        ))}
      </Row>
      <Row label="Toasts">
        <Button size="sm" onClick={() => toast('Proxy rendering', { description: 'ingest · 34%' })}>
          Info
        </Button>
        <Button
          size="sm"
          onClick={() =>
            toast.success('Analysis complete', {
              description: 'Kaala Samudram is ready.',
              action: { label: 'Open report', onClick: () => undefined },
            })
          }
        >
          Success
        </Button>
        <Button size="sm" onClick={() => toast.warning('LLM budget at 80%')}>
          Warning
        </Button>
        <Button
          size="sm"
          onClick={() =>
            toast.error('ffmpeg failed', { description: 'Exit code 1 while extracting audio.' })
          }
        >
          Error
        </Button>
      </Row>
    </div>
  );
}

const ARC = [42, 48, 45, 58, 66, 61, 72, 70, 84, 92, 76, 64, 69, 81, 88, 74];

function DataDisplay() {
  const [score, setScore] = useState(86);
  return (
    <div className="space-y-4">
      <Row label="ScoreRing">
        <ScoreRing value={score} size={96} showLabel />
        <ScoreRing value={71} size={64} />
        <ScoreRing value={54} size={48} />
        <ScoreRing value={38} size={40} />
        <ScoreRing value={null} size={48} />
        <Button size="sm" onClick={() => setScore(Math.round(30 + Math.random() * 70))}>
          Animate
        </Button>
      </Row>
      <Row label="Sparkline">
        <Sparkline data={ARC} label="Engagement over runtime, peak 92" />
        <Sparkline
          data={ARC.map((v) => 100 - v)}
          width={160}
          label="Boredom over runtime"
          color="rgb(var(--emo-boredom))"
        />
        <Sparkline
          data={ARC.slice(4)}
          width={80}
          height={24}
          fill={false}
          label="Cut rate"
          color="rgb(var(--emo-surprise))"
        />
      </Row>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <Meter value={72} label="Engagement" showLabel />
        <Meter value={0.42} max={1} label="Analysis progress" showLabel color="rgb(var(--info))" />
        <Meter value={38} label="Song placement" showLabel color="rgb(var(--emo-tension))" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Hero introduction</CardTitle>
              <CardDescription>Rubric score · 0:14:20 – 0:19:05</CardDescription>
            </div>
            <ScoreRing value={88} size={44} />
          </CardHeader>
          <CardBody className="space-y-3">
            <Sparkline
              data={ARC.slice(0, 10)}
              width={240}
              label="Engagement during the hero intro"
            />
            <div className="flex flex-wrap gap-2">
              <EmotionChip family="heroism" nuance="swagger" intensity={88} size="sm" />
              <EmotionChip family="joy" nuance="excitement" intensity={64} size="sm" />
            </div>
          </CardBody>
        </Card>
        <Card interactive>
          <CardBody>
            <CardTitle>Interactive card</CardTitle>
            <CardDescription className="mt-1">
              Hover to lift: 200 ms ease-out, off under reduced motion.
            </CardDescription>
          </CardBody>
        </Card>
      </div>
    </div>
  );
}

function People() {
  return (
    <div>
      <Row label="Avatar">
        <Avatar name="Arjun Varma" leadRank={1} speaking size={48} />
        <Avatar name="Meera Krishnan" leadRank={2} size={48} />
        <Avatar name="Ravi Shankar" size={40} />
        <Avatar name="Unknown Face 7" size={32} />
      </Row>
      <Row label="Timecode">
        <Timecode seconds={6127.5} />
        <Timecode seconds={6127.5} fps={24} />
        <Timecode seconds={42} forceHours />
        <Timecode seconds={4900} onSeek={(s) => toast(`Seek to ${s}s`)} />
      </Row>
      <Row label="Kbd">
        <Kbd>{MOD}</Kbd>
        <Kbd>K</Kbd>
        <Kbd>Space</Kbd>
        <Kbd>J</Kbd>
        <Kbd>K</Kbd>
        <Kbd>L</Kbd>
        <Kbd>⇧</Kbd>
        <Kbd>←</Kbd>
      </Row>
    </div>
  );
}

function States() {
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
      <div className="space-y-3">
        <Skeleton className="h-36 w-full rounded-2xl" />
        <Skeleton className="h-4 w-3/4" />
        <Skeleton className="h-4 w-1/2" />
      </div>
      <EmptyState
        compact
        icon={<Inbox />}
        title="No scenes yet"
        description="Scenes appear after the shots stage."
        action={<Button size="sm">Run shots</Button>}
      />
    </div>
  );
}

interface DemoRow {
  id: number;
  scene: string;
  start: number;
  family: (typeof EMOTION_FAMILIES)[number]['id'];
  intensity: number;
  score: number;
}

function TableDemo() {
  const rows = useMemo<DemoRow[]>(
    () =>
      Array.from({ length: 1000 }, (_, i) => {
        const fam = EMOTION_FAMILIES[(i * 7) % EMOTION_FAMILIES.length] ?? EMOTION_FAMILIES[0];
        return {
          id: i + 1,
          scene: `Scene ${i + 1}`,
          start: i * 9.3,
          family: fam?.id ?? 'joy',
          intensity: (i * 37) % 100,
          score: (i * 53) % 101,
        };
      }),
    [],
  );
  const columns: Column<DemoRow>[] = [
    {
      id: 'scene',
      header: 'Scene',
      sortValue: (r) => r.id,
      cell: (r) => <span className="font-medium">{r.scene}</span>,
      width: 'minmax(120px,1fr)',
    },
    {
      id: 'start',
      header: 'Start',
      sortValue: (r) => r.start,
      cell: (r) => <Timecode seconds={r.start} />,
      width: '100px',
    },
    {
      id: 'emotion',
      header: 'Dominant emotion',
      sortValue: (r) => r.intensity,
      cell: (r) => <EmotionChip family={r.family} intensity={r.intensity} size="sm" />,
      width: 'minmax(180px,1.5fr)',
    },
    {
      id: 'score',
      header: 'Score',
      align: 'right',
      sortValue: (r) => r.score,
      cell: (r) => <span className="tabular font-mono">{r.score}</span>,
      width: '80px',
    },
  ];
  return (
    <DataTable
      label="Demo scenes"
      rows={rows}
      columns={columns}
      rowKey={(r) => r.id}
      height={320}
      rowHeight={44}
    />
  );
}

function MotionDemo() {
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
      <dl className="space-y-1 text-sm">
        {Object.entries(MOTION.duration).map(([k, v]) => (
          <div key={k} className="flex justify-between">
            <dt className="text-ink-muted">duration-{k}</dt>
            <dd className="tabular font-mono">{v}</dd>
          </div>
        ))}
        {Object.entries(MOTION.easing).map(([k, v]) => (
          <div key={k} className="flex justify-between gap-4">
            <dt className="text-ink-muted">ease-{k}</dt>
            <dd className="tabular truncate font-mono text-xs">{v}</dd>
          </div>
        ))}
      </dl>
      <dl className="space-y-1 text-sm">
        {Object.entries(Z_LAYERS).map(([k, v]) => (
          <div key={k} className="flex justify-between">
            <dt className="text-ink-muted">z-{k}</dt>
            <dd className="tabular font-mono">{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
