/**
 * Who is speaking (P10): the speaker chip of a transcript line (avatar, name, character, actor)
 * and its click-to-reassign popover. A reassignment is stored as an annotation and applied to
 * every line of the voice cluster (default) or to this line only; the server re-derives the
 * speakers and characters at once, and the change can be undone from the toast.
 */
import { Search, UserRoundX, UserRoundPlus } from 'lucide-react';
import { useMemo, useRef, useState, type ReactNode } from 'react';

import { Avatar, Popover, PopoverContent, PopoverTrigger, inputBase, toast } from '@/components/ui';
import { shortLabelOf } from '@/design/characters';
import {
  ApiError,
  speakerName,
  useCharacters,
  useSpeakerEditing,
  type Character,
  type SpeakerEditBody,
  type Utterance,
} from '@/lib/api';
import { cn } from '@/lib/cn';

const SOURCE_TEXT: Record<string, string> = {
  visual: 'seen speaking',
  line: 'seen speaking this line',
  voice: 'voice match (off screen)',
  manual: 'set by hand',
  none: 'not identified',
};

/** "Leela · Keerthy Suresh", or the voice cluster for an unnamed voice. */
export function speakerTitle(u: Utterance, c: Character | undefined) {
  if (c) {
    const name = shortLabelOf(c);
    return { name, sub: c.person && c.person.name !== name ? c.person.name : null };
  }
  const name = speakerName(u);
  return { name: name ?? 'Unknown', sub: u.speaker_key ? null : 'unknown voice' };
}

export function speakerTooltip(u: Utterance): string {
  const parts = [
    u.speaker ? `Voice ${u.speaker}` : null,
    u.speaker_source ? SOURCE_TEXT[u.speaker_source] : null,
    u.speaker_confidence != null ? `${Math.round(u.speaker_confidence * 100)}% sure` : null,
  ].filter(Boolean);
  return [parts.join(' · '), u.speaker_rationale, 'Click to change who is speaking']
    .filter(Boolean)
    .join('\n');
}

interface ChipProps {
  movieId: number;
  u: Utterance;
  c: Character | undefined;
  color: string;
  /** compact: the avatar only (lines after the first of a run). */
  compact?: boolean;
  clusterLines: number;
}

export function SpeakerChip({ movieId, u, c, color, compact = false, clusterLines }: ChipProps) {
  const [open, setOpen] = useState(false);
  const { name, sub } = speakerTitle(u, c);
  const unsure = u.speaker_confidence != null && u.speaker_confidence < 0.6;
  const photo = c?.thumb_url ?? c?.person?.photo_url ?? null;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          title={speakerTooltip(u)}
          data-testid="speaker-chip"
          className={cn(
            'flex min-w-0 items-center gap-2 rounded-md text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
            compact ? 'opacity-0 hover:opacity-100 focus-visible:opacity-100 group-hover:opacity-60' : 'pr-1 hover:bg-surface-2',
          )} // prettier-ignore
        >
          <span aria-hidden className="rounded-full" style={{ boxShadow: `0 0 0 2px ${color}` }}>
            <Avatar name={name} src={photo} size={compact ? 20 : 26} />
          </span>
          {/* the visible text is the accessible name (WCAG 2.5.3 label in name); the colour
              stays on the avatar ring, the name is ink so it holds AA in both themes */}
          {compact ? (
            <span className="sr-only">{name}</span>
          ) : (
            <span className="min-w-0">
              <span className="block truncate text-xs font-semibold text-ink">
                {name}
                {unsure && (
                  <>
                    <span aria-hidden className="ml-0.5 text-ink-subtle">?</span>
                    <span className="sr-only"> (unsure)</span>
                  </>
                )}
              </span>
              {sub && (
                <span className="block truncate text-2xs text-ink-subtle">
                  <span className="sr-only">, </span>
                  {sub}
                </span>
              )}
            </span>
          )}
          <span className="sr-only">: change who is speaking</span>
        </button>
      </PopoverTrigger>
      {open && (
        <ReassignPopover movieId={movieId} u={u} current={c} clusterLines={clusterLines}
                         onDone={() => setOpen(false)} />
      )}
    </Popover>
  ); // prettier-ignore
}

