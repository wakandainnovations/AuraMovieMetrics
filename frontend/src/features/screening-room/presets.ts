import { AudioLines, Eye, LayoutDashboard, Music, ScanFace, type LucideIcon } from 'lucide-react';

import { usePanelLayout } from './rail';
import { useScreeningPrefs, type PresetId, type PresetPrefs } from './prefs';

/* Screening Room presets (P16). A preset is a starting layout: which rail panels and timeline
 * tracks show, whether the full timeline or the slim emotion ribbon sits under the picture, and
 * the HUD / face overlay. Every preset then remembers the user's own changes (the rail layout in
 * `amm-panels`, the timeline in `amm-timeline-<ns>`, the rest in `amm-screening`). */

export interface Preset {
  id: PresetId;
  label: string;
  icon: LucideIcon;
  /** Digit that selects it. */
  key: string;
  description: string;
  /** Rail panels in order; null = every panel at its own default dock. */
  panels: string[] | null;
  /** Timeline tracks shown by default, in order; null = all (the user's Analyze layout). */
  tracks: string[] | null;
  timeline: 'full' | 'ribbon';
  defaults: PresetPrefs;
}

export const PRESETS: readonly Preset[] = [
  {
    id: 'watch',
    label: 'Watch',
    icon: Eye,
    key: '1',
    description: 'Just the film: video, a slim emotion ribbon and subtitles',
    panels: [],
    tracks: null,
    timeline: 'ribbon',
    defaults: { railOpen: false, timelineHeight: 0, hud: true, faces: false },
  },
  {
    id: 'analyze',
    label: 'Analyze',
    icon: LayoutDashboard,
    key: '2',
    description: 'Every panel in the rail and the full multi-track timeline',
    panels: null,
    tracks: null,
    timeline: 'full',
    defaults: { railOpen: true, timelineHeight: 300, hud: false, faces: false },
  },
  {
    id: 'audio',
    label: 'Audio',
    icon: AudioLines,
    key: '3',
    description: 'Sound-first: stem mixer, audio classes, loudness, score cues and drops',
    panels: ['audio', 'emotion', 'moments', 'transcript'],
    tracks: ['scenes', 'waveform', 'audio-classes', 'audio-loudness', 'audio-music-energy', 'bgm-cues', 'audio-events', 'speakers', 'songs', 'emotion-stream'], // prettier-ignore
    timeline: 'full',
    defaults: { railOpen: true, timelineHeight: 340, hud: false, faces: false },
  },
  {
    id: 'songs',
    label: 'Songs',
    icon: Music,
    key: '4',
    description: 'Karaoke lyrics with the song on screen and its scores',
    panels: ['song', 'lyrics', 'audio', 'moments'],
    tracks: ['songs', 'scenes', 'filmstrip', 'waveform', 'audio-music-energy', 'bgm-cues', 'audience-engagement', 'emotion-stream'], // prettier-ignore
    timeline: 'full',
    defaults: { railOpen: true, timelineHeight: 280, hud: false, faces: false },
  },
  {
    id: 'faces',
    label: 'Faces',
    icon: ScanFace,
    key: '5',
    description: 'Face boxes on the picture, who is on screen and who is speaking',
    panels: ['onscreen', 'transcript', 'emotion', 'scene'],
    tracks: ['scenes', 'filmstrip', 'presence', 'speakers', 'emotion-stream', 'audience-engagement'], // prettier-ignore
    timeline: 'full',
    defaults: { railOpen: true, timelineHeight: 260, hud: true, faces: true },
  },
];

export const PRESET_BY_ID = Object.fromEntries(PRESETS.map((p) => [p.id, p])) as Record<
  PresetId,
  Preset
>;

export const isPresetId = (v: unknown): v is PresetId => typeof v === 'string' && v in PRESET_BY_ID;

/** Timeline layout namespace: Analyze keeps the pre-P16 `screening` layout. */
export const timelineNs = (id: PresetId) => (id === 'analyze' ? 'screening' : `screening-${id}`);

/** The parts of the prefs a preset owns, as they are now. */
function snapshot(): PresetPrefs {
  const s = useScreeningPrefs.getState();
  return {
    railOpen: s.railOpen,
    timelineHeight: s.timelineHeight,
    hud: s.hud,
    faces: !!s.overlays.faces,
  };
}

/** Switch preset: remember the current one's view, load the next one's (saved, else defaults). */
export function applyPreset(id: PresetId): void {
  const prefs = useScreeningPrefs.getState();
  const next = PRESET_BY_ID[id];
  const saved = { ...prefs.presetPrefs, [prefs.preset]: snapshot() };
  const p = saved[id] ?? next.defaults;
  prefs.set({
    preset: id,
    presetPrefs: saved,
    railOpen: p.railOpen,
    timelineHeight: next.timeline === 'ribbon' ? prefs.timelineHeight : p.timelineHeight || next.defaults.timelineHeight, // prettier-ignore
    hud: p.hud,
    overlays: { ...prefs.overlays, faces: p.faces },
    theater: false,
    metricsFollow: false,
  });
  usePanelLayout.getState().switchTo(id, next.panels);
}

/** Back to the preset's defaults (rail, timeline tracks and view). */
export function resetPreset(id: PresetId, resetTimeline: () => void): void {
  const prefs = useScreeningPrefs.getState();
  const { [id]: _drop, ...rest } = prefs.presetPrefs;
  prefs.set({ presetPrefs: rest });
  const d = PRESET_BY_ID[id].defaults;
  prefs.set({
    railOpen: d.railOpen,
    hud: d.hud,
    overlays: { ...prefs.overlays, faces: d.faces },
    ...(d.timelineHeight ? { timelineHeight: d.timelineHeight } : {}),
  });
  usePanelLayout.getState().reset();
  resetTimeline();
}
