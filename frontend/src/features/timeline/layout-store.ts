import { create, type StoreApi, type UseBoundStore } from 'zustand';
import { persist } from 'zustand/middleware';

/** Per-user timeline layout (order, hidden, collapsed, heights), persisted in localStorage. */
export interface TimelineLayout {
  order: string[];
  hidden: Record<string, boolean>;
  collapsed: Record<string, boolean>;
  heights: Record<string, number>;
  move: (id: string, toIndex: number, currentOrder: string[]) => void;
  setHidden: (id: string, hidden: boolean) => void;
  toggleCollapsed: (id: string) => void;
  setHeight: (id: string, h: number) => void;
  reset: () => void;
}

export type LayoutStore = UseBoundStore<StoreApi<TimelineLayout>>;

const stores = new Map<string, LayoutStore>();

/** One store per namespace ("screening", "lab", …) so the lab never disturbs the real layout. */
export function timelineLayoutStore(ns: string): LayoutStore {
  let s = stores.get(ns);
  if (!s) {
    s = create<TimelineLayout>()(
      persist(
        (set) => ({
          order: [],
          hidden: {},
          collapsed: {},
          heights: {},
          move: (id, toIndex, currentOrder) =>
            set(() => {
              const order = currentOrder.filter((x) => x !== id);
              order.splice(Math.max(0, Math.min(order.length, toIndex)), 0, id);
              return { order };
            }),
          setHidden: (id, hidden) => set((st) => ({ hidden: { ...st.hidden, [id]: hidden } })),
          toggleCollapsed: (id) =>
            set((st) => ({ collapsed: { ...st.collapsed, [id]: !st.collapsed[id] } })),
          setHeight: (id, h) =>
            set((st) => ({
              heights: { ...st.heights, [id]: Math.round(Math.min(320, Math.max(20, h))) },
            })),
          reset: () => set({ order: [], hidden: {}, collapsed: {}, heights: {} }),
        }),
        { name: `amm-timeline-${ns}`, version: 1 },
      ),
    );
    stores.set(ns, s);
  }
  return s;
}

/** Order `ids` by the saved order; ids the user has never placed keep their default position. */
export function applyOrder(ids: string[], saved: string[]): string[] {
  const pos = new Map(saved.map((id, i) => [id, i]));
  const known = ids.filter((id) => pos.has(id)).sort((a, b) => pos.get(a)! - pos.get(b)!);
  const out: string[] = [];
  let k = 0;
  for (const id of ids) out.push(pos.has(id) ? known[k++]! : id);
  return out;
}
