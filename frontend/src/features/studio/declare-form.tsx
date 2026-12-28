import { useState, type FormEvent } from 'react';

import { Button, Field, Input, Select } from '@/components/ui';
import {
  studioError,
  useStudioActions,
  type ClipContent,
  type ClipDetail,
  type StudioMeta,
} from '@/lib/api';

import { CONTENT_LABEL } from './labels';

export function DeclareForm({
  clip,
  meta,
  onDone,
}: {
  clip: ClipDetail;
  meta: StudioMeta;
  onDone: () => void;
}) {
  const { updateClip } = useStudioActions();
  const [content, setContent] = useState<ClipContent>(clip.content);
  const [type, setType] = useState(clip.scene_type);
  const [emotion, setEmotion] = useState<string>(clip.intended_emotion ?? 'none');
  const [scene, setScene] = useState(clip.scene_name);
  const [notes, setNotes] = useState(clip.notes ?? '');
  const [error, setError] = useState<string>();
  const types = meta.scene_types.filter(
    (t) => content !== 'song' || meta.song_types.includes(t.id),
  );
  const shown = types.some((t) => t.id === type) ? type : (types[0]?.id ?? '');
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await updateClip.mutateAsync({
        id: clip.id,
        content,
        scene_type: shown,
        scene_name: scene,
        intended_emotion: emotion === 'none' ? null : emotion,
        notes: notes.trim() || null,
      });
      onDone();
    } catch (err) {
      setError(studioError(err).message);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      <Field id="edit-scene" label="Scene name">
        <Input id="edit-scene" value={scene} onChange={(e) => setScene(e.target.value)} />
      </Field>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field id="edit-content" label="What it is">
          <Select
            id="edit-content"
            className="w-full"
            value={content}
            onValueChange={setContent}
            options={(['scene', 'song', 'bgm'] as const)
              .filter((c) => !(clip.media === 'audio' && c === 'scene'))
              .map((c) => ({ value: c, label: CONTENT_LABEL[c] }))}
          />
        </Field>
        <Field id="edit-type" label={content === 'bgm' ? 'Written for' : 'Scene type'}>
          <Select
            id="edit-type"
            className="w-full"
            value={shown}
            onValueChange={setType}
            options={types.map((t) => ({ value: t.id, label: t.label }))}
          />
        </Field>
      </div>
      <Field id="edit-emotion" label="Audience should feel">
        <Select
          id="edit-emotion"
          className="w-full"
          value={emotion}
          onValueChange={setEmotion}
          options={[
            { value: 'none', label: 'Not set' },
            ...meta.emotions.map((x) => ({ value: x.id as string, label: x.label })),
          ]}
        />
      </Field>
      <Field id="edit-notes" label="Note for the feedback">
        <Input id="edit-notes" value={notes} onChange={(e) => setNotes(e.target.value)} />
      </Field>
      {error && (
        <p role="alert" className="text-sm text-bad">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={updateClip.isPending}>
          Save
        </Button>
      </div>
    </form>
  );
}
