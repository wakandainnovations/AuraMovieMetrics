import { getRouteApi, useNavigate } from '@tanstack/react-router';
import { Clapperboard, GitCompareArrows, Plus, Trash2, UsersRound } from 'lucide-react';
import { useMemo, useState, type FormEvent } from 'react';

import { Page, PageHeader } from '@/components/layout/page-header';
import {
  Button,
  Dialog,
  DialogContent,
  EmptyState,
  Field,
  IconButton,
  Input,
  Select,
  Skeleton,
  toast,
} from '@/components/ui';
import {
  studioError,
  useStudioActions,
  useStudioMeta,
  useStudioProject,
  useStudioProjects,
  type ClipCard,
  type StudioProject,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { languageName, LANGUAGES } from '@/lib/format';

import { AddClip } from './add-clip';
import { CastDialog } from './cast-dialog';
import { ClipTile } from './clip-tile';

/* /studio (P27): projects on the left, the chosen project's clips on the right. Takes of one scene
 * sit in one row; tick two to four of them to compare. */

const route = getRouteApi('/studio');

export function StudioPage() {
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/studio' });
  const projects = useStudioProjects();
  const items = projects.data?.items ?? [];
  const current = items.find((p) => p.id === search.project) ?? items[0];
  const [creating, setCreating] = useState(false);
  const open = (id: number | undefined) => void navigate({ search: id ? { project: id } : {} });
  return (
    <Page wide>
      <PageHeader
        eyebrow="In production"
        title="Director Studio"
        description="Score a take, a song or a score cue against scenes from finished films, see what to fix and where, and compare takes."
        actions={
          <Button variant="secondary" onClick={() => setCreating(true)}>
            <Plus aria-hidden />
            New project
          </Button>
        }
      />
      {projects.isError ? (
        <EmptyState
          className="mt-10"
          title="Could not load your projects"
          description={projects.error.message}
        />
      ) : !projects.data ? (
        <Skeleton className="mt-8 h-72" />
      ) : !current ? (
        <EmptyState
          className="mt-10"
          icon={<Clapperboard className="size-6" aria-hidden />}
          title="Start a project"
          description="A project is a film you are making. It holds its clips and its cast, so faces are recognised from one clip to the next."
          action={
            <Button variant="primary" onClick={() => setCreating(true)}>
              New project
            </Button>
          }
        />
      ) : (
        <div className="mt-8 grid gap-8 lg:grid-cols-[14rem_minmax(0,1fr)]">
          <nav aria-label="Projects">
            <ul className="flex gap-1 overflow-x-auto lg:flex-col">
              {items.map((p) => (
                <li key={p.id} className="shrink-0">
                  <button
                    type="button"
                    aria-current={p.id === current.id ? 'page' : undefined}
                    onClick={() => open(p.id)}
                    className={cn(
                      'w-full rounded-lg px-3 py-2 text-left transition-colors duration-fast',
                      p.id === current.id
                        ? 'bg-surface-2 text-ink'
                        : 'text-ink-muted hover:bg-surface-2 hover:text-ink',
                    )}
                  >
                    <span className="block truncate text-sm font-medium">{p.title}</span>
                    <span className="text-xs text-ink-subtle">
                      {p.clips} {p.clips === 1 ? 'clip' : 'clips'}
                      {p.language ? ` · ${languageName(p.language)}` : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          <ProjectView key={current.id} project={current} onDeleted={() => open(undefined)} />
        </div>
      )}
      <Dialog open={creating} onOpenChange={setCreating}>
        <DialogContent title="New project" size="sm">
          {creating && (
            <ProjectForm
              onDone={(p) => {
                setCreating(false);
                if (p) open(p.id);
              }}
            />
          )}
        </DialogContent>
      </Dialog>
    </Page>
  );
}

function ProjectForm({ onDone }: { onDone: (p?: StudioProject) => void }) {
  const { createProject } = useStudioActions();
  const [title, setTitle] = useState('');
  const [lang, setLang] = useState('auto');
  const [error, setError] = useState<string>();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return setError('Give the project a title');
    try {
      onDone(
        await createProject.mutateAsync({
          title: title.trim(),
          language: lang === 'auto' ? null : lang,
        }),
      );
    } catch (err) {
      setError(studioError(err).message);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="space-y-5">
      <Field id="project-title" label="Title" error={error}>
        <Input
          id="project-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          invalid={!!error}
          autoFocus
          autoComplete="off"
        />
      </Field>
      <Field id="project-language" label="Language" hint="Helps speech recognition.">
        <Select
          id="project-language"
          value={lang}
          onValueChange={setLang}
          className="w-full"
          options={[
            { value: 'auto', label: 'Detect it' },
            ...LANGUAGES.map((l) => ({ value: l.code, label: l.name })),
          ]}
        />
      </Field>
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onDone()}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={createProject.isPending}>
          Create project
        </Button>
      </div>
    </form>
  );
}

function ProjectView({ project, onDeleted }: { project: StudioProject; onDeleted: () => void }) {
  const navigate = useNavigate();
  const meta = useStudioMeta();
  const detail = useStudioProject(project.id);
  const { deleteProject } = useStudioActions();
  const [picked, setPicked] = useState<number[]>([]);
  const [casting, setCasting] = useState(false);
  const clips = useMemo(() => detail.data?.items ?? [], [detail.data]);
  const scenes = useMemo(() => {
    const by = new Map<string, ClipCard[]>();
    for (const c of clips) by.set(c.scene_name, [...(by.get(c.scene_name) ?? []), c]);
    return [...by];
  }, [clips]);
  const first = clips.find((c) => c.id === picked[0]);
  const comparable = (c: ClipCard) =>
    c.score != null &&
    (!first ||
      (c.scene_type === first.scene_type &&
        c.content === first.content &&
        c.media === first.media));
  const toggle = (id: number) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(0, 4)));
  const typeLabel = (id: string) => meta.data?.scene_types.find((t) => t.id === id)?.label ?? id;
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="min-w-0 truncate font-display text-2xl font-semibold text-ink">
          {project.title}
        </h2>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="secondary" onClick={() => setCasting(true)}>
            <UsersRound aria-hidden />
            Cast ({project.cast.length})
          </Button>
          {project.clips === 0 && (
            <IconButton
              label={`Delete ${project.title}`}
              onClick={() =>
                deleteProject.mutate(project.id, {
                  onSuccess: onDeleted,
                  onError: (e) =>
                    toast.error('Not deleted', { description: studioError(e).message }),
                })
              }
            >
              <Trash2 />
            </IconButton>
          )}
        </div>
      </div>
      {meta.data && (
        <AddClip
          project={project}
          meta={meta.data}
          sceneNames={scenes.map(([name]) => name)}
          startOpen={project.clips === 0}
        />
      )}
      {detail.isError ? (
        <EmptyState title="Could not load the clips" description={detail.error.message} />
      ) : !detail.data ? (
        <Skeleton className="mt-6 h-56" />
      ) : (
        scenes.map(([name, takes]) => (
          <section key={name} aria-label={name} className="mt-8">
            <h3 className="flex items-baseline gap-2 text-sm font-semibold text-ink">
              {name}
              <span className="font-normal text-ink-subtle">
                {takes.length} {takes.length === 1 ? 'take' : 'takes'}
              </span>
            </h3>
            <ul className="mt-3 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {takes.map((c) => (
                <ClipTile
                  key={c.id}
                  clip={c}
                  typeLabel={typeLabel(c.scene_type)}
                  picked={picked.includes(c.id)}
                  canPick={comparable(c) && (picked.includes(c.id) || picked.length < 4)}
                  onPick={() => toggle(c.id)}
                />
              ))}
            </ul>
          </section>
        ))
      )}
      {picked.length > 0 && (
        <div
          role="region"
          aria-label="Compare takes"
          className="glass sticky bottom-4 z-sticky mt-8 flex flex-wrap items-center gap-3 rounded-xl px-4 py-3 shadow-3 ring-1 ring-border"
        >
          <p className="text-sm text-ink">
            {picked.length === 1
              ? 'Tick another clip of the same scene type to compare.'
              : `${picked.length} clips ticked`}
          </p>
          <div className="ml-auto flex gap-2">
            <Button size="sm" variant="ghost" onClick={() => setPicked([])}>
              Clear
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={picked.length < 2}
              onClick={() =>
                void navigate({ to: '/studio/compare', search: { clips: picked.join(',') } })
              }
            >
              <GitCompareArrows aria-hidden />
              Compare takes
            </Button>
          </div>
        </div>
      )}
      <Dialog open={casting} onOpenChange={setCasting}>
        <DialogContent
          title="Cast"
          description="Who is in the film and the role they play. Tag a face once in a clip and it is recognised in the next."
          size="lg"
        >
          {casting && meta.data && (
            <CastDialog
              project={project}
              roles={meta.data.roles}
              onDone={() => setCasting(false)}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
