import {
  Gauge,
  Keyboard,
  Link2,
  MessageSquarePlus,
  MoreHorizontal,
  RotateCcw,
  Share2,
} from 'lucide-react';
import { useRef, useState, type KeyboardEvent } from 'react';

import {
  Kbd,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  MenuTrigger,
} from '@/components/ui';
import { usePlayer } from '@/features/player/context';
import { buildIntervalIndex, itemAt } from '@/features/timeline/math';
import { timelineLayoutStore } from '@/features/timeline/layout-store';
import { useSegments, type Segment } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatTimecode } from '@/lib/format';
import { useUiStore } from '@/lib/store';

import { screeningLink, shareLink } from './deep-links';
import { PRESETS, applyPreset, resetPreset, timelineNs } from './presets';
import { useScreeningPrefs } from './prefs';

/* The Screening Room's slim toolbar (P16): layout presets as a segmented control (1–5), the
 * live-HUD and feedback-mode toggles, sharing (a link to this moment / scene / song), reset and
 * the shortcut help. */

export function RoomToolbar({ movieId }: { movieId: number }) {
  const preset = useScreeningPrefs((s) => s.preset);
  const hud = useScreeningPrefs((s) => s.hud);
  const feedback = useScreeningPrefs((s) => s.feedback);
  const toggle = useScreeningPrefs((s) => s.toggle);
  const groupRef = useRef<HTMLDivElement>(null);

  // radiogroup: arrows move the selection (and focus), Home/End jump
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = PRESETS.findIndex((p) => p.id === preset);
    const j =
      e.key === 'ArrowRight' || e.key === 'ArrowDown' ? (i + 1) % PRESETS.length
      : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? (i - 1 + PRESETS.length) % PRESETS.length
      : e.key === 'Home' ? 0
      : e.key === 'End' ? PRESETS.length - 1
      : -1; // prettier-ignore
    const next = PRESETS[j];
    if (!next) return;
    e.preventDefault();
    applyPreset(next.id);
    groupRef.current?.querySelectorAll<HTMLElement>('[role=radio]')[j]?.focus();
  };

  return (
    <div className="flex h-9 shrink-0 items-center gap-2" data-testid="room-toolbar">
      <div
        ref={groupRef}
        role="radiogroup"
        aria-label="Layout preset"
        onKeyDown={onKey}
        className="relative flex items-center gap-0.5 rounded-xl bg-surface-1 p-0.5 ring-1 ring-border"
      >
        {PRESETS.map((p) => {
          const on = p.id === preset;
          const Icon = p.icon;
          return (
            <button
              key={p.id}
              type="button"
              role="radio"
              aria-checked={on}
              tabIndex={on ? 0 : -1}
              title={`${p.description} (${p.key})`}
              onClick={() => applyPreset(p.id)}
              data-preset={p.id}
              className={cn(
                'flex h-7 items-center gap-1.5 rounded-[10px] px-2.5 text-xs font-medium transition-[background-color,color,box-shadow] duration-base ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg',
                on
                  ? 'bg-surface-3 text-ink shadow-1'
                  : 'text-ink-muted hover:bg-surface-2 hover:text-ink',
              )}
            >
              <Icon aria-hidden className={cn('size-3.5', on && 'text-accent-fg')} />
              {p.label}
              <span aria-hidden className="hidden font-mono text-[10px] text-ink-subtle xl:inline">
                {p.key}
              </span>
            </button>
          );
        })}
      </div>

      <span className="flex-1" />

      <ToggleButton on={hud} onClick={() => toggle('hud')} icon={Gauge} label="HUD" kbd="H" title="Live HUD over the video" />
      <ToggleButton on={feedback} onClick={() => toggle('feedback')} icon={MessageSquarePlus} label="Rate" kbd="R" title="Feedback mode: rate the scene's emotion yourself" />
      <ShareMenu movieId={movieId} />
      <Menu>
        <MenuTrigger asChild>
          <button type="button" aria-label="Layout options" className={iconBtn}>
            <MoreHorizontal aria-hidden className="size-4" />
          </button>
        </MenuTrigger>
        <MenuContent align="end">
          <MenuLabel>{PRESETS.find((p) => p.id === preset)?.label} preset</MenuLabel>
          <MenuItem
            icon={<RotateCcw />}
            onSelect={() => resetPreset(preset, () => timelineLayoutStore(timelineNs(preset)).getState().reset())}
          >
            Reset this layout
          </MenuItem>
        </MenuContent>
      </Menu>
      <button
        type="button"
        aria-label="Keyboard shortcuts (?)"
        title="Keyboard shortcuts (?)"
        onClick={() => useUiStore.getState().setShortcutsOpen(true)}
        className={iconBtn}
      >
        <Keyboard aria-hidden className="size-4" />
      </button>
    </div>
  ); // prettier-ignore
}

