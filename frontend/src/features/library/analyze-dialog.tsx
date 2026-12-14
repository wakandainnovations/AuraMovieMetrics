import { useNavigate } from '@tanstack/react-router';
import { FileVideo, Gauge, Rocket, Telescope } from 'lucide-react';
import { useId, useState, type FormEvent, type ReactNode } from 'react';

import { Button, Dialog, DialogContent, Field, Input, Select, toast } from '@/components/ui';
import {
  ApiError,
  useAnalyzeMovie,
  type AnalysisProfile,
  type AnalyzeRequest,
  type FieldError,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { LANGUAGES } from '@/lib/format';
import { useUiStore } from '@/lib/store';

import { validateAnalyzeForm, type AnalyzeErrors } from './analyze-validation';

const PROFILES: {
  id: AnalysisProfile;
  label: string;
  icon: ReactNode;
  blurb: string;
  eta: string;
}[] = [
  {
    id: 'fast',
    label: 'Fast',
    icon: <Rocket />,
    blurb: 'Sampled frames, core emotions, no stems',
    eta: '≈ 0.5× runtime',
  },
  {
    id: 'standard',
    label: 'Standard',
    icon: <Gauge />,
    blurb: 'Full pipeline at default density',
    eta: '≈ 1.5× runtime',
  },
  {
    id: 'deep',
    label: 'Deep',
    icon: <Telescope />,
    blurb: 'Every frame, stems, LLM per scene',
    eta: '≈ 4× runtime',
  },
];

type Errors = AnalyzeErrors & { duplicateOf?: number };

function fromApi(detail: unknown): Errors {
  if (!Array.isArray(detail))
    return { form: typeof detail === 'string' ? detail : 'Request failed.' };
  const errs: Errors = {};
  for (const e of detail as FieldError[]) {
    const field = e.loc[e.loc.length - 1];
    if (field === 'source_path' || field === 'tmdb_id' || field === 'profile') errs[field] = e.msg;
    else errs.form = e.msg;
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

function AnalyzeForm({ onDone }: { onDone: () => void }) {
  const id = useId();
  const navigate = useNavigate();
  const mutation = useAnalyzeMovie();
  const [path, setPath] = useState('');
  const [lang, setLang] = useState('auto');
  const [profile, setProfile] = useState<AnalysisProfile>('standard');
  const [tmdb, setTmdb] = useState('');
  const [errors, setErrors] = useState<Errors>({});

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
          onChange={(e) => setPath(e.target.value)}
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

      <fieldset>
        <legend className="mb-1.5 text-sm font-medium text-ink">Analysis profile</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {PROFILES.map((p) => (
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
              <span className="tabular font-mono text-2xs text-ink-subtle">{p.eta}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <div className="grid gap-4 sm:grid-cols-2">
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
      </div>

      {(errors.form || errors.profile) && (
        <p role="alert" className="rounded-lg bg-bad/10 px-3 py-2 text-sm text-bad">
          {errors.form ?? errors.profile}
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
