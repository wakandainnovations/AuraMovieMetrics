import { useNavigate } from '@tanstack/react-router';
import { FileVideo, Gauge, Info, Rocket, Telescope } from 'lucide-react';
import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';

import { Button, Dialog, DialogContent, Field, Input, Select, toast } from '@/components/ui';
import {
  ApiError,
  useAnalyzeMovie,
  useInspectSource,
  type AnalysisProfile,
  type AnalyzeRequest,
  type FieldError,
  type SourceInfo,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatRuntime, LANGUAGES } from '@/lib/format';
import { useUiStore } from '@/lib/store';

import { PROFILE_FACTS } from '@/features/settings/profiles';

import { validateAnalyzeForm, type AnalyzeErrors } from './analyze-validation';

const PROFILES: { id: AnalysisProfile; icon: ReactNode }[] = [
  { id: 'fast', icon: <Rocket /> },
  { id: 'standard', icon: <Gauge /> },
  { id: 'deep', icon: <Telescope /> },
];

const FIELDS = ['source_path', 'tmdb_id', 'profile', 'audio_stream', 'disk'] as const;

type Errors = AnalyzeErrors & { duplicateOf?: number };

function fromApi(detail: unknown): Errors {
  if (!Array.isArray(detail))
    return { form: typeof detail === 'string' ? detail : 'Request failed.' };
  const errs: Errors = {};
  for (const e of detail as FieldError[]) {
    const field = FIELDS.find((f) => f === e.loc[e.loc.length - 1]);
    errs[field ?? 'form'] = e.msg;
  }
  return errs;
}

/** "Analyze new movie": absolute path, language hint, profile, optional TMDB id. */
export function AnalyzeDialog() {
  const open = useUiStore((s) => s.analyzeOpen);
  const setOpen = useUiStore((s) => s.setAnalyzeOpen);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        title="Analyze a movie"
        description="The file is read in place and never modified. Analysis runs in the background."
        size="lg"
      >
        {open && <AnalyzeForm onDone={() => setOpen(false)} />}
      </DialogContent>
    </Dialog>
  );
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** What the file is, and anything about it that will be handled specially. */
function SourceSummary({ source: s }: { source: SourceInfo }) {
  return (
    <div className="-mt-2 space-y-1 text-sm" aria-live="polite">
      <p className="text-ink">
        {[
          s.title,
          formatRuntime(s.duration_s),
          s.width && s.height ? `${s.width}×${s.height}` : null,
          s.audio.length ? null : 'no sound',
        ]
          .filter(Boolean)
          .join(' · ')}
      </p>
      {s.notes.map((n) => (
        <p key={n} className="flex items-start gap-2 text-ink-muted">
          <Info className="mt-0.5 size-4 shrink-0 text-info" aria-hidden />
          {n}
        </p>
      ))}
    </div>
  );
}