function ReassignPopover({
  movieId,
  u,
  current,
  clusterLines,
  onDone,
}: {
  movieId: number;
  u: Utterance;
  current: Character | undefined;
  clusterLines: number;
  onDone: () => void;
}) {
  const chars = useCharacters(movieId);
  const { create, undo } = useSpeakerEditing(movieId);
  const [q, setQ] = useState('');
  const [scope, setScope] = useState<'cluster' | 'line'>(u.speaker ? 'cluster' : 'line');
  const inputRef = useRef<HTMLInputElement>(null);
  const list = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (chars.data?.characters ?? [])
      .filter((c) => !needle || [c.name, c.label, c.person?.name].some((x) => x?.toLowerCase().includes(needle)))
      .slice(0, 12); // prettier-ignore
  }, [chars.data, q]);
  const newName = q.trim();

  const submit = (target: Omit<SpeakerEditBody, 'utterance_id' | 'scope'>, label: string) => {
    create.mutate(
      { utterance_id: u.id, scope, ...target },
      {
        onSuccess: (r) => {
          onDone();
          toast.success(r.edit.summary ?? `Speaker set to ${label}`, {
            description: r.edit.lines ? `${r.edit.lines} line${r.edit.lines === 1 ? '' : 's'} updated` : undefined,
            action: { label: 'Undo', onClick: () => undo.mutate(r.edit.id) },
          }); // prettier-ignore
        },
        onError: (e) =>
          toast.error('Could not change the speaker', {
            description: e instanceof ApiError ? e.message : String(e),
          }),
      },
    );
  };

  return (
    <PopoverContent className="w-80 p-3" aria-label="Change who is speaking"
                    onOpenAutoFocus={(e) => { e.preventDefault(); inputRef.current?.focus(); }}>
      <p className="mb-2 text-xs font-medium text-ink">Who is speaking?</p>
      {u.speaker && (
        <div role="radiogroup" aria-label="Apply to" className="mb-2 flex rounded-lg bg-surface-2 p-0.5 text-2xs">
          {(['cluster', 'line'] as const).map((s) => (
            <button key={s} type="button" role="radio" aria-checked={scope === s}
                    onClick={() => setScope(s)}
                    className={cn('flex-1 rounded-md px-2 py-1 font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
                                  scope === s ? 'bg-surface-3 text-ink' : 'text-ink-muted hover:text-ink')}>
              {s === 'cluster' ? `All ${clusterLines} lines of ${u.speaker}` : 'Just this line'}
            </button>
          ))}
        </div>
      )}
      <div className="relative mb-2">
        <Search aria-hidden className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-ink-subtle" />
        <input ref={inputRef} type="search" value={q} onChange={(e) => setQ(e.target.value)}
               onKeyDown={(e) => {
                 if (e.key === 'Enter' && list[0]) submit({ character_id: list[0].id }, shortLabelOf(list[0]));
               }}
               placeholder="Find a character or type a new name" aria-label="Find a character"
               className={cn(inputBase, 'h-8 pl-7 text-xs')} />
      </div>
      <ul aria-label="Characters" className="max-h-56 space-y-0.5 overflow-y-auto">
        {list.map((c) => (
          <li key={c.id}>
            <Option onClick={() => submit({ character_id: c.id }, shortLabelOf(c))}
                    disabled={create.isPending} active={c.id === current?.id}
                    icon={<Avatar name={shortLabelOf(c)} src={c.thumb_url ?? c.person?.photo_url ?? null} size={22} />}>
              <span className="truncate">{shortLabelOf(c)}</span>
              {c.person && c.person.name !== shortLabelOf(c) && (
                <span className="truncate text-2xs text-ink-subtle">{c.person.name}</span>
              )}
            </Option>
          </li>
        ))}
        {newName && !list.some((c) => shortLabelOf(c).toLowerCase() === newName.toLowerCase()) && (
          <li>
            <Option onClick={() => submit({ name: newName }, newName)} disabled={create.isPending}
                    icon={<UserRoundPlus aria-hidden className="size-4 text-ink-muted" />}>
              <span className="truncate">Name this voice “{newName}”</span>
            </Option>
          </li>
        )}
        <li>
          <Option onClick={() => submit({ unresolved: true }, 'nobody')} disabled={create.isPending}
                  icon={<UserRoundX aria-hidden className="size-4 text-ink-muted" />}>
            <span>Nobody (leave unresolved)</span>
          </Option>
        </li>
      </ul>
      {u.speaker_rationale && (
        <p className="mt-2 border-t border-border pt-2 text-2xs text-ink-subtle">{u.speaker_rationale}</p>
      )}
    </PopoverContent>
  ); // prettier-ignore
}

function Option({
  children,
  icon,
  onClick,
  disabled,
  active = false,
}: {
  children: ReactNode;
  icon: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  active?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-current={active || undefined}
      className={cn(
        'flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left text-xs hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-50',
        active && 'bg-accent/10',
      )}
    >
      <span className="shrink-0">{icon}</span>
      <span className="flex min-w-0 flex-1 flex-col">{children}</span>
    </button>
  );
}
