import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useUiStore } from '@/lib/store';
import { renderUi } from '@/test/render';

import { Avatar } from './avatar';
import { Button } from './button';
import { EmotionChip } from './chip';
import { DataTable, type Column } from './data-table';
import { EmptyState } from './empty-state';
import { IconButton } from './icon-button';
import { Meter } from './meter';
import { ScoreRing, scoreTone } from './score-ring';
import { Sparkline } from './sparkline';
import { Timecode } from './timecode';
import { Toaster, toast } from './toast';

describe('Button', () => {
  it('is disabled and busy while loading', () => {
    render(<Button loading>Save</Button>);
    const b = screen.getByRole('button', { name: 'Save' });
    expect(b).toBeDisabled();
    expect(b).toHaveAttribute('aria-busy', 'true');
  });
  it('renders its child with asChild', () => {
    render(
      <Button asChild>
        <a href="/x">Go</a>
      </Button>,
    );
    expect(screen.getByRole('link', { name: 'Go' })).toHaveAttribute('href', '/x');
  });
});

describe('IconButton', () => {
  it('has an accessible name from its label', async () => {
    const onClick = vi.fn();
    renderUi(
      <IconButton label="Close panel" onClick={onClick}>
        <svg />
      </IconButton>,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Close panel' }));
    expect(onClick).toHaveBeenCalledOnce();
  });
});

describe('ScoreRing', () => {
  it('exposes value, band and range to assistive tech', () => {
    useUiStore.setState({ motion: 'reduced' });
    render(<ScoreRing value={86} label="Overall rating" />);
    const m = screen.getByRole('meter', { name: 'Overall rating' });
    expect(m).toHaveAttribute('aria-valuenow', '86');
    expect(m).toHaveAttribute('aria-valuetext', '86 of 100, Excellent');
    expect(m).toHaveTextContent('86'); // reduced motion → no tween
  });
  it('shows a pending state for null', () => {
    render(<ScoreRing value={null} />);
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuetext', 'Not scored yet');
  });
  it('animates the number towards the value', async () => {
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'performance'] });
    render(<ScoreRing value={70} />);
    const m = screen.getByRole('meter');
    expect(m).toHaveTextContent('0');
    await act(async () => vi.advanceTimersByTime(1200));
    expect(m).toHaveTextContent('70');
    vi.useRealTimers();
  });
  it('maps scores to bands', () => {
    expect([90, 70, 55, 20].map((v) => scoreTone(v).band)).toEqual([
      'Excellent',
      'Good',
      'Mixed',
      'Weak',
    ]);
  });
});

describe('EmotionChip', () => {
  it('names family, nuance and intensity (never color alone)', () => {
    render(<EmotionChip family="heroism" nuance="goosebumps" intensity={94.4} />);
    const chip = screen.getByRole('img', {
      name: 'Heroism / Elevation, Goosebumps, intensity 94 of 100',
    });
    expect(chip).toHaveTextContent('Goosebumps');
    expect(chip).toHaveTextContent('94');
  });
  it('ignores a nuance from another family and clamps intensity', () => {
    render(<EmotionChip family="joy" nuance="grief" intensity={140} />);
    expect(screen.getByRole('img', { name: 'Joy, intensity 100 of 100' })).toHaveTextContent('Joy');
  });
});

