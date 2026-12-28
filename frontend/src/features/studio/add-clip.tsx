import { FileVideo, Plus, Upload } from 'lucide-react';
import { useId, useRef, useState, type DragEvent, type FormEvent } from 'react';

import { Button, Card, CardBody, Field, Input, Meter, Select, toast } from '@/components/ui';
import {
  studioError,
  uploadClip,
  useStudioActions,
  type ClipContent,
  type StudioMeta,
  type StudioProject,
} from '@/lib/api';
import { cn } from '@/lib/cn';

import { CONTENT_LABEL } from './labels';

const extOf = (name: string) => name.split('.').pop()?.toLowerCase() ?? '';

/** Add a take, song or cue: drop a file (we keep a copy) or give a path (read in place). */
export function AddClip({
  project,
  meta,
  sceneNames,
  startOpen,
}: {
  project: StudioProject;
  meta: StudioMeta;
  sceneNames: string[];
  startOpen: boolean;
}) {
  const id = useId();
  const { createClip } = useStudioActions();
  const [open, setOpen] = useState(startOpen);
  const [path, setPath] = useState('');
  const [content, setContent] = useState<ClipContent>('scene');
  const [type, setType] = useState('hero_intro');
  const [emotion, setEmotion] = useState('none');
  const [scene, setScene] = useState('');
  const [notes, setNotes] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [over, setOver] = useState(false);
  const [sending, setSending] = useState<{ name: string; share: number } | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const abort = useRef<AbortController>();

  const audio = meta.limits.audio_ext.includes(extOf(path));
  const kind: ClipContent = audio && content === 'scene' ? 'song' : content;
  const types = meta.scene_types.filter((t) => kind !== 'song' || meta.song_types.includes(t.id));
  const shownType = types.some((t) => t.id === type) ? type : (types[0]?.id ?? '');

  const send = async (file: File) => {
    setErrors({});
    if (![...meta.limits.video_ext, ...meta.limits.audio_ext].includes(extOf(file.name)))
      return setErrors({ source_path: `“${file.name}” is not a video or audio file` });
    if (file.size > meta.limits.upload_max_bytes)
      return setErrors({ source_path: 'Too large to copy. Give its path instead.' });
    abort.current = new AbortController();
    setSending({ name: file.name, share: 0 });
    try {
      const res = await uploadClip(
        file,
        (share) => setSending({ name: file.name, share }),
        abort.current.signal,
      );
      setPath(res.path);
      if (!scene) setScene(file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '));
    } catch (err) {
      if ((err as Error).name !== 'AbortError')
        setErrors({ source_path: studioError(err).message });
    } finally {
      setSending(null);
    }
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    const file = e.dataTransfer.files[0];
    if (file) void send(file);
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!path.trim()) errs.source_path = 'Drop a file or enter its path';
    if (!scene.trim()) errs.scene_name = 'Name the scene';
    setErrors(errs);
    if (Object.keys(errs).length) return;
    try {
      const c = await createClip.mutateAsync({
        projectId: project.id,
        source_path: path.trim(),
        content: kind,
        scene_type: shownType,
        scene_name: scene.trim(),
        intended_emotion: emotion === 'none' ? null : emotion,
        notes: notes.trim() || null,
      });
      toast.success('Analysis queued', { description: `${c.scene_name}, take ${c.take}` });
      setPath('');
      setNotes('');
      setOpen(false);
    } catch (err) {
      const { field, message } = studioError(err);
      setErrors({ [field ?? 'form']: message });
    }
  };

  if (!open)
    return (
      <Button className="mt-4" variant="primary" onClick={() => setOpen(true)}>
        <Plus aria-hidden />
        Add a clip
      </Button>
    );
  return (
    <Card className="mt-4">
      <CardBody>
        <form onSubmit={submit} noValidate aria-label="Add a clip" className="space-y-5">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setOver(true);
            }}
            onDragLeave={() => setOver(false)}
            onDrop={drop}
            className={cn(
              'flex flex-wrap items-center justify-center gap-3 rounded-xl border border-dashed px-4 py-6 text-sm transition-colors duration-fast',
              over ? 'border-accent-fg bg-accent/10' : 'border-border-strong',
            )}
          >
            {sending ? (
              <>
                <Meter
                  className="max-w-md"
                  label={`Copying ${sending.name}`}
                  showLabel
                  value={sending.share * 100}
                />
                <Button size="sm" variant="ghost" onClick={() => abort.current?.abort()}>
                  Cancel
                </Button>
              </>
            ) : (
              <>
                <Upload className="size-5 text-ink-subtle" aria-hidden />
                <span className="text-ink-muted">Drop a video or audio file here, or</span>
                <Button size="sm" variant="outline" onClick={() => picker.current?.click()}>
                  Choose a file
                </Button>
                <input
                  ref={picker}
                  type="file"
                  className="sr-only"
                  tabIndex={-1}
                  aria-label="Clip file"
                  accept={[...meta.limits.video_ext, ...meta.limits.audio_ext]
                    .map((x) => `.${x}`)
                    .join(',')}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = '';
                    if (f) void send(f);
                  }}
                />
              </>
            )}
          </div>
          <Field
            id={`${id}-path`}
            label="File path"
            hint={`On this machine, read in place. ${meta.limits.min_s} seconds to ${Math.round(meta.limits.max_s / 60)} minutes.`}
            error={errors.source_path}
          >
            <Input
              id={`${id}-path`}
              value={path}
              onChange={(e) => setPath(e.target.value)}
              placeholder="/path/to/take.mov"
              leading={<FileVideo />}
              invalid={!!errors.source_path}
              aria-describedby={`${id}-path-${errors.source_path ? 'error' : 'hint'}`}
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
            />
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <Field id={`${id}-content`} label="What it is" error={errors.content}>
              <Select
                id={`${id}-content`}
                value={kind}
                onValueChange={setContent}
                className="w-full"
                options={(['scene', 'song', 'bgm'] as const)
                  .filter((c) => !(audio && c === 'scene'))
                  .map((c) => ({ value: c, label: CONTENT_LABEL[c] }))}
              />
            </Field>
            <Field
              id={`${id}-type`}
              label={kind === 'bgm' ? 'Written for' : 'Scene type'}
              error={errors.scene_type}
            >
              <Select
                id={`${id}-type`}
                value={shownType}
                onValueChange={setType}
                className="w-full"
                options={types.map((t) => ({ value: t.id, label: t.label }))}
              />
            </Field>
            <Field
              id={`${id}-emotion`}
              label="Audience should feel"
              optional
              error={errors.intended_emotion}
            >
              <Select
                id={`${id}-emotion`}
                value={emotion}
                onValueChange={setEmotion}
                className="w-full"
                options={[
                  { value: 'none', label: 'Not set' },
                  ...meta.emotions.map((x) => ({ value: x.id as string, label: x.label })),
                ]}
              />
            </Field>
            <Field
              id={`${id}-scene`}
              label="Scene name"
              hint="Takes share it."
              error={errors.scene_name}
            >
              <Input
                id={`${id}-scene`}
                value={scene}
                onChange={(e) => setScene(e.target.value)}
                list={`${id}-scenes`}
                invalid={!!errors.scene_name}
                aria-describedby={`${id}-scene-${errors.scene_name ? 'error' : 'hint'}`}
                autoComplete="off"
              />
            </Field>
            <datalist id={`${id}-scenes`}>
              {sceneNames.map((n) => (
                <option key={n} value={n} />
              ))}
            </datalist>
          </div>
          <Field id={`${id}-notes`} label="Note for the feedback" optional>
            <Input
              id={`${id}-notes`}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="e.g. temp music, colour not graded"
              autoComplete="off"
            />
          </Field>
          {errors.form && (
            <p role="alert" className="text-sm text-bad">
              {errors.form}
            </p>
          )}
          <div className="flex justify-end gap-2">
            {!startOpen && (
              <Button variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
            )}
            <Button
              type="submit"
              variant="primary"
              disabled={!!sending}
              loading={createClip.isPending}
            >
              Analyze clip
            </Button>
          </div>
        </form>
      </CardBody>
    </Card>
  );
}
