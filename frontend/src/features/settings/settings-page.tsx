import { Link } from '@tanstack/react-router';
import { Component, HeartPulse } from 'lucide-react';
import type { ReactNode } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import { Badge, Button, Card, EmptyState, Select, Skeleton } from '@/components/ui';
import { CostDashboard } from '@/features/story/cost-dashboard';
import { useServerConfig, useSetup, type ServerConfig } from '@/lib/api';
import { useUiStore } from '@/lib/store';

import { ModelsTable } from './models-table';
import { PROFILE_FACTS } from './profiles';
import { SetupChecklist } from './setup-checklist';

const PROVIDERS: Record<string, string> = {
  claude: 'Claude',
  ollama: 'Ollama, on this machine',
  none: 'None: story, translation and the written report are skipped',
};
const KEYS: Record<string, string> = {
  AURA_DB_URL: 'Database',
  ANTHROPIC_API_KEY: 'Claude',
  TMDB_API_READ_ACCESS_TOKEN: 'TMDB',
  HF_TOKEN: 'Hugging Face',
};

export function SettingsPage() {
  const setup = useSetup();
  const config = useServerConfig();
  const theme = useUiStore((s) => s.theme);
  const setTheme = useUiStore((s) => s.setTheme);
  const motion = useUiStore((s) => s.motion);
  const setMotion = useUiStore((s) => s.setMotion);
  const openShortcuts = useUiStore((s) => s.setShortcutsOpen);
  const failed = setup.isError || config.isError;

  return (
    <Page className="max-w-[1100px]">
      <PageHeader
        eyebrow="Settings"
        title="Settings"
        description="What this machine has in place, how films are analysed and what it costs."
      />
      {failed && (
        <EmptyState
          compact
          className="mt-8"
          icon={<HeartPulse />}
          title="The backend did not answer"
          description="Start it with “make dev”, then try again."
          action={
            <Button
              onClick={() => {
                void setup.refetch();
                void config.refetch();
              }}
            >
              Try again
            </Button>
          }
        />
      )}
      {!failed && (
        <>
          <Section title="Set-up" hint="Checked each time you open this page.">
            {setup.data ? <SetupChecklist setup={setup.data} /> : <Loading rows={6} />}
          </Section>

          <Section
            title="Analysis profiles"
            hint="Chosen per film in the Analyze dialog. Times are for an Apple M1 Pro."
          >
            {config.data ? <Profiles config={config.data} /> : <Loading rows={3} />}
          </Section>

          <Section
            title="Models"
            hint="They run on this machine. A missing one is downloaded when a film first needs it."
          >
            {setup.data ? <ModelsTable models={setup.data.models} /> : <Loading rows={8} />}
          </Section>

          <Section
            title="Server"
            hint="Set in the .env file at the project root; restart to apply. Keys are never shown."
          >
            {config.data ? <Server config={config.data} /> : <Loading rows={4} />}
          </Section>
        </>
      )}

      <Section title="Appearance and keyboard" hint="Kept in this browser.">
        <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Row label="Theme">
            <Select
              label="Theme"
              value={theme}
              onValueChange={setTheme}
              options={[
                { value: 'dark', label: 'Dark (Screening Room)' },
                { value: 'light', label: 'Light' },
              ]}
            />
          </Row>
          <Row label="Motion">
            <Select
              label="Motion"
              value={motion}
              onValueChange={setMotion}
              options={[
                { value: 'system', label: 'Follow the system' },
                { value: 'reduced', label: 'Reduced' },
              ]}
            />
          </Row>
        </dl>
        <Button className="mt-4" onClick={() => openShortcuts(true)}>
          Show keyboard shortcuts
        </Button>
      </Section>

      <div className="mt-10">
        <CostDashboard />
      </div>

      <nav aria-label="More" className="mt-10 flex flex-wrap gap-x-6 gap-y-2 text-sm">
        <Link
          to="/settings/health"
          className="inline-flex items-center gap-2 text-accent-fg underline-offset-4 hover:underline"
        >
          <HeartPulse className="size-4" aria-hidden /> System health
        </Link>
        <Link
          to="/dev/ui"
          className="inline-flex items-center gap-2 text-accent-fg underline-offset-4 hover:underline"
        >
          <Component className="size-4" aria-hidden /> Component gallery
        </Link>
      </nav>
    </Page>
  );
}

function Section({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <section className="mt-10" aria-label={title}>
      <h2 className="font-display text-xl font-semibold text-ink">{title}</h2>
      <p className="mb-3 text-sm text-ink-muted">{hint}</p>
      <Card className="p-5">{children}</Card>
    </section>
  );
}

function Loading({ rows }: { rows: number }) {
  return (
    <div className="space-y-3" aria-busy="true">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-10" />
      ))}
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="mb-1 text-sm font-medium text-ink">{label}</dt>
      <dd className="break-words text-sm text-ink-muted">{children}</dd>
    </div>
  );
}

function Profiles({ config }: { config: ServerConfig }) {
  return (
    <>
      <ul className="grid grid-cols-1 gap-5 sm:grid-cols-3">
        {config.profiles.map((p) => {
          const f = PROFILE_FACTS[p.id as keyof typeof PROFILE_FACTS];
          return (
            <li key={p.id}>
              <p className="text-sm font-semibold text-ink">{f?.label ?? p.id}</p>
              <p className="text-sm text-ink-muted">{f?.blurb ?? p.description}</p>
              {f && <p className="tabular mt-1 font-mono text-xs text-ink-subtle">{f.eta}</p>}
            </li>
          );
        })}
      </ul>
      <p className="mt-4 border-t border-border pt-4 text-sm text-ink-muted">
        Up to {config.pipeline.parallel_stages} stages run at the same time, one of them on the GPU.
      </p>
    </>
  );
}

function Server({ config }: { config: ServerConfig }) {
  return (
    <dl className="grid grid-cols-1 gap-5 sm:grid-cols-2">
      <Row label="Film data">
        <span className="font-mono text-xs">{config.paths.data}</span>
      </Row>
      <Row label="Models">
        <span className="font-mono text-xs">{config.paths.models}</span>
      </Row>
      <Row label="Language model">{PROVIDERS[config.llm_provider] ?? config.llm_provider}</Row>
      <Row label="Keys">
        <ul className="flex flex-wrap gap-2">
          {Object.entries(config.secrets_present).map(([k, set]) => (
            <li key={k}>
              <Badge tone={set ? 'ok' : 'outline'}>
                {KEYS[k] ?? k}: {set ? 'set' : 'not set'}
              </Badge>
            </li>
          ))}
        </ul>
      </Row>
    </dl>
  );
}
