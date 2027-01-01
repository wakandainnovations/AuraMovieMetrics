import { AlertTriangle } from 'lucide-react';

import type { PartialFilm } from '@/lib/api';

const minutes = (s: number) => Math.round(s / 60);
const analysed = (p: PartialFilm) =>
  `Only ${minutes(p.analysed_s)} of ${minutes(p.full_s)} minutes analysed`;

/** In the library, for a film of which only a part was analysed. */
export function PartialNote({ partial }: { partial: PartialFilm }) {
  return (
    <p className="flex items-start gap-1.5 whitespace-normal text-xs text-warn">
      <AlertTriangle className="mt-0.5 size-3 shrink-0" aria-hidden />
      <span>{analysed(partial)}</span>
    </p>
  );
}

/** Above every page of such a film: its scores are not the whole film's. */
export function PartialBanner({ partial }: { partial: PartialFilm }) {
  return (
    <aside
      aria-label="Partial film"
      className="border-b border-warn/40 bg-warn/10 px-4 py-3 text-sm sm:px-6 lg:px-10"
    >
      <div className="mx-auto flex max-w-[1800px] items-start gap-2.5">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
        <p className="text-ink">
          <strong className="font-semibold">{analysed(partial)}.</strong> {partial.why} The rating
          and every score are for this part only, and other films do not learn from it.
        </p>
      </div>
    </aside>
  );
}
