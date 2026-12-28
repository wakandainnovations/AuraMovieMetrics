import { useVirtualizer } from '@tanstack/react-virtual';
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react';
import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

export interface Column<T> {
  id: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  /** Enables sorting on this column. */
  sortValue?: (row: T) => string | number | null;
  align?: 'left' | 'right' | 'center';
  /** CSS grid track, e.g. "minmax(200px, 2fr)" or "96px". */
  width?: string;
}

export type SortState = { id: string; dir: 'asc' | 'desc' } | null;

export interface DataTableProps<T> {
  rows: readonly T[];
  columns: readonly Column<T>[];
  rowKey: (row: T) => string | number;
  /** Accessible table name. */
  label: string;
  onRowClick?: (row: T) => void;
  rowHeight?: number;
  /** Scroll viewport height (px or CSS). */
  height?: number | string;
  initialSort?: SortState;
  /** Controlled sort (e.g. server-side); omit for client-side sorting. */
  sort?: SortState;
  onSortChange?: (s: SortState) => void;
  empty?: ReactNode;
  className?: string;
  /** Called when a row is focused (keyboard) or hovered (pointer), e.g. for a preview. */
  onRowActive?: (row: T) => void;
  /** The selected row (`aria-selected`, highlighted). */
  selectedKey?: string | number | null;
}

/**
 * Sortable, virtualized table (ARIA grid semantics on divs so rows can be windowed). Only visible
 * rows are rendered; ↑/↓ move between rows, Enter activates.
 */
export function DataTable<T>({
  rows,
  columns,
  rowKey,
  label,
  onRowClick,
  rowHeight = 52,
  height = 480,
  initialSort = null,
  sort: controlledSort,
  onSortChange,
  empty,
  className,
  onRowActive,
  selectedKey,
}: DataTableProps<T>) {
  const [localSort, setLocalSort] = useState<SortState>(initialSort);
  const sort = controlledSort !== undefined ? controlledSort : localSort;
  const scrollRef = useRef<HTMLDivElement>(null);

  const sorted = useMemo(() => {
    if (!sort || controlledSort !== undefined) return rows;
    const col = columns.find((c) => c.id === sort.id);
    if (!col?.sortValue) return rows;
    const get = col.sortValue;
    const dir = sort.dir === 'asc' ? 1 : -1;
    return [...rows].sort((a, b) => {
      const va = get(a);
      const vb = get(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1; // nulls last
      if (vb == null) return -1;
      return va < vb ? -dir : va > vb ? dir : 0;
    });
  }, [rows, columns, sort, controlledSort]);

  // TanStack Virtual returns fresh functions each render; React Compiler skips this component.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virt = useVirtualizer({
    count: sorted.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => rowHeight,
    overscan: 8,
    initialRect: { width: 960, height: typeof height === 'number' ? height : 480 },
  });

  const toggleSort = (id: string) => {
    const next: SortState =
      sort?.id !== id ? { id, dir: 'asc' } : sort.dir === 'asc' ? { id, dir: 'desc' } : null;
    if (controlledSort === undefined) setLocalSort(next);
    onSortChange?.(next);
  };

  // Narrower than the columns need (phones): the table scrolls sideways, not the page.
  const minWidth = columns.reduce(
    (n, c) => n + Number(/(\d+)px/.exec(c.width ?? '')?.[1] ?? 64) + 12,
    20,
  );
  const template = columns.map((c) => c.width ?? 'minmax(0, 1fr)').join(' ');
  const alignCls = (a?: Column<T>['align']) =>
    a === 'right'
      ? 'justify-end text-right'
      : a === 'center'
        ? 'justify-center text-center'
        : 'justify-start';

  const onRowKey = (e: KeyboardEvent<HTMLDivElement>, i: number, row: T) => {
    if (e.key === 'Enter' && onRowClick) onRowClick(row);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const next = Math.max(0, Math.min(sorted.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)));
      virt.scrollToIndex(next);
      requestAnimationFrame(() =>
        scrollRef.current?.querySelector<HTMLElement>(`[data-index="${next}"]`)?.focus(),
      );
    }
  };

  return (
    <div
      role="grid"
      aria-label={label}
      aria-rowcount={sorted.length + 1}
      className={cn(
        'overflow-x-auto overflow-y-hidden rounded-2xl bg-surface-1 ring-1 ring-border',
        className,
      )}
    >
      <div role="rowgroup" style={{ minWidth }}>
        <div
          role="row"
          aria-rowindex={1}
          className="grid items-center gap-3 border-b border-border bg-surface-1 px-4 text-xs font-medium uppercase tracking-wider text-ink-subtle"
          style={{ gridTemplateColumns: template, height: 40 }}
        >
          {columns.map((c) => {
            const active = sort?.id === c.id;
            const ariaSort = active
              ? sort.dir === 'asc'
                ? 'ascending'
                : 'descending'
              : c.sortValue
                ? 'none'
                : undefined;
            return (
              <div
                key={c.id}
                role="columnheader"
                aria-sort={ariaSort}
                className={cn('flex min-w-0', alignCls(c.align))}
              >
                {c.sortValue ? (
                  <button
                    type="button"
                    onClick={() => toggleSort(c.id)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded uppercase tracking-wider transition-colors duration-fast hover:text-ink [&_svg]:size-3.5',
                      active && 'text-ink',
                    )}
                  >
                    {c.header}
                    {active ? (
                      sort.dir === 'asc' ? (
                        <ArrowUp aria-hidden />
                      ) : (
                        <ArrowDown aria-hidden />
                      )
                    ) : (
                      <ChevronsUpDown aria-hidden className="opacity-50" />
                    )}
                  </button>
                ) : (
                  c.header
                )}
              </div>
            );
          })}
        </div>
      </div>
      {sorted.length === 0 && empty ? (
        <div className="p-4">{empty}</div>
      ) : (
        <div
          ref={scrollRef}
          role="rowgroup"
          className="overflow-y-auto"
          style={{ maxHeight: height, minWidth }}
        >
          <div className="relative" style={{ height: virt.getTotalSize() }}>
            {virt.getVirtualItems().map((v) => {
              const row = sorted[v.index] as T;
              return (
                <div
                  key={rowKey(row)}
                  role="row"
                  aria-rowindex={v.index + 2}
                  data-index={v.index}
                  tabIndex={0}
                  aria-selected={
                    selectedKey !== undefined ? rowKey(row) === selectedKey : undefined
                  }
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  onKeyDown={(e) => onRowKey(e, v.index, row)}
                  onFocus={onRowActive ? () => onRowActive(row) : undefined}
                  onPointerEnter={onRowActive ? () => onRowActive(row) : undefined}
                  className={cn(
                    'absolute inset-x-0 grid items-center gap-3 border-b border-border/60 px-4 text-sm transition-colors duration-fast hover:bg-surface-2 focus-visible:bg-surface-2 focus-visible:outline-offset-[-2px] aria-selected:bg-accent/10 aria-selected:shadow-[inset_3px_0_0_rgb(var(--accent))]',
                    onRowClick && 'cursor-pointer',
                  )}
                  style={{
                    gridTemplateColumns: template,
                    height: v.size,
                    transform: `translateY(${v.start}px)`,
                  }}
                >
                  {columns.map((c) => (
                    <div
                      key={c.id}
                      role="gridcell"
                      className={cn('flex min-w-0 items-center', alignCls(c.align))}
                    >
                      {c.cell(row)}
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
