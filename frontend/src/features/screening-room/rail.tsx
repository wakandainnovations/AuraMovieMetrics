import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  EyeOff,
  MoreHorizontal,
  PanelBottom,
  PanelRight,
  Plus,
  type LucideIcon,
} from 'lucide-react';
import { useSyncExternalStore, type ComponentType } from 'react';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

import {
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  MenuTrigger,
} from '@/components/ui';
import { cn } from '@/lib/cn';

/* ---------------------------------------------------------------------------------------------
 * Dockable panels. A panel registers once (id, title, icon, component); the user docks it in the
 * right rail or the bottom dock (beside the timeline), reorders, collapses or hides it. Each panel
 * reads time through `usePlaybackTime(hz)` at its own throttled rate.
 * ------------------------------------------------------------------------------------------- */

export type Dock = 'rail' | 'bottom' | 'hidden';

export interface PanelDef {
  id: string;
  title: string;
  icon: LucideIcon;
  component: ComponentType;
  defaultDock?: Dock;
  order?: number;
}

const panels = new Map<string, PanelDef>();
const listeners = new Set<() => void>();
let snapshot: PanelDef[] = [];

export function registerPanel(def: PanelDef): void {
  panels.set(def.id, def);
  snapshot = [...panels.values()].sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
  listeners.forEach((l) => l());
}

export function usePanels(): PanelDef[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => snapshot,
  );
}

export function listPanels(): PanelDef[] {
  return snapshot;
}

interface SavedLayout {
  dock: Record<string, Dock>;
  order: string[];
  collapsed: Record<string, boolean>;
}

/**
 * The rail layout of the active preset (P16). Each preset remembers its own docks, order and
 * collapsed panels; `presetPanels` is the preset's default rail (null = every panel at its own
 * default dock), used until the user changes something.
 */
interface PanelLayout extends SavedLayout {
  preset: string;
  presetPanels: string[] | null;
  saved: Record<string, SavedLayout>;
  setDock: (id: string, d: Dock) => void;
  move: (id: string, delta: number, ids: string[]) => void;
  toggle: (id: string) => void;
  reset: () => void;
  /** Save the current preset's layout and load `preset`'s (its saved one, else its defaults). */
  switchTo: (preset: string, presetPanels: string[] | null) => void;
}

const EMPTY: SavedLayout = { dock: {}, order: [], collapsed: {} };

export const usePanelLayout = create<PanelLayout>()(
  persist(
    (set) => ({
      ...EMPTY,
      preset: 'analyze',
      presetPanels: null,
      saved: {},
      setDock: (id, d) => set((s) => ({ dock: { ...s.dock, [id]: d } })),
      move: (id, delta, ids) =>
        set(() => {
          const order = [...ids];
          const i = order.indexOf(id);
          const j = i + delta;
          if (i < 0 || j < 0 || j >= order.length) return {};
          order.splice(i, 1);
          order.splice(j, 0, id);
          return { order };
        }),
      toggle: (id) => set((s) => ({ collapsed: { ...s.collapsed, [id]: !s.collapsed[id] } })),
      reset: () => set({ ...EMPTY }),
      switchTo: (preset, presetPanels) =>
        set((s) => {
          if (s.preset === preset && s.presetPanels === presetPanels) return {};
          const saved = {
            ...s.saved,
            [s.preset]: { dock: s.dock, order: s.order, collapsed: s.collapsed },
          };
          return { ...EMPTY, ...saved[preset], preset, presetPanels, saved };
        }),
    }),
    {
      name: 'amm-panels',
      version: 2,
      // v1 had one layout: it becomes the Analyze preset's
      migrate: (old, v) =>
        (v < 2 ? { ...EMPTY, ...(old as object), preset: 'analyze', presetPanels: null, saved: {} } : old) as PanelLayout, // prettier-ignore
    },
  ),
);

export function dockOf(p: PanelDef, layout: Pick<PanelLayout, 'dock' | 'presetPanels'>): Dock {
  const set = layout.dock[p.id];
  if (set) return set;
  if (layout.presetPanels) return layout.presetPanels.includes(p.id) ? 'rail' : 'hidden';
  return p.defaultDock ?? 'rail';
}

function orderedIds(all: PanelDef[], saved: string[], presetPanels: string[] | null): string[] {
  const ids = all.map((p) => p.id);
  const base = saved.length ? saved : (presetPanels ?? []);
  const pos = new Map(base.map((id, i) => [id, i]));
  return [...ids].sort(
    (a, b) => (pos.get(a) ?? 1e3 + ids.indexOf(a)) - (pos.get(b) ?? 1e3 + ids.indexOf(b)),
  );
}

