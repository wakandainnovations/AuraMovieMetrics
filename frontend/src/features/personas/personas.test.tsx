import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { PersonaTraits } from '@/lib/api';
import sample from '@/mocks/persona-traits.json';
import { renderApp } from '@/test/render';

import { PeopleSection } from './persona-sections';
import { validatePersonaSearch } from './search';

describe('P23 personas', () => {
  it('validates the search params', () => {
    expect(validatePersonaSearch({ segment: 'mass', version: '2026-12.2' })).toEqual({
      segment: 'mass',
      version: '2026-12.2',
    });
    expect(validatePersonaSearch({ segment: 'all' })).toEqual({});
    expect(validatePersonaSearch({ segment: 'x; drop', version: '../etc' })).toEqual({});
  });

  it('lists every persona, disabled ones marked, and queues a rebuild', async () => {
    renderApp('/personas');
    expect(await screen.findByRole('heading', { level: 1, name: 'Personas' })).toBeInTheDocument();
    const list = await screen.findByRole('list', { name: 'Personas' });
    const cards = [...list.children] as HTMLElement[];
    expect(cards).toHaveLength(7);
    const tamil = cards.find((c) => within(c).queryByRole('link', { name: 'Tamil' }))!;
    expect(within(tamil).getByText('2026-12')).toBeInTheDocument();
    expect(within(tamil).getByText(/Most supported hero/)).toHaveTextContent('Arulmozhi Varman');
    const bolly = cards.find((c) => within(c).queryByRole('heading', { name: 'Bollywood' }))!;
    expect(within(bolly).getByText('Disabled')).toBeInTheDocument();
    expect(within(bolly).queryByRole('button')).toBeNull();
    const kannada = cards.find((c) => within(c).queryByRole('heading', { name: 'Kannada' }))!;
    expect(within(kannada).getByText('Not built')).toBeInTheDocument();

    await userEvent.click(within(kannada).getByRole('button', { name: /^Build\s*Kannada$/ }));
    expect(await screen.findByText(/Rebuild queued \(job #900\)/)).toBeInTheDocument();
    expect(await screen.findByText(/Rebuild queued · job #900/)).toBeInTheDocument();
  });

  it('shows the detail: profile, likes per target, people, flags, coverage and changes', async () => {
    renderApp('/personas/tamil');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Tamil audience' }),
    ).toBeInTheDocument();
    // profile claims cite their traits
    const rewards = screen.getByRole('list', { name: 'Tamil rewards' });
    expect(within(rewards).getAllByText('genre:Horror').length).toBeGreaterThan(0);
    // likes and dislikes, rating and hit kept apart
    const likeRating = screen.getByRole('list', { name: 'Likes in ratings' });
    expect(within(likeRating).getAllByRole('listitem')[0]).toHaveTextContent(/Horror|Comedy/);
    expect(screen.getByRole('list', { name: 'Dislikes at the box office' })).toHaveTextContent(
      /Action|action-thriller/,
    );
    // people: a sortable grid; rival-fan negativity sits beside support
    // (rows are virtualized, so jsdom renders none: check the counts and the header instead)
    const heroes = screen.getByRole('grid', { name: 'Heroes' });
    expect(heroes).toHaveAttribute('aria-rowcount', '5');
    expect(within(heroes).getByRole('columnheader', { name: /Rival-fan/ })).toHaveAttribute(
      'aria-sort',
    );
    expect(screen.getByText(/^Top supported:/)).toHaveTextContent(
      /^Top supported: Arulmozhi Varman \(\+0\.51\)/,
    );
    await userEvent.click(screen.getByRole('tab', { name: /Supporting cast/ }));
    expect(screen.getByRole('grid', { name: 'Supporting cast' })).toHaveAttribute(
      'aria-rowcount',
      '2',
    );
    // flags with evidence
    const rival = screen.getByRole('list', { name: 'Rival-fan negativity by hero' });
    expect(rival).toHaveTextContent('3 from Karikalan Chola fans');
    expect(screen.getByRole('list', { name: 'Coordinated bursts' })).toHaveTextContent(
      /6 negative posts by 6 authors/,
    );
    // themes say what the audience reacts to, with counts
    expect(
      within(screen.getByRole('list', { name: 'Themes' })).getByText('punishes'),
    ).toBeInTheDocument();
    // what changed since the previous version
    expect(
      screen.getByRole('list', { name: 'Changes since the previous version' }),
    ).toHaveTextContent('hero Karikalan Chola support down 12%');
    expect(screen.getByText('Fan-war drops').nextSibling).toHaveTextContent('3');
    expect(screen.getByText(/^Text signals/)).toHaveTextContent('79 from captures');
  });

  it('switches sub-audience from the keyboard and shows where they split', async () => {
    const { router } = renderApp('/personas/tamil');
    const group = await screen.findByRole('radiogroup', { name: 'Sub-audience' });
    const all = within(group).getByRole('radio', { name: /All/ });
    expect(all).toHaveAttribute('aria-checked', 'true');
    all.focus();
    await userEvent.keyboard('{ArrowRight}');
    await waitFor(() => expect(router.state.location.search).toMatchObject({ segment: 'mass' }));
    expect(await screen.findByRole('heading', { name: 'Mass sub-audience' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Mass genres' })).toHaveTextContent('Horror');
    await waitFor(() => expect(within(group).getByRole('radio', { name: /Mass/ })).toHaveFocus());
    const splits = screen.getByRole('list', { name: 'Splits' });
    expect(splits).toHaveTextContent(/Young urban \/ critical/);
    await userEvent.keyboard('{End}');
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ segment: 'diaspora' }),
    );
  });

  it('says so when a persona has no version yet', async () => {
    renderApp('/personas/kannada');
    expect(await screen.findByText('No version to show')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /All personas/ })).toHaveAttribute('href', '/personas');
  });

  it('shows what audiences said, who carried a film, and the fanbases', async () => {
    renderApp('/personas/tamil');
    const aspects = await screen.findByRole('list', { name: 'Aspects of released films' });
    expect(aspects).toHaveTextContent('Pacing liked in 0, disliked in 4 of 4 films');
    expect(aspects).toHaveTextContent('The second half drags.');
    expect(aspects).not.toHaveTextContent('Action'); // one film is not enough
    expect(screen.getByRole('table', { name: 'Films by who liked them' })).toHaveTextContent(
      'Mostly its fans',
    );
    expect(screen.getByRole('list', { name: 'Largest fanbases' })).toHaveTextContent(
      '80 fans · 120 posts',
    );
  });

  it('lists heroines apart from heroes where the cast data tells them apart', () => {
    const t = structuredClone(sample) as unknown as PersonaTraits;
    t.people.heroes.rows[0]!.gender = 'female';
    render(<PeopleSection t={t} />);
    const n = t.people.heroes.rows.length;
    expect(screen.getByRole('tab', { name: `Heroes ${n - 1}` })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Heroines 1' })).toBeInTheDocument();
  });
});
