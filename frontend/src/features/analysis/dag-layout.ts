/** Layered layout for the stage DAG: column = longest path from a root, rows keep plan order. */
export interface DagNode {
  name: string;
  depends_on: string[];
}

export interface PlacedNode<T extends DagNode> {
  node: T;
  col: number;
  row: number;
  x: number;
  y: number;
}

export interface DagLayout<T extends DagNode> {
  nodes: PlacedNode<T>[];
  edges: { from: PlacedNode<T>; to: PlacedNode<T> }[];
  width: number;
  height: number;
}

export const NODE_W = 212;
export const NODE_H = 96;
const COL_GAP = 56;
const ROW_GAP = 16;

export function layoutDag<T extends DagNode>(stages: T[], edges: [string, string][]): DagLayout<T> {
  const byName = new Map(stages.map((s) => [s.name, s]));
  const deps = new Map<string, string[]>(stages.map((s) => [s.name, []]));
  const link = (from: string, to: string) => {
    const list = deps.get(to);
    if (list && byName.has(from) && !list.includes(from)) list.push(from);
  };
  for (const [from, to] of edges) link(from, to);
  for (const s of stages) for (const d of s.depends_on) link(d, s.name);

  const depth = new Map<string, number>();
  const visit = (n: string, seen: Set<string>): number => {
    const known = depth.get(n);
    if (known != null) return known;
    if (seen.has(n)) return 0; // defensive: cycles never come from the backend
    seen.add(n);
    const d = Math.max(-1, ...(deps.get(n) ?? []).map((p) => visit(p, seen))) + 1;
    depth.set(n, d);
    return d;
  };
  stages.forEach((s) => visit(s.name, new Set()));

  const rowsUsed: number[] = [];
  const placed = new Map<string, PlacedNode<T>>();
  for (const s of stages) {
    const col = depth.get(s.name) ?? 0;
    const row = rowsUsed[col] ?? 0;
    rowsUsed[col] = row + 1;
    placed.set(s.name, {
      node: s,
      col,
      row,
      x: col * (NODE_W + COL_GAP),
      y: row * (NODE_H + ROW_GAP),
    });
  }
  const cols = Math.max(1, rowsUsed.length);
  const rows = Math.max(1, ...rowsUsed.map((r) => r ?? 0));
  const out: DagLayout<T>['edges'] = [];
  for (const [to, froms] of deps)
    for (const from of froms) {
      const a = placed.get(from);
      const b = placed.get(to);
      if (a && b) out.push({ from: a, to: b });
    }
  return {
    nodes: [...placed.values()],
    edges: out,
    width: cols * NODE_W + (cols - 1) * COL_GAP,
    height: rows * NODE_H + (rows - 1) * ROW_GAP,
  };
}
