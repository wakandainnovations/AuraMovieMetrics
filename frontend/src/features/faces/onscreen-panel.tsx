import { AudioLines, ScanFace, Star, Users } from 'lucide-react';
import { useEffect, useMemo } from 'react';

import { Badge } from '@/components/ui';
import { characterColor, LEAD_ROLE_LABEL } from '@/design/characters';
import { usePlaybackDerived, usePlayer } from '@/features/player/context';
import { PanelEmpty } from '@/features/screening-room/rail';
import { useScreening } from '@/features/screening-room/context';
import { buildIntervalIndex, visibleRange, type IntervalIndex } from '@/features/timeline/math';
import {
  useCharacters,
  useSegments,
  useTranscript,
  type Character,
  type Segment,
  type Utterance,
} from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatSpan, formatTimecode } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { faceBoxes, shortLabel } from './face-overlay';

export interface OnScreenNow {
  /** Characters on screen, best-ranked first, with the start of the track that shows them. */
  characters: { id: number; since: number }[];
  /** Face tracks on screen that belong to no character (extras, unclustered). */
  others: number;
  faces: number;
  /** P10: characters whose face is seen speaking now. */
  speaking: number[];
  /** P10: the character speaking the current line while their face is not on screen. */
  offscreen: number | null;
}

/** The dialogue line at t (binary search over lines sorted by start). */
export function lineAt(lines: Utterance[], t: number): Utterance | null {
  let lo = 0;
  let hi = lines.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid]!.start_s <= t) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  const u = ans >= 0 ? lines[ans]! : null;
  return u && u.end_s > t ? u : null;
}

/** Who is on screen at t, from the face-track segments (pure; the panel polls it at 4 Hz). */
export function onScreenAt(
  items: Segment[],
  index: IntervalIndex,
  t: number,
  rank: Map<number, number>,
): OnScreenNow {
  const [lo, hi] = visibleRange(index, t, t);
  const since = new Map<number, number>();
  let faces = 0;
  let others = 0;
  for (let i = lo; i < hi; i++) {
    const s = items[i]!;
    if (!(s.start_s <= t && s.end_s > t)) continue;
    faces++;
    const cid = typeof s.data.character_id === 'number' ? s.data.character_id : null;
    if (cid == null || !rank.has(cid)) {
      others++;
      continue;
    }
    since.set(cid, Math.min(since.get(cid) ?? Infinity, s.start_s));
  }
  const characters = [...since.entries()]
    .map(([id, from]) => ({ id, since: from }))
    .sort((a, b) => (rank.get(a.id) ?? 1e9) - (rank.get(b.id) ?? 1e9));
  return { characters, faces, others, speaking: [], offscreen: null };
}

/** Adds who is speaking: faces seen speaking (active speaker), and the current line's named
 * speaker when their face is not on screen (a voice-over, the other side of a phone call). */
export function withSpeaking(
  now: OnScreenNow,
  speakingFaces: Set<number>,
  line: Utterance | null,
): OnScreenNow {
  const on = new Set(now.characters.map((c) => c.id));
  const speaking = now.characters.filter((c) => speakingFaces.has(c.id)).map((c) => c.id);
  const cid = line?.character_id ?? null;
  const offscreen = cid != null && !on.has(cid) ? cid : null;
  return { ...now, speaking, offscreen };
}

const sameNow = (a: OnScreenNow, b: OnScreenNow) =>
  a.faces === b.faces &&
  a.others === b.others &&
  a.characters.length === b.characters.length &&
  a.characters.every((c, i) => c.id === b.characters[i]?.id) &&
  a.offscreen === b.offscreen &&
  a.speaking.length === b.speaking.length &&
  a.speaking.every((c, i) => c === b.speaking[i]);

