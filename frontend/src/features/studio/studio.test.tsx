import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { renderApp } from '@/test/render';

import { ordinal } from './labels';
import { validateStudioSearch, validateTakesSearch } from './search';
import { itemTime, syncRange, useSyncedPlayers, type SyncItem } from './sync';

const A: SyncItem = { id: 'a', start: 0, duration: 90, anchor: 21 };
const B: SyncItem = { id: 'b', start: 600, duration: 60, anchor: 10 };

beforeEach(() => {
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => undefined);
});
afterEach(() => vi.restoreAllMocks());

describe('P27 synced players', () => {
  it('lines clips up on their key moments', () => {
    expect(syncRange([A, B])).toEqual([-21, 69]);
    expect(itemTime(A, 0)).toEqual({ at: 21, inside: true });
    expect(itemTime(B, 0)).toEqual({ at: 610, inside: true });
    expect(itemTime(B, -21)).toEqual({ at: 600, inside: false }); // waits on its first frame
    expect(itemTime(B, 60)).toEqual({ at: 660, inside: false }); // and on its last
    expect(syncRange([])).toEqual([0, 0]);
  });

  it('seeks every player from one clock', () => {
    const items = [A, B];
    const { result } = renderHook(() => useSyncedPlayers(items));
    const a = document.createElement('video');
    const b = document.createElement('video');
    act(() => {
      result.current.ref('a')(a);
      result.current.ref('b')(b);
      result.current.seek(5);
    });
    expect([a.currentTime, b.currentTime]).toEqual([26, 615]);
    act(() => result.current.seek(500));
    expect(result.current.t).toBe(69);
  });

  it('validates its search params and says ordinals', () => {
    expect(validateStudioSearch({ project: '3' })).toEqual({ project: 3 });
    expect(validateStudioSearch({ project: 'x' })).toEqual({});
    expect(validateTakesSearch({ clips: '2,1,2' })).toEqual({ clips: '2,1' });
    expect([1, 2, 3, 11, 22, 64].map(ordinal)).toEqual([
      '1st',
      '2nd',
      '3rd',
      '11th',
      '22nd',
      '64th',
    ]);
  });
});

describe('P27 Director Studio', () => {
  it('lists a project’s takes and compares two of them', async () => {
    const { router } = renderApp('/studio');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Director Studio' }),
    ).toBeInTheDocument();
    const scene = await screen.findByRole('region', { name: 'Temple entry' });
    expect(within(scene).getAllByRole('listitem')).toHaveLength(2);
    expect(within(scene).getByText('Fix first: The drop misses the reveal')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('checkbox', { name: 'Compare Temple entry, take 1' }));
    const bar = screen.getByRole('region', { name: 'Compare takes' });
    expect(within(bar).getByRole('button', { name: 'Compare takes' })).toBeDisabled();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Compare Temple entry, take 2' }));
    await userEvent.click(within(bar).getByRole('button', { name: 'Compare takes' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/studio/compare'));

    const rec = await screen.findByRole('region', { name: 'Recommendation' });
    expect(rec).toHaveTextContent('Use take 2');
    expect(rec).toHaveTextContent('BGM drop on the reveal 40 points better');
    const players = screen.getByRole('region', { name: 'Takes side by side' });
    expect(within(players).getAllByLabelText(/^Take \d$/)).toHaveLength(2);
    await userEvent.click(within(players).getByRole('button', { name: 'Play all' }));
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(2);
    expect(within(players).getByRole('button', { name: 'Pause all' })).toBeInTheDocument();
    expect(screen.getByRole('figure', { name: /Engagement of the takes/ })).toBeInTheDocument();
  });

  it('shows a review, seeks from a note and plays a reference beside the clip', async () => {
    renderApp('/studio/clips/1');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Temple entry, take 1' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/lands 1.2 s after the reveal; reference scenes land within 0.3 s/),
    ).toBeInTheDocument();
    const video = screen.getByLabelText<HTMLVideoElement>('Temple entry, take 1');
    const note = screen.getByText('The drop misses the reveal').closest('li') as HTMLElement;
    await userEvent.click(within(note).getByRole('button'));
    expect(video.currentTime).toBe(21);

    const group = screen.getByRole('region', { name: 'The scene' });
    expect(within(group).getByRole('row', { name: /Low-angle share/ })).toHaveTextContent('9th');
    await userEvent.click(
      within(group).getByRole('button', { name: /Play side by side with Kaala Samudram/ }),
    );
    expect(
      screen.getByRole('region', { name: 'This take beside Kaala Samudram' }),
    ).toBeInTheDocument();
    expect(await screen.findByRole('combobox', { name: 'Who is Unknown #2?' })).toBeInTheDocument();
  });

  it('adds a clip by path, with field errors, and by upload', async () => {
    renderApp('/studio');
    await userEvent.click(await screen.findByRole('button', { name: 'Add a clip' }));
    const form = screen.getByRole('form', { name: 'Add a clip' });
    await userEvent.click(within(form).getByRole('button', { name: 'Analyze clip' }));
    expect(within(form).getByText('Drop a file or enter its path')).toBeInTheDocument();
    expect(within(form).getByText('Name the scene')).toBeInTheDocument();

    await userEvent.type(within(form).getByLabelText('File path'), 'take.mov');
    await userEvent.type(within(form).getByLabelText('Scene name'), 'Market fight');
    await userEvent.click(within(form).getByRole('button', { name: 'Analyze clip' }));
    expect(await within(form).findByText(/absolute path/)).toBeInTheDocument();

    // an audio file cannot be a scene: the form moves to a song
    await userEvent.clear(within(form).getByLabelText('File path'));
    fireEvent.change(within(form).getByLabelText('Clip file'), {
      target: { files: [new File(['data'], 'intro_cue.wav')] },
    });
    await waitFor(() =>
      expect(within(form).getByLabelText('File path')).toHaveValue(
        '/data/_studio/uploads/x/intro_cue.wav',
      ),
    );
    expect(within(form).getByRole('combobox', { name: 'What it is' })).toHaveTextContent('Song');
    await userEvent.click(within(form).getByRole('button', { name: 'Analyze clip' }));
    const added = await screen.findByRole('region', { name: 'Market fight' });
    expect(within(added).getByText('Waiting for a worker')).toBeInTheDocument();
  });

  it('starts a project and edits its cast', async () => {
    renderApp('/studio');
    await userEvent.click(await screen.findByRole('button', { name: 'New project' }));
    await userEvent.type(await screen.findByLabelText('Title'), 'Second film');
    await userEvent.click(screen.getByRole('button', { name: 'Create project' }));
    expect(
      await screen.findByRole('heading', { level: 2, name: 'Second film' }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cast (0)' }));
    await userEvent.type(await screen.findByLabelText('Actor 1'), 'Asha Rao');
    await userEvent.click(screen.getByRole('button', { name: 'Save cast' }));
    expect(await screen.findByRole('button', { name: 'Cast (1)' })).toBeInTheDocument();
  });

  it('deletes a clip after asking', async () => {
    const { router } = renderApp('/studio/clips/2');
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Delete clip' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/studio'));
    expect(await screen.findByRole('checkbox', { name: /take 1/ })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /take 2/ })).not.toBeInTheDocument();
  });
});
