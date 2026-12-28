import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { useUiStore } from '@/lib/store';
import { renderApp } from '@/test/render';

describe('App shell', () => {
  it('renders nav, breadcrumbs, job indicator and redirects / to /library', async () => {
    const { router } = renderApp('/');
    await waitFor(() => expect(router.state.location.pathname).toBe('/library'));
    const nav = screen.getByRole('navigation', { name: 'Primary' });
    for (const name of [
      'Library',
      'Analysis',
      'Compare',
      'Director Studio',
      'Validation',
      'Settings',
    ])
      expect(within(nav).getByRole('link', { name })).toBeInTheDocument();
    expect(
      within(screen.getByRole('navigation', { name: 'Breadcrumb' })).getByText('Library'),
    ).toHaveAttribute('aria-current', 'page');
    expect(await screen.findByRole('button', { name: 'Jobs: 2 active jobs' })).toBeInTheDocument();
  });

  it('collapses the nav with ⌘B and keeps labels accessible', async () => {
    renderApp('/library');
    await screen.findByRole('navigation', { name: 'Primary' });
    await userEvent.keyboard('{Meta>}b{/Meta}');
    expect(useUiStore.getState().navCollapsed).toBe(true);
    expect(
      within(screen.getByRole('navigation', { name: 'Primary' })).getByRole('link', {
        name: 'Compare',
      }),
    ).toBeInTheDocument();
  });

  it('⌘K opens the command palette and navigates', async () => {
    const { router } = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.keyboard('{Meta>}k{/Meta}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await userEvent.type(within(dialog).getByRole('combobox'), 'validation');
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(router.state.location.pathname).toBe('/validation'));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Social validation' }),
    ).toBeInTheDocument();
  });

  it('the palette can jump to a movie', async () => {
    const { router } = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.keyboard('{Meta>}k{/Meta}');
    const dialog = await screen.findByRole('dialog', { name: 'Command palette' });
    await userEvent.type(within(dialog).getByRole('combobox'), 'neelak');
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies/2/report'));
    expect(
      await within(screen.getByRole('navigation', { name: 'Breadcrumb' })).findByText('Report'),
    ).toBeInTheDocument();
  });

  it('"g then v" navigates; "?" opens shortcuts; theme toggles the html class', async () => {
    const { router } = renderApp('/library');
    await screen.findByText('14 movies');
    await userEvent.keyboard('gv');
    await waitFor(() => expect(router.state.location.pathname).toBe('/validation'));
    await userEvent.keyboard('?');
    expect(await screen.findByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    await userEvent.click(screen.getByRole('button', { name: 'Switch to light theme' }));
    expect(document.documentElement).toHaveClass('light');
    expect(JSON.parse(localStorage.getItem('amm-ui') ?? '{}').state.theme).toBe('light');
  });

  it('renders a 404 inside the shell', async () => {
    renderApp('/does-not-exist');
    expect(
      await screen.findByRole('heading', { name: 'This reel is missing' }),
    ).toBeInTheDocument();
  });
});