export function OnScreenPanel() {
  const { movieId } = useScreening();
  const player = usePlayer();
  const theme = useTheme();
  const tracks = useSegments(movieId, 'face_track');
  const chars = useCharacters(movieId);
  const byId = useMemo(
    () => new Map((chars.data?.characters ?? []).map((c) => [c.id, c])),
    [chars.data],
  );
  const rank = useMemo(
    () => new Map([...byId.values()].map((c) => [c.id, c.lead_rank ?? 1e6])),
    [byId],
  );
  const items = tracks.data?.items;
  const index = useMemo(() => buildIntervalIndex(items ?? []), [items]);
  const transcript = useTranscript(movieId);
  const lines = useMemo(
    () => (transcript.data?.items ?? []).filter((u) => u.kind === 'dialogue'),
    [transcript.data],
  );
  useEffect(() => {
    // the face overlay asks who the transcript says is talking (see FaceBoxStore.speakingAt)
    faceBoxes.lineSpeaker = (t) => lineAt(lines, t)?.character_id ?? null;
    return () => {
      faceBoxes.lineSpeaker = null;
    };
  }, [lines]);
  const now = usePlaybackDerived(
    (t) => {
      faceBoxes.ensure(t);
      return withSpeaking(onScreenAt(items ?? [], index, t, rank), faceBoxes.speakingAt(t),
                          lineAt(lines, t)); // prettier-ignore
    },
    4,
    [items, index, rank, lines],
    sameNow,
  );
  const speaking = new Set(now.speaking);
  const off = now.offscreen != null ? byId.get(now.offscreen) : undefined;

  if (tracks.isLoading || chars.isLoading)
    return <p className="text-xs text-ink-subtle">Loading faces…</p>;
  if (!items?.length)
    return (
      <PanelEmpty icon={Users} prompt="P09 (faces)">
        Faces on screen with names and lead badges. Run the faces stages to fill this panel.
      </PanelEmpty>
    );

  return (
    <div className="space-y-3" aria-live="polite" aria-atomic="false">
      <div className="flex items-center justify-between gap-2">
        <p className="text-2xs uppercase tracking-wider text-ink-subtle">On screen now</p>
        <p className="font-mono text-xs tabular-nums text-ink-muted" data-testid="face-count">
          <ScanFace aria-hidden className="mr-1 inline size-3.5" />
          {now.faces} {now.faces === 1 ? 'face' : 'faces'}
        </p>
      </div>
      {now.characters.length === 0 && now.faces === 0 && (
        <p className="text-xs text-ink-subtle">Nobody on screen.</p>
      )}
      <ul className="space-y-1.5" aria-label="Characters on screen">
        {now.characters.map(({ id, since }) => {
          const c = byId.get(id);
          return c ? (
            <CharacterRow
              key={id}
              c={c}
              since={since}
              color={characterColor(c.lead_rank, theme)}
              speaking={speaking.has(id)}
              onSeek={() => player.seek(since)}
            />
          ) : null;
        })}
      </ul>
      {off && (
        <div>
          <p className="mb-1 text-2xs uppercase tracking-wider text-ink-subtle">
            Speaking off screen
          </p>
          <ul aria-label="Speaking off screen">
            <CharacterRow
              c={off}
              since={null}
              color={characterColor(off.lead_rank, theme)}
              speaking
              onSeek={() => undefined}
            />
          </ul>
        </div>
      )}
      {now.others > 0 && (
        <p className="text-xs text-ink-muted">
          + {now.others} other {now.others === 1 ? 'face' : 'faces'} (extras or unidentified)
        </p>
      )}
    </div>
  );
}

function CharacterRow({
  c,
  since,
  color,
  speaking = false,
  onSeek,
}: {
  c: Character;
  since: number | null;
  color: string;
  speaking?: boolean;
  onSeek: () => void;
}) {
  const name = shortLabel(c);
  const actor = c.person && c.person.name !== name ? c.person.name : null;
  const photo = c.thumb_url ?? c.person?.photo_url ?? null;
  return (
    <li>
      <button
        type="button"
        onClick={onSeek}
        className="flex w-full items-center gap-2.5 rounded-md p-1 text-left hover:bg-surface-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
        aria-label={`${name}${speaking ? ', speaking now' : ''}`}
        disabled={since == null}
        title={
          since != null
            ? `On screen since ${formatTimecode(since)}: click to jump there. ${c.rationale ?? ''}`
            : (c.rationale ?? undefined)
        }
      >
        <span className={cn('relative shrink-0 rounded-md', speaking && 'animate-speak-pulse')}>
          {photo ? (
            <img
              src={photo}
              alt=""
              className="size-10 rounded-md object-cover"
              style={{ boxShadow: `0 0 0 2px ${color}` }}
            />
          ) : (
            <span
              className="grid size-10 place-items-center rounded-md bg-surface-2 text-ink-subtle"
              style={{ boxShadow: `0 0 0 2px ${color}` }}
            >
              <Users aria-hidden className="size-4" />
            </span>
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-1.5">
            <span className="truncate text-sm font-medium text-ink">{name}</span>
            {c.is_lead && (
              <Badge tone="accent" size="sm" className="gap-0.5 px-1.5">
                <Star aria-hidden className="size-2.5" />
                {LEAD_ROLE_LABEL[c.lead_role ?? 'lead'] ?? 'Lead'}
              </Badge>
            )}
            {speaking && (
              <Badge tone="info" size="sm" className="gap-0.5 px-1.5" data-testid="speaking-badge">
                <AudioLines aria-hidden className="size-2.5" />
                speaking
              </Badge>
            )}
          </span>
          <span className="block truncate text-2xs text-ink-subtle">
            {actor ? `${actor} · ` : ''}
            {formatSpan(c.screen_time_s)} face on screen
            {c.shot_time_s != null ? ` (${formatSpan(c.shot_time_s)} in shot)` : ''}
            {c.lead_rank ? ` · #${c.lead_rank}` : ''}
          </span>
          {c.dialogue?.lines ? (
            <span className="block truncate text-2xs text-ink-subtle" data-testid="dialogue-stat">
              {formatSpan(c.dialogue_s ?? 0)} dialogue · {c.dialogue.lines}{' '}
              {c.dialogue.lines === 1 ? 'line' : 'lines'}
              {c.dialogue.wpm && (c.dialogue_s ?? 0) >= 30
                ? ` · ${Math.round(c.dialogue.wpm)} wpm`
                : ''}
            </span>
          ) : null}
        </span>
      </button>
    </li>
  );
}
