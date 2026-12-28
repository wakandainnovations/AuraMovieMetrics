import { useQuery } from '@tanstack/react-query';
import { AudioLines, Captions, Film, Images } from 'lucide-react';

import { Card, Skeleton } from '@/components/ui';
import type { MovieDetail } from '@/lib/api';
import { getJson } from '@/lib/api';
import { formatTimecode } from '@/lib/format';

import { formatBytes } from './meta';

interface Peaks {
  length: number;
  data: number[];
}

/** Per-stage results preview: the browser proxy (with kept subtitles), thumbnails, waveform. */
export function MediaPreview({ movie }: { movie: MovieDetail }) {
  const m = movie.media;
  const overview = m.waveform.find((w) => w.file === 'waveform_overview.json') ?? m.waveform[0];
  const textSubs = m.subtitles.filter((s) => s.kind === 'text' && s.url);
  if (!m.proxy && !m.thumbnails && !overview?.url) return null;
  return (
    <Card className="overflow-hidden">
      <div className="grid grid-cols-1 gap-0 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <div className="bg-black">
          {m.proxy ? (
            <video
              key={m.proxy}
              controls
              preload="metadata"
              crossOrigin="anonymous"
              className="aspect-video w-full"
              aria-label={`${movie.title} proxy preview`}
            >
              <source src={m.proxy} type="video/mp4" />
              {textSubs.map((s, i) => (
                <track
                  key={s.url}
                  kind="subtitles"
                  src={s.url ?? undefined}
                  srcLang={(s.language ?? 'und').slice(0, 3)}
                  label={s.title ?? s.language ?? `Track ${i + 1}`}
                  default={s.default && i === 0}
                />
              ))}
            </video>
          ) : (
            <Skeleton className="aspect-video w-full rounded-none" />
          )}
        </div>
        <div className="space-y-4 p-5">
          <h2 className="text-sm font-semibold">Results preview</h2>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2.5 text-sm">
            <dt className="flex items-center gap-1.5 text-ink-muted">
              <Film aria-hidden className="size-4" /> Proxy
            </dt>
            <dd className="tabular font-mono text-xs leading-5 text-ink">
              {m.proxy_info
                ? `${m.proxy_info.width}×${m.proxy_info.height} · ${m.proxy_info.fps?.toFixed(2)} fps · ${m.proxy_info.encoder.replace('h264_', '')} · ${formatBytes(m.proxy_info.bytes)}`
                : 'not yet'}
            </dd>
            <dt className="flex items-center gap-1.5 text-ink-muted">
              <Images aria-hidden className="size-4" /> Thumbnails
            </dt>
            <dd className="tabular font-mono text-xs leading-5 text-ink">
              {m.thumbnails
                ? `${m.thumbnails.count} × ${m.thumbnails.tile_width}×${m.thumbnails.tile_height}, every ${m.thumbnails.interval_s}s`
                : 'not yet'}
            </dd>
            <dt className="flex items-center gap-1.5 text-ink-muted">
              <Captions aria-hidden className="size-4" /> Subtitles
            </dt>
            <dd className="text-xs leading-5 text-ink">
              {m.subtitles.length
                ? m.subtitles
                    .map((s) => `${s.language ?? 'und'}${s.kind === 'bitmap' ? ' (image)' : ''}`)
                    .join(', ')
                : 'none embedded'}
            </dd>
            {m.chapters.length > 0 && (
              <>
                <dt className="text-ink-muted">Chapters</dt>
                <dd className="text-xs leading-5 text-ink">
                  {m.chapters.length}:{' '}
                  {m.chapters
                    .slice(0, 4)
                    .map((c) => `${c.title ?? 'Untitled'} ${formatTimecode(c.start_s)}`)
                    .join(' · ')}
                  {m.chapters.length > 4 && ' …'}
                </dd>
              </>
            )}
          </dl>
          {overview?.url && (
            <div className="space-y-1.5">
              <p className="flex items-center gap-1.5 text-sm text-ink-muted">
                <AudioLines aria-hidden className="size-4" /> Waveform
              </p>
              <Waveform url={overview.url} duration={movie.duration_s} />
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

function Waveform({ url, duration }: { url: string; duration: number | null }) {
  const { data } = useQuery({
    // not the timeline's ['waveform-levels', url]: that one holds the processed zoom levels
    queryKey: ['waveform-raw', url],
    queryFn: () => getJson<Peaks>(url),
    staleTime: 60_000,
  });
  if (!data) return <Skeleton className="h-14 w-full" />;
  const n = data.length;
  if (!n)
    return <p className="text-xs text-ink-subtle">No audio track, so there is no waveform.</p>;
  const W = 600;
  const H = 56;
  const mid = H / 2;
  let top = `M0,${mid}`;
  let bottom = '';
  for (let i = 0; i < n; i++) {
    const x = (i / Math.max(1, n - 1)) * W;
    const max = data.data[i * 2 + 1] ?? 0;
    const min = data.data[i * 2] ?? 0;
    top += ` L${x.toFixed(1)},${(mid - (max / 128) * mid).toFixed(1)}`;
    bottom = ` L${x.toFixed(1)},${(mid - (min / 128) * mid).toFixed(1)}` + bottom;
  }
  const path = `${top}${bottom} Z`;
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className="h-14 w-full rounded-lg bg-surface-2"
      role="img"
      aria-label={`Audio waveform overview${duration ? ` for ${formatTimecode(duration)}` : ''}`}
    >
      <path d={path} className="fill-accent/70" />
    </svg>
  );
}
