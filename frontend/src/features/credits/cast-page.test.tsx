import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { mockDb } from '@/mocks/node';
import { renderApp } from '@/test/render';

const movieId = () => mockDb.current.movies[0]!.id;
const card = (name: RegExp) => screen.getByRole('generic', { name });

describe('Cast & Crew page', () => {
  it('groups credits by role with source and status badges', async () => {
    renderApp(`/movies/${movieId()}/cast`);
    expect(
      await screen.findByRole('heading', { name: 'Cast & Crew', level: 1 }),
    ).toBeInTheDocument();
    const cast = await screen.findByRole('region', { name: /^Cast\s*\d/ });
    expect(within(cast).getByText('Arjun Velan')).toBeInTheDocument();
    expect(within(cast).getByText('as Kathir')).toBeInTheDocument();
    // OCR-only end-crawl reading is hidden until asked for
    expect(within(cast).queryByText('Kavin Raj')).not.toBeInTheDocument();
    const music = screen.getByRole('region', { name: /^Music\s*\d/ });
    expect(within(music).getByText('Raghu Sekar')).toBeInTheDocument();
    const a = card(/^Arjun Velan, Actor/);
    expect(within(a).getByText('OCR')).toBeInTheDocument();
    expect(within(a).getByText('TMDB')).toBeInTheDocument();
    expect(screen.getByText('2 to review')).toBeInTheDocument();
    expect(screen.getAllByText('Conflict')).toHaveLength(2);
  });

  it('shows unverified credits on request and filters by name', async () => {
    renderApp(`/movies/${movieId()}/cast`);
    await screen.findByText('Arjun Velan');
    await userEvent.click(screen.getByRole('checkbox', { name: /Show unverified/ }));
    expect(screen.getByText('Kavin Raj')).toBeInTheDocument();
    await userEvent.type(screen.getByRole('searchbox', { name: 'Filter people' }), 'meera');
    expect(screen.getByText('Meera Lakshmi')).toBeInTheDocument();
    expect(screen.queryByText('Arjun Velan')).not.toBeInTheDocument();
  });

  it('confirms with the keyboard and rejects with a button', async () => {
    renderApp(`/movies/${movieId()}/cast`);
    await screen.findByText('Ilango Ravi');
    const c = card(/^Ilango Ravi, Cinematographer/);
    c.focus();
    await userEvent.keyboard('c');
    await waitFor(() => expect(within(c).getByText('Confirmed')).toBeInTheDocument());
    const r = card(/^Ilango Raveendran/);
    await userEvent.click(within(r).getByRole('button', { name: 'Reject' }));
    await waitFor(() => expect(screen.queryByText('Ilango Raveendran')).not.toBeInTheDocument());
  });

  it('edits a credit inline and marks it Manual', async () => {
    renderApp(`/movies/${movieId()}/cast`);
    await screen.findByText('Meera Lakshmi');
    const c = card(/^Meera Lakshmi/);
    await userEvent.click(within(c).getByRole('button', { name: 'Edit' }));
    const name = within(c).getByRole('textbox', { name: 'Name' });
    await userEvent.clear(name);
    await userEvent.type(name, 'Meera L. Nair');
    await userEvent.click(within(c).getByRole('button', { name: 'Save' }));
    const edited = await screen.findByRole('generic', { name: /^Meera L\. Nair/ });
    expect(within(edited).getByText('Manual')).toBeInTheDocument();
  });

  it('adds a manual credit', async () => {
    renderApp(`/movies/${movieId()}/cast`);
    await screen.findByText('Arjun Velan');
    await userEvent.click(screen.getByRole('button', { name: 'Add credit' }));
    const form = screen.getByRole('form', { name: 'Add a credit' });
    await userEvent.type(within(form).getByRole('textbox', { name: 'Name' }), 'Devi Prasad');
    await userEvent.click(within(form).getByRole('button', { name: 'Add' }));
    expect(await screen.findByText('Devi Prasad')).toBeInTheDocument();
  });
});