const iconBtn =
  'grid size-8 place-items-center rounded-lg text-ink-muted transition-colors duration-fast hover:bg-surface-2 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg';

function ToggleButton({
  on,
  onClick,
  icon: Icon,
  label,
  kbd,
  title,
}: {
  on: boolean;
  onClick: () => void;
  icon: typeof Gauge;
  label: string;
  kbd: string;
  title: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      title={`${title} (${kbd})`}
      className={cn(
        'flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium ring-1 transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg',
        on
          ? 'bg-accent/15 text-accent-fg ring-accent/40'
          : 'text-ink-muted ring-border hover:bg-surface-2 hover:text-ink',
      )}
    >
      <Icon aria-hidden className="size-3.5" />
      {label}
      <Kbd className="hidden xl:inline-flex">{kbd}</Kbd>
    </button>
  );
}

function ShareMenu({ movieId }: { movieId: number }) {
  const scenes = useSegments(movieId, 'scene').data?.items;
  const songs = useSegments(movieId, 'song').data?.items;
  return (
    <Menu>
      <MenuTrigger asChild>
        <button
          type="button"
          className="flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-ink-muted transition-colors duration-fast hover:bg-surface-2 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
        >
          <Share2 aria-hidden className="size-3.5" /> Share
        </button>
      </MenuTrigger>
      <MenuContent align="end">
        <ShareItems movieId={movieId} scenes={scenes} songs={songs} />
      </MenuContent>
    </Menu>
  );
}

function ShareItems({
  movieId,
  scenes,
  songs,
}: {
  movieId: number;
  scenes: Segment[] | undefined;
  songs: Segment[] | undefined;
}) {
  const player = usePlayer();
  // the menu content mounts when it opens: this is the time you are sharing
  const [t] = useState(() => player.now());
  const preset = useScreeningPrefs((s) => s.preset);
  const si = scenes?.length ? itemAt(buildIntervalIndex(scenes), t) : -1;
  const gi = songs?.length ? itemAt(buildIntervalIndex(songs), t) : -1;
  const scene = si >= 0 ? scenes?.[si] : undefined;
  const song = gi >= 0 ? songs?.[gi] : undefined;
  return (
    <>
      <MenuLabel>Copy a link</MenuLabel>
      <MenuItem icon={<Link2 />} onSelect={() => void shareLink(screeningLink(movieId, { t }), formatTimecode(t))}>
        This moment · {formatTimecode(t)}
      </MenuItem>
      {scene && typeof scene.data.idx === 'number' && (
        <MenuItem icon={<Link2 />} onSelect={() => void shareLink(screeningLink(movieId, { scene: (scene.data.idx as number) + 1 }), `scene ${(scene.data.idx as number) + 1}`)}>
          This scene · Scene {(scene.data.idx as number) + 1}
        </MenuItem>
      )}
      {song && typeof song.data.idx === 'number' && (
        <MenuItem icon={<Link2 />} onSelect={() => void shareLink(screeningLink(movieId, { song: (song.data.idx as number) + 1, preset: 'songs' }), song.label ?? 'the song')}>
          This song · {song.label}
        </MenuItem>
      )}
      <MenuSeparator />
      <MenuItem icon={<Link2 />} onSelect={() => void shareLink(screeningLink(movieId, { t, preset }), `${formatTimecode(t)} in this layout`)}>
        This moment, in this layout
      </MenuItem>
    </>
  ); // prettier-ignore
}
