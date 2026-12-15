import { useEffect, useRef } from 'react';

import type { PlayerController } from '@/features/player/controller';
import type { TimelineEngine } from '@/features/timeline/engine';

import { usePanelLayout } from './rail';
import { useScreeningPrefs } from './prefs';

const isTyping = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));

/** Screening Room keys, as listed in the shortcuts dialog and DESIGN.md §7. */
export const SCREENING_SHORTCUTS: [string[], string][] = [
  [['Space'], 'Play / pause'],
  [['J', 'K', 'L'], 'Shuttle back / stop / forward (repeat to speed up)'],
  [[',', '.'], 'Previous / next frame'],
  [['←', '→'], 'Previous / next shot (±5 s without shots)'],
  [['⇧', '←/→'], 'Previous / next scene (±30 s without scenes)'],
  [['S'], 'Split the scene at the playhead'],
  [['⇧', 'S'], 'Merge with the nearer neighbouring scene'],
  [['[', ']'], 'Timeline zoom out / in'],
  [['\\'], 'Fit the whole film'],
  [['<', '>'], 'Slower / faster'],
  [['Home', 'End'], 'Start / end'],
  [['C'], 'Subtitles on / off'],
  [['T'], 'Transcript panel'],
  [['F'], 'Face overlay'],
  [['M'], 'Metrics rail'],
  [['⇧', 'M'], 'Mute'],
  [['W'], 'Theater mode'],
  [['P'], 'Metrics follow (mini player)'],
  [['⇧', 'F'], 'Fullscreen'],
];

export interface ScreeningActions {
  /** Split (S) or merge (⇧S) the scene at the playhead. */
  sceneEdit?: (op: 'split' | 'merge', t: number) => void;
}

export function useScreeningShortcuts(
  player: PlayerController,
  engine: TimelineEngine,
  actions: ScreeningActions = {},
) {
  const actionsRef = useRef(actions);
  useEffect(() => {
    actionsRef.current = actions;
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented || isTyping(e.target)) return;
      if (document.querySelector('[role="dialog"],[role="menu"]')) return;
      // let focused buttons/sliders keep Space/Enter/arrows
      const t = e.target as HTMLElement | null;
      const onControl = !!t?.closest('button,[role="slider"],[role="menuitem"],a');
      const prefs = useScreeningPrefs.getState();
      const k = e.key;
      let handled = true;
      switch (k) {
        case ' ':
          if (onControl && t?.tagName === 'BUTTON') return;
          player.toggle();
          break;
        case 'j':
        case 'k':
        case 'l':
          player.jkl(k);
          break;
        case ',':
          player.stepFrames(-1);
          break;
        case '.':
          player.stepFrames(1);
          break;
        case 'ArrowLeft':
        case 'ArrowRight':
          player.jump(k === 'ArrowLeft' ? -1 : 1, e.shiftKey ? 'scene' : 'shot');
          break;
        case '[':
          engine.zoom(1.6);
          break;
        case ']':
          engine.zoom(1 / 1.6);
          break;
        case '\\':
          engine.fit();
          break;
        case '<':
          player.nudgeRate(-1);
          break;
        case '>':
          player.nudgeRate(1);
          break;
        case 'Home':
          player.seek(0);
          break;
        case 'End':
          player.seek(player.state.duration);
          break;
        case 's':
        case 'S':
          if (!actionsRef.current.sceneEdit) return;
          actionsRef.current.sceneEdit(k === 's' ? 'split' : 'merge', player.now());
          break;
        case 'c':
          prefs.toggle('subtitles');
          break;
        case 'w':
          prefs.toggle('theater');
          break;
        case 'p':
          prefs.toggle('metricsFollow');
          break;
        case 'm':
          prefs.toggle('railOpen');
          break;
        case 'M':
          player.toggleMute();
          break;
        case 'f':
          prefs.set({ overlays: { ...prefs.overlays, faces: !prefs.overlays.faces } });
          break;
        case 'F':
          void player.toggleFullscreen(document.querySelector<HTMLElement>('[data-player-root]'));
          break;
        case 't': {
          const panels = usePanelLayout.getState();
          if ((panels.dock.transcript ?? 'rail') === 'hidden') panels.setDock('transcript', 'rail');
          if (panels.collapsed.transcript) panels.toggle('transcript');
          if (!prefs.railOpen) prefs.set({ railOpen: true });
          requestAnimationFrame(() =>
            document
              .querySelector<HTMLElement>('[data-panel="transcript"] button')
              ?.focus({ preventScroll: false }),
          );
          break;
        }
        default:
          handled = false;
      }
      if (handled) e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [player, engine]);
}
