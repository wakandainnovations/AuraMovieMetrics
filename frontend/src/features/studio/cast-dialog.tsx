import { Plus, X } from 'lucide-react';
import { useState, type FormEvent } from 'react';

import { Button, IconButton, Input, Select } from '@/components/ui';
import {
  studioError,
  useStudioActions,
  type CastInput,
  type StudioMeta,
  type StudioProject,
} from '@/lib/api';

const NO_ROLE = 'none';
const blank = (): CastInput => ({ name: '', character: null, role: null });

export function CastDialog({
  project,
  roles,
  onDone,
}: {
  project: StudioProject;
  roles: StudioMeta['roles'];
  onDone: () => void;
}) {
  const { updateProject } = useStudioActions();
  const [rows, setRows] = useState<CastInput[]>(project.cast.length ? project.cast : [blank()]);
  const [error, setError] = useState<string>();
  const set = (i: number, patch: Partial<CastInput>) =>
    setRows((r) => r.map((x, k) => (k === i ? { ...x, ...patch } : x)));
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await updateProject.mutateAsync({
        id: project.id,
        cast: rows
          .filter((r) => r.name.trim())
          .map(({ person_id, name, character, role }) => ({
            ...(person_id != null ? { person_id } : {}),
            name: name.trim(),
            character: character?.trim() || null,
            role,
          })),
      });
      onDone();
    } catch (err) {
      setError(studioError(err).message);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      <ul className="space-y-2">
        {rows.map((r, i) => (
          <li key={i} className="grid grid-cols-[1fr_1fr_10rem_auto] items-center gap-2">
            <Input
              aria-label={`Actor ${i + 1}`}
              placeholder="Actor"
              value={r.name}
              onChange={(e) => set(i, { name: e.target.value })}
              autoComplete="off"
            />
            <Input
              aria-label={`Character ${i + 1}`}
              placeholder="Character"
              value={r.character ?? ''}
              onChange={(e) => set(i, { character: e.target.value })}
              autoComplete="off"
            />
            <Select
              label={`Role ${i + 1}`}
              value={r.role ?? NO_ROLE}
              onValueChange={(v) => set(i, { role: v === NO_ROLE ? null : v })}
              options={[
                { value: NO_ROLE, label: 'No role' },
                ...roles.map((x) => ({ value: x.id, label: x.label })),
              ]}
            />
            <IconButton
              label={`Remove ${r.name || `row ${i + 1}`}`}
              onClick={() => setRows((x) => x.filter((_, k) => k !== i))}
            >
              <X />
            </IconButton>
          </li>
        ))}
      </ul>
      <Button size="sm" variant="ghost" onClick={() => setRows((r) => [...r, blank()])}>
        <Plus aria-hidden />
        Add a person
      </Button>
      {error && (
        <p role="alert" className="text-sm text-bad">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2 border-t border-border pt-4">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={updateProject.isPending}>
          Save cast
        </Button>
      </div>
    </form>
  );
}
