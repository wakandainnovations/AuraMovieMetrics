import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { useWaveformPeaks } from '@/features/timeline/media-data';
import type { MovieDetail } from '@/lib/api';
import { server } from '@/mocks/node';
import { newQueryClient } from '@/test/render';

import { MediaPreview } from './media-preview';

const url = '/media/9/waveform_overview.json';
const movie = {
  id: 9,
  title: 'A Film',
  duration_s: 60,
  media: {
    proxy: null,
    thumbnails: null,
    thumbnails_vtt: null,
    subtitles: [],
    chapters: [],
    waveform: [{ file: 'waveform_overview.json', peaks_per_s: 2, length: 3, url }],
  },
} as unknown as MovieDetail;

/** The Screening Room's reader of the same file. */
function Timeline() {
  const { levels, status } = useWaveformPeaks(movie, false);
  return <p>{status === 'ready' && levels?.length ? 'timeline ready' : status}</p>;
}

describe('the waveform on both the Screening Room and the Analysis tab', () => {
  it.each(['room first', 'analysis first'])(
    '%s: neither reads the other’s cache',
    async (order) => {
      server.use(
      http.get(url, () =>
        HttpResponse.json({
          length: 3, data: [-5, 5, -9, 9, -2, 2], sample_rate: 100, samples_per_pixel: 50,
        }),
      ),
    ); // prettier-ignore
      const client = newQueryClient(); // one cache, as when moving between tabs
      const show = (room: boolean) => (
        <QueryClientProvider client={client}>
          {room ? <Timeline /> : <MediaPreview movie={movie} />}
        </QueryClientProvider>
      );
      const seen = async (room: boolean) =>
        room
          ? expect(await screen.findByText('timeline ready')).toBeInTheDocument()
          : expect(await screen.findByRole('img', { name: /Audio waveform/ })).toBeInTheDocument();
      const first = order === 'room first';
      const { rerender } = render(show(first));
      await seen(first);
      rerender(show(!first));
      await seen(!first);
    },
  );
});