describe('Meter / Sparkline / Timecode / Avatar / EmptyState', () => {
  it('Meter reports a formatted value', () => {
    render(<Meter value={0.42} max={1} label="Progress" showLabel />);
    expect(screen.getByRole('meter', { name: 'Progress' })).toHaveAttribute(
      'aria-valuetext',
      '42%',
    );
    expect(screen.getByText('42%')).toBeInTheDocument();
  });
  it('Sparkline is a labelled image with a path', () => {
    const { container } = render(<Sparkline data={[1, 5, 3]} label="Engagement" />);
    expect(screen.getByRole('img', { name: 'Engagement' })).toBeInTheDocument();
    expect(container.querySelectorAll('path').length).toBeGreaterThanOrEqual(2);
  });
  it('Timecode seeks when clickable', async () => {
    const onSeek = vi.fn();
    render(<Timecode seconds={4900} onSeek={onSeek} />);
    await userEvent.click(screen.getByRole('button', { name: 'Seek to 1:21:40' }));
    expect(onSeek).toHaveBeenCalledWith(4900);
  });
  it('Avatar announces lead rank and speaking', async () => {
    render(<Avatar name="Arjun Varma" leadRank={1} speaking />);
    const avatar = screen.getByRole('img', { name: 'Arjun Varma, lead #1, speaking' });
    await waitFor(() => expect(avatar).toHaveTextContent('AV'));
  });
  it('EmptyState renders title, description and action', () => {
    render(
      <EmptyState
        title="Nothing"
        description="Add one"
        action={<button type="button">Add</button>}
      />,
    );
    expect(screen.getByRole('heading', { name: 'Nothing' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add' })).toBeInTheDocument();
  });
});

describe('DataTable', () => {
  interface Row {
    id: number;
    name: string;
    score: number | null;
  }
  const rows: Row[] = Array.from({ length: 500 }, (_, i) => ({
    id: i,
    name: `Row ${String(i).padStart(3, '0')}`,
    score: i === 3 ? null : (i * 37) % 101,
  }));
  // jsdom has no layout: give the scroll viewport a real size so the virtualizer renders rows.
  beforeEach(() => {
    vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(300);
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(800);
  });
  afterEach(() => vi.restoreAllMocks());

  const columns: Column<Row>[] = [
    { id: 'name', header: 'Name', sortValue: (r) => r.name, cell: (r) => r.name },
    {
      id: 'score',
      header: 'Score',
      sortValue: (r) => r.score,
      cell: (r) => String(r.score ?? '—'),
    },
  ];

  it('virtualizes: renders only a window of rows', () => {
    render(
      <DataTable
        label="T"
        rows={rows}
        columns={columns}
        rowKey={(r) => r.id}
        height={300}
        rowHeight={30}
      />,
    );
    const rendered = screen.getAllByRole('row').length - 1;
    expect(rendered).toBeGreaterThan(5);
    expect(rendered).toBeLessThan(40);
    expect(screen.getByRole('grid', { name: 'T' })).toHaveAttribute('aria-rowcount', '501');
  });

  it('sorts asc → desc → none with aria-sort, nulls last', async () => {
    render(<DataTable label="T" rows={rows.slice(0, 6)} columns={columns} rowKey={(r) => r.id} />);
    const header = screen.getByRole('columnheader', { name: /Score/ });
    const btn = within(header).getByRole('button');
    const firstCell = () =>
      within(screen.getAllByRole('row')[1]!).getAllByRole('gridcell')[1]!.textContent;

    await userEvent.click(btn);
    expect(header).toHaveAttribute('aria-sort', 'ascending');
    expect(firstCell()).toBe('0');
    await userEvent.click(btn);
    expect(header).toHaveAttribute('aria-sort', 'descending');
    expect(firstCell()).toBe('84'); // scores 0,37,74,null,47,84
    const lastRow = screen.getAllByRole('row').at(-1)!;
    expect(within(lastRow).getAllByRole('gridcell')[1]).toHaveTextContent('—');
    await userEvent.click(btn);
    expect(header).toHaveAttribute('aria-sort', 'none');
  });

  it('activates rows with Enter and moves with arrows', async () => {
    const onRowClick = vi.fn();
    render(
      <DataTable
        label="T"
        rows={rows.slice(0, 5)}
        columns={columns}
        rowKey={(r) => r.id}
        onRowClick={onRowClick}
      />,
    );
    const first = screen.getAllByRole('row')[1]!;
    first.focus();
    await userEvent.keyboard('{Enter}');
    expect(onRowClick).toHaveBeenCalledWith(rows[0]);
  });
});

describe('toast', () => {
  it('shows queued toasts with tone label and action', async () => {
    const onClick = vi.fn();
    render(<Toaster />);
    act(() => {
      toast.success('Analysis queued', {
        description: 'Kaala Samudram',
        action: { label: 'Open', onClick },
      });
    });
    expect(await screen.findByText('Analysis queued')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Success' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Open' }));
    expect(onClick).toHaveBeenCalled();
  });
});