function AnalyzeForm({ onDone }: { onDone: () => void }) {
  const id = useId();
  const navigate = useNavigate();
  const mutation = useAnalyzeMovie();
  const [path, setPath] = useState('');
  const [lang, setLang] = useState('auto');
  const [profile, setProfile] = useState<AnalysisProfile>('standard');
  const [tmdb, setTmdb] = useState('');
  const [audio, setAudio] = useState('auto');
  const [errors, setErrors] = useState<Errors>({});
  const settled = useDebounced(path.trim(), 400);
  const info = useInspectSource(settled, lang === 'auto' ? undefined : lang).data;
  const source = settled === path.trim() ? info : undefined;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const errs = validateAnalyzeForm(path, tmdb);
    setErrors(errs);
    if (Object.keys(errs).length) {
      document.getElementById(`${id}-${Object.keys(errs)[0]}`)?.focus();
      return;
    }
    const body: AnalyzeRequest = { source_path: path.trim(), profile };
    if (lang !== 'auto') body.language_hint = lang;
    if (tmdb.trim()) body.tmdb_id = Number(tmdb.trim());
    if (audio !== 'auto' && source?.audio.some((t) => String(t.index) === audio))
      body.audio_stream = Number(audio);
    try {
      const res = await mutation.mutateAsync(body);
      onDone();
      void navigate({
        to: '/movies/$movieId/analysis',
        params: { movieId: String(res.movie.id) },
      });
      toast.success('Analysis queued', {
        description: `${res.movie.title} · ${profile} profile`,
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const movieId = Number(err.body?.movie_id);
        setErrors({
          source_path: err.message,
          ...(Number.isFinite(movieId) ? { duplicateOf: movieId } : {}),
        });
        document.getElementById(`${id}-source_path`)?.focus();
        return;
      }
      const errs =
        err instanceof ApiError
          ? fromApi(err.detail ?? err.message)
          : { form: 'Could not reach the backend.' };
      setErrors(errs);
    }
  };

  const need = source?.disk.need_gb[profile];
  const tight = source && need != null && need > source.disk.free_gb;
  const problem =
    errors.form ??
    errors.profile ??
    errors.audio_stream ??
    errors.disk ??
    (tight
      ? `This needs about ${need} GB with the ${profile} profile and only ${source.disk.free_gb} GB is free.`
      : undefined);

  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <Field
        id={`${id}-source_path`}
        label="Movie file"
        hint="Absolute path on this machine, e.g. /Volumes/Films/Kaala.Samudram.2025.mkv"
        error={errors.source_path}
      >
        <Input
          id={`${id}-source_path`}
          value={path}
          onChange={(e) => {
            setPath(e.target.value);
            setAudio('auto');
          }}
          placeholder="/path/to/movie.mkv"
          leading={<FileVideo />}
          invalid={!!errors.source_path}
          aria-describedby={
            errors.source_path ? `${id}-source_path-error` : `${id}-source_path-hint`
          }
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          autoFocus
        />
      </Field>

      {errors.duplicateOf != null && (
        <div className="-mt-3 flex items-center gap-2 text-sm">
          <span className="text-ink-muted">
            Same file content (fast hash), so it was not added twice.
          </span>
          <Button
            type="button"
            variant="link"
            onClick={() => {
              onDone();
              void navigate({
                to: '/movies/$movieId/analysis',
                params: { movieId: String(errors.duplicateOf) },
              });
            }}
          >
            Open it
          </Button>
        </div>
      )}

      {source && <SourceSummary source={source} />}

      <fieldset>
        <legend className="mb-1.5 text-sm font-medium text-ink">Analysis profile</legend>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {PROFILES.map(({ id: pid, icon }) => ({ id: pid, icon, ...PROFILE_FACTS[pid] })).map(
            (p) => (
              <label
                key={p.id}
                className={cn(
                  'relative flex cursor-pointer flex-col gap-1 rounded-xl border p-3 transition-[border-color,background-color] duration-fast ease-out has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent-fg',
                  profile === p.id
                    ? 'border-accent-fg bg-accent/10'
                    : 'border-border-strong hover:border-ink-subtle hover:bg-surface-2',
                )}
              >
                <input
                  type="radio"
                  name={`${id}-profile`}
                  value={p.id}
                  checked={profile === p.id}
                  onChange={() => setProfile(p.id)}
                  className="sr-only"
                />
                <span className="flex items-center gap-2 text-sm font-semibold text-ink [&_svg]:size-4 [&_svg]:text-accent-fg">
                  {p.icon}
                  {p.label}
                </span>
                <span className="text-xs text-ink-muted">{p.blurb}</span>
                <span className="tabular font-mono text-2xs text-ink-subtle">
                  {source ? `≈ ${formatRuntime(source.duration_s * p.realtime)}` : p.eta}
                </span>
              </label>
            ),
          )}
        </div>
      </fieldset>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field
          id={`${id}-language`}
          label="Language hint"
          hint="Helps speech recognition. Auto-detect works for most films."
        >
          <Select
            id={`${id}-language`}
            value={lang}
            onValueChange={setLang}
            className="w-full"
            options={[
              { value: 'auto', label: 'Auto-detect' },
              ...LANGUAGES.map((l) => ({ value: l.code, label: l.name })),
            ]}
          />
        </Field>
        <Field
          id={`${id}-tmdb_id`}
          label="TMDB id"
          optional
          hint="Skips the title lookup; pulls cast, crew and poster."
          error={errors.tmdb_id}
        >
          <Input
            id={`${id}-tmdb_id`}
            value={tmdb}
            onChange={(e) => setTmdb(e.target.value)}
            inputMode="numeric"
            placeholder="e.g. 1084736"
            invalid={!!errors.tmdb_id}
            aria-describedby={errors.tmdb_id ? `${id}-tmdb_id-error` : `${id}-tmdb_id-hint`}
            className="tabular font-mono"
          />
        </Field>
        {source && source.audio.length > 1 && (
          <Field
            id={`${id}-audio`}
            label="Audio track"
            hint="Pick the film’s original language when there are dubs."
          >
            <Select
              id={`${id}-audio`}
              value={audio}
              onValueChange={setAudio}
              className="w-full"
              options={[
                {
                  value: 'auto',
                  label: `Automatic (${source.audio.find((t) => t.index === source.picked_audio)?.label ?? 'first'})`,
                },
                ...source.audio.map((t) => ({
                  value: String(t.index),
                  label: t.commentary ? `${t.label} (commentary)` : t.label,
                })),
              ]}
            />
          </Field>
        )}
      </div>

      {problem && (
        <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-sm text-bad">
          {problem}
        </p>
      )}

      <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={mutation.isPending}>
          Start analysis
        </Button>
      </div>
    </form>
  );
}
