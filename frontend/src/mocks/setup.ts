/** Set-up, models and file inspection (docs/API.md). Downloads advance on every poll. */
import { http, HttpResponse } from 'msw';

import type { ServerConfig, Setup, SetupModel, SourceInfo } from '@/lib/api/setup';

const model = (
  id: string,
  title: string,
  used_for: string,
  size_mb: number,
  over: Partial<SetupModel> = {},
): SetupModel => ({
  id,
  title,
  used_for,
  size_mb,
  licence: 'MIT',
  commercial: true,
  profiles: ['fast', 'standard', 'deep'],
  status: 'ready',
  progress: null,
  error: null,
  ...over,
});

let models: SetupModel[] = [];
/** Tests and the first-run screenshot: which models are absent. */
export function resetMockSetup(missing: string[] = []) {
  models = [
    model('whisper-large-v3', 'Whisper large-v3', 'Speech to text and song lyrics', 3084),
    model('insightface', 'InsightFace buffalo_l', 'Finding faces and telling people apart', 620, {
      licence: 'Non-commercial research only',
      commercial: false,
    }),
    model('panns', 'PANNs CNN14', 'Sound events such as applause and rain', 327),
    model('light-asd', 'Light-ASD', 'Which face on screen is speaking', 4),
  ].map((m) => (missing.includes(m.id) ? { ...m, status: 'missing' as const } : m));
}
resetMockSetup();

function step() {
  const now = models.find((m) => m.status === 'downloading');
  if (now) {
    now.progress = (now.progress ?? 0) + 0.5;
    if (now.progress >= 1) Object.assign(now, { status: 'ready', progress: null });
  } else {
    const next = models.find((m) => m.status === 'queued');
    if (next) Object.assign(next, { status: 'downloading', progress: 0.1 });
  }
}

function setup(): Setup {
  step();
  const missing = models.filter((m) => m.status !== 'ready');
  const item = (id: string, title: string, detail: string, over = {}) => ({
    id,
    title,
    detail,
    required: false,
    ok: true,
    fix: null,
    ...over,
  });
  return {
    ready: true,
    complete: missing.length === 0,
    downloading: models.some((m) => m.status === 'downloading' || m.status === 'queued'),
    items: [
      item('ffmpeg', 'ffmpeg', 'Version 8.1', { required: true }),
      item('database', 'Database', 'Connected, tables are in place', { required: true }),
      item('disk', 'Disk space', '412 GB free at /srv/amm-data. A film takes 5 to 10 GB.', {
        required: true,
      }),
      item('llm', 'Claude API key', 'Translates dialogue, reads scenes and writes the report'),
      item('tmdb', 'TMDB token', 'Cast photos, so faces get names, and the poster'),
      item('hf', 'Hugging Face token', 'Optional: a more exact split of who speaks when', {
        ok: false,
        fix: 'Add HF_TOKEN to .env and accept the pyannote terms',
      }),
      item(
        'models',
        'Models',
        missing.length
          ? `${missing.length} to download`
          : 'All models for the standard profile are on this machine',
        { ok: missing.length === 0 },
      ),
    ],
    models: models.map((m) => ({ ...m })),
  };
}

const CONFIG: ServerConfig = {
  paths: { data: '/srv/amm-data', models: '/srv/amm-models' },
  llm_provider: 'claude',
  secrets_present: {
    AURA_DB_URL: true,
    ANTHROPIC_API_KEY: true,
    TMDB_API_READ_ACCESS_TOKEN: true,
    HF_TOKEN: false,
  },
  profiles: [
    { id: 'fast', description: 'Sampled frames' },
    { id: 'standard', description: 'Full pipeline' },
    { id: 'deep', description: 'Every frame' },
  ],
  pipeline: { parallel_stages: 3, max_crashes: 3 },
};

function inspect(path: string): SourceInfo {
  const name = path.split('/').pop() ?? '';
  const dub = /dual|multi/i.test(name);
  return {
    title: name.replace(/\.\w+$/, '').replace(/[._]/g, ' '),
    duration_s: 8280,
    width: 3840,
    height: 1608,
    audio: [
      { index: 1, label: 'tam · 5.1(side)', language: 'tam', channels: 6, commentary: false },
      ...(dub
        ? [{ index: 2, label: 'hin · stereo', language: 'hin', channels: 2, commentary: false }]
        : []),
    ],
    picked_audio: 1,
    notes: /hdr/i.test(name)
      ? ['HDR10 (PQ) picture: converted to standard colours for the analysis']
      : [],
    disk: { free_gb: 412, need_gb: { fast: 7.7, standard: 9.1, deep: 11.1 } },
  };
}

export const setupHandlers = [
  http.get('/api/setup', () => HttpResponse.json(setup())),
  http.get('/api/setup/config', () => HttpResponse.json(CONFIG)),
  http.post('/api/setup/models', async ({ request }) => {
    const { ids } = (await request.json()) as { ids?: string[] };
    const queued = models.filter(
      (m) => m.status !== 'ready' && (!ids?.length || ids.includes(m.id)),
    );
    for (const m of queued) Object.assign(m, { status: 'queued', error: null });
    return HttpResponse.json({ queued: queued.map((m) => m.id) }, { status: 202 });
  }),
  http.delete('/api/setup/models', () => {
    for (const m of models)
      if (m.status !== 'ready') Object.assign(m, { status: 'missing', progress: null });
    return new HttpResponse(null, { status: 204 });
  }),
  http.post('/api/movies/inspect', async ({ request }) => {
    const { source_path } = (await request.json()) as { source_path: string };
    return HttpResponse.json(inspect(source_path));
  }),
];
