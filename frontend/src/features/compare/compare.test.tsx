import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderApp } from '@/test/render';

import { parseIds, validateCompareSearch } from './search';

describe('P19 Compare page', () => {
  it('parses the ids search param', () => {
    expect(parseIds('3,1,3,x,-2,0,9,7,5')).toEqual([3, 1, 9, 7]);
    expect(validateCompareSearch({ ids: '2,4' })).toEqual({ ids: '2,4' });
    expect(validateCompareSearch({ ids: 'drop table' })).toEqual({});
    expect(validateCompareSearch({})).toEqual({});
  });

  it('picks films, overlays arcs, and shows scorecard deltas, songs and feature differences', async () => {
    const { router } = renderApp('/compare');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Compare movies' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Pick two to four films')).toBeInTheDocument();

    const options = await screen.findByRole('list', { name: 'Analysed films' });
    await userEvent.click(await within(options).findByRole('button', { name: /Kaala Samudram/ }));
    await userEvent.click(within(options).getByRole('button', { name: /Neelakasham/ }));
    await waitFor(() => expect(router.state.location.search).toEqual({ ids: '1,2' }));

    const selected = screen.getByRole('list', { name: 'Selected films' });
    expect(within(selected).getAllByRole('listitem')).toHaveLength(2);
    expect(within(selected).getByText('baseline')).toBeInTheDocument();

    // the arcs: a figure with a legend, keyboard crosshair and a table view
    const fig = await screen.findByRole('figure', { name: /Emotional arcs/ });
    expect(within(fig).getByRole('list', { name: 'Legend' })).toHaveTextContent('Neelakasham');
    const plot = within(fig).getByRole('group', { name: /Use left and right arrows/ });
    plot.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(within(fig).getByRole('status')).toHaveTextContent('0% of the story');
    await userEvent.click(within(fig).getByRole('button', { name: 'Show as table' }));
    expect(within(fig).getByRole('table')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Engagement' }));
    expect(await screen.findByRole('figure', { name: /Engagement curves/ })).toBeInTheDocument();

    // scorecard: deltas against the baseline say better / worse in words, not color alone
    const sc = screen.getByRole('table', { name: /Scorecard per film/ });
    const rating = within(sc).getByRole('row', { name: /^Rating/ });
    expect(rating).toHaveTextContent('8.6');
    expect(rating).toHaveTextContent('+0.5');
    expect(rating).toHaveTextContent('better');

    expect(screen.getByRole('list', { name: 'Songs in Kaala Samudram' })).toBeInTheDocument();
    expect(screen.getAllByRole('meter').length).toBeGreaterThan(0);

    const diff = screen.getByRole('table', { name: /Feature differences/ });
    expect(within(diff).getByText('va_rating')).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole('tab', { name: 'Social (post-release)' })[0]!);
    expect(
      within(screen.getByRole('table', { name: /Feature differences/ })).queryByText('va_rating'),
    ).toBeNull();

    // removing a film goes back to the empty state
    await userEvent.click(screen.getByRole('button', { name: 'Remove Neelakasham' }));
    await waitFor(() => expect(router.state.location.search).toEqual({ ids: '1' }));
    expect(screen.getByText('Pick two to four films')).toBeInTheDocument();
  });

  it('opens straight from a link and notes films without a scorecard', async () => {
    renderApp('/compare?ids=1,5');
    expect(await screen.findByText(/has no scorecard yet/)).toBeInTheDocument();
    const fig = await screen.findByRole('figure', { name: /Emotional arcs/ });
    expect(within(fig).getByText('(no arc yet)')).toBeInTheDocument();
  });
});