/** All panels docked in `dock`, in the user's order. */
export function PanelDock({ dock, className }: { dock: 'rail' | 'bottom'; className?: string }) {
  const all = usePanels();
  const layout = usePanelLayout();
  const ids = orderedIds(all, layout.order, layout.presetPanels);
  const byId = new Map(all.map((p) => [p.id, p]));
  const here = ids
    .map((id) => byId.get(id))
    .filter((p): p is PanelDef => !!p && dockOf(p, layout) === dock);
  const hidden = all.filter((p) => dockOf(p, layout) === 'hidden');

  return (
    <div
      className={cn(
        dock === 'rail'
          ? 'flex flex-col gap-2'
          : 'grid auto-cols-[minmax(240px,1fr)] grid-flow-col gap-2',
        className,
      )}
      aria-label={dock === 'rail' ? 'Metrics rail' : 'Bottom dock'}
      role="region"
    >
      {here.map((p, i) => (
        <PanelFrame
          key={p.id}
          def={p}
          dock={dock}
          collapsed={!!layout.collapsed[p.id]}
          first={i === 0}
          last={i === here.length - 1}
          onMove={(d) => {
            const target = here[i + d];
            if (target) layout.move(p.id, ids.indexOf(target.id) - ids.indexOf(p.id), ids);
          }}
        />
      ))}
      {dock === 'rail' && hidden.length > 0 && (
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              className="flex items-center justify-center gap-1.5 rounded-xl border border-dashed border-border py-2 text-xs text-ink-muted hover:border-border-strong hover:text-ink"
            >
              <Plus aria-hidden className="size-3.5" /> Add panel ({hidden.length})
            </button>
          </MenuTrigger>
          <MenuContent align="center">
            <MenuLabel>Hidden panels</MenuLabel>
            {hidden.map((p) => (
              <MenuItem key={p.id} icon={<p.icon />} onSelect={() => layout.setDock(p.id, 'rail')}>
                {p.title}
              </MenuItem>
            ))}
            <MenuSeparator />
            <MenuItem onSelect={() => layout.reset()}>Reset panels</MenuItem>
          </MenuContent>
        </Menu>
      )}
    </div>
  );
}

function PanelFrame({
  def,
  dock,
  collapsed,
  first,
  last,
  onMove,
}: {
  def: PanelDef;
  dock: 'rail' | 'bottom';
  collapsed: boolean;
  first: boolean;
  last: boolean;
  onMove: (d: number) => void;
}) {
  const layout = usePanelLayout();
  const Body = def.component;
  const Icon = def.icon;
  const bodyId = `panel-${def.id}`;
  return (
    <section
      aria-labelledby={`${bodyId}-title`}
      data-panel={def.id}
      className="min-w-0 overflow-hidden rounded-xl bg-surface-1 ring-1 ring-border"
    >
      <header className="flex items-center gap-1 px-2 py-1.5">
        <button
          type="button"
          aria-expanded={!collapsed}
          aria-controls={bodyId}
          onClick={() => layout.toggle(def.id)}
          className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1 py-0.5 text-left text-xs font-semibold text-ink hover:bg-surface-2"
        >
          {collapsed ? (
            <ChevronRight aria-hidden className="size-3.5 text-ink-subtle" />
          ) : (
            <ChevronDown aria-hidden className="size-3.5 text-ink-subtle" />
          )}
          <Icon aria-hidden className="size-3.5 text-accent-fg" />
          <span id={`${bodyId}-title`} className="truncate">
            {def.title}
          </span>
        </button>
        <Menu>
          <MenuTrigger asChild>
            <button
              type="button"
              aria-label={`${def.title} panel options`}
              className="grid size-6 place-items-center rounded-md text-ink-subtle hover:bg-surface-2 hover:text-ink"
            >
              <MoreHorizontal aria-hidden className="size-3.5" />
            </button>
          </MenuTrigger>
          <MenuContent>
            <MenuItem icon={<ArrowUp />} disabled={first} onSelect={() => onMove(-1)}>
              {dock === 'rail' ? 'Move up' : 'Move left'}
            </MenuItem>
            <MenuItem icon={<ArrowDown />} disabled={last} onSelect={() => onMove(1)}>
              {dock === 'rail' ? 'Move down' : 'Move right'}
            </MenuItem>
            <MenuSeparator />
            {dock === 'rail' ? (
              <MenuItem icon={<PanelBottom />} onSelect={() => layout.setDock(def.id, 'bottom')}>
                Dock below the timeline
              </MenuItem>
            ) : (
              <MenuItem icon={<PanelRight />} onSelect={() => layout.setDock(def.id, 'rail')}>
                Dock in the right rail
              </MenuItem>
            )}
            <MenuItem icon={<EyeOff />} onSelect={() => layout.setDock(def.id, 'hidden')}>
              Hide panel
            </MenuItem>
          </MenuContent>
        </Menu>
      </header>
      {!collapsed && (
        <div id={bodyId} className="px-3 pb-3">
          <Body />
        </div>
      )}
    </section>
  );
}

/** Tasteful empty state for a panel whose data a later prompt produces. */
export function PanelEmpty({
  icon: Icon,
  children,
  prompt,
}: {
  icon: LucideIcon;
  children: string;
  prompt: string;
}) {
  return (
    <div className="flex items-start gap-2.5 rounded-lg bg-surface-2/60 p-3 text-xs text-ink-muted">
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-ink-subtle" />
      <p>
        {children} <span className="text-ink-subtle">Arrives with {prompt}.</span>
      </p>
    </div>
  );
}
