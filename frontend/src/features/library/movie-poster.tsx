import { useState } from 'react';

import { emotionColor } from '@/design/emotions';
import type { MovieSummary } from '@/lib/api';
import { cn } from '@/lib/cn';
import { useTheme } from '@/lib/theme';

function hash(s: string) {
  let h = 2166136261;
  for (const c of s) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return h >>> 0;
}

/**
 * Poster: TMDB art when available; otherwise a generated "key art" from the movie's dominant
 * audience emotions (or graphite if not analyzed yet) with the title set in the display serif.
 */
export function MoviePoster({
  movie,
  className,
  compact,
}: {
  movie: MovieSummary;
  className?: string;
  compact?: boolean;
}) {
  const [broken, setBroken] = useState(false);
  const theme = useTheme();
  if (movie.poster_url && !broken)
    return (
      <img
        src={movie.poster_url}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
        className={cn('size-full object-cover', className)}
      />
    );

  const h = hash(movie.title);
  const cols = movie.top_emotions.length
    ? movie.top_emotions.map((e) => emotionColor(e.family, 'dark'))
    : ['#3A3A4A', '#2A2A36', '#F5B841'];
  const [c1, c2 = c1, c3 = c2] = cols;
  const x1 = 20 + (h % 60);
  const y1 = 10 + ((h >> 8) % 40);
  const x2 = 30 + ((h >> 16) % 50);
  const angle = (h >> 4) % 360;
  const muted = movie.top_emotions.length === 0;

  return (
    <div
      aria-hidden
      className={cn('relative size-full overflow-hidden bg-[#0E0E14]', className)}
      style={{
        backgroundImage: [
          `radial-gradient(120% 70% at ${x1}% ${y1}%, ${c1}${muted ? '33' : 'CC'} 0%, transparent 60%)`,
          `radial-gradient(90% 60% at ${x2}% 85%, ${c2}${muted ? '26' : '99'} 0%, transparent 65%)`,
          `conic-gradient(from ${angle}deg at 70% 40%, ${c3}${muted ? '14' : '40'}, transparent 30%, ${c3}${muted ? '0d' : '26'} 60%, transparent)`,
          'linear-gradient(180deg, #0B0B0F00 40%, #0B0B0FE6 100%)',
        ].join(','),
      }}
    >
      {/* film grain */}
      <svg
        className="absolute inset-0 size-full opacity-[0.18] mix-blend-overlay"
        xmlns="http://www.w3.org/2000/svg"
      >
        <filter id={`grain-${movie.id}`}>
          <feTurbulence
            type="fractalNoise"
            baseFrequency="0.9"
            numOctaves="2"
            stitchTiles="stitch"
          />
        </filter>
        <rect width="100%" height="100%" filter={`url(#grain-${movie.id})`} />
      </svg>
      {!compact && (
        <div className="absolute inset-x-0 bottom-0 p-4">
          {movie.original_title && (
            <p className="mb-1 truncate text-xs text-white/70">{movie.original_title}</p>
          )}
          <p className="font-display text-[22px] font-semibold leading-[1.05] tracking-tight text-white [text-shadow:0_2px_12px_rgb(0_0_0/0.5)]">
            {movie.title}
          </p>
        </div>
      )}
      {compact && (
        <span className="absolute inset-0 grid place-items-center font-display text-sm font-semibold text-white/90">
          {movie.title.slice(0, 1)}
        </span>
      )}
      {theme === 'light' && <div className="absolute inset-0 ring-1 ring-inset ring-black/10" />}
    </div>
  );
}
