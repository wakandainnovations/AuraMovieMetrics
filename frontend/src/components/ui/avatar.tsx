import { Crown } from 'lucide-react';
import { Avatar as A } from 'radix-ui';

import { cn } from '@/lib/cn';

export interface AvatarProps {
  name: string;
  src?: string | null;
  size?: number;
  /** Lead rank (1 = protagonist). Shows a crown badge. */
  leadRank?: number | null;
  /** Speaking right now: pulsing accent ring (static ring under reduced motion). */
  speaking?: boolean;
  className?: string;
}

function initials(name: string) {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase())
    .join('');
}

/** Hue from the name so placeholder avatars are stable but varied (decorative only). */
function nameHue(name: string) {
  let h = 0;
  for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

/** Face thumbnail with lead badge and speaking indicator (Screening Room "On Screen" rail). */
export function Avatar({ name, src, size = 40, leadRank, speaking, className }: AvatarProps) {
  const label = `${name}${leadRank ? `, lead #${leadRank}` : ''}${speaking ? ', speaking' : ''}`;
  return (
    <span
      className={cn('relative inline-block shrink-0', className)}
      style={{ width: size, height: size }}
      role="img"
      aria-label={label}
    >
      <A.Root
        className={cn(
          'block size-full overflow-hidden rounded-full ring-2 ring-surface-1',
          speaking && 'animate-speak-pulse outline outline-2 outline-offset-2 outline-accent',
        )}
      >
        {src && <A.Image src={src} alt="" className="size-full object-cover" />}
        <A.Fallback
          delayMs={src ? 300 : 0}
          className="grid size-full place-items-center font-semibold text-white"
          style={{
            fontSize: size * 0.38,
            background: `linear-gradient(135deg, hsl(${nameHue(name)} 30% 34%), hsl(${(nameHue(name) + 40) % 360} 30% 22%))`,
          }}
        >
          <span aria-hidden>{initials(name)}</span>
        </A.Fallback>
      </A.Root>
      {leadRank != null && leadRank > 0 && (
        <span
          aria-hidden
          className="absolute -bottom-0.5 -right-0.5 grid place-items-center rounded-full bg-accent text-accent-ink ring-2 ring-surface-1"
          style={{ width: Math.max(16, size * 0.4), height: Math.max(16, size * 0.4) }}
        >
          {leadRank === 1 ? (
            <Crown className="size-2.5" strokeWidth={2.5} />
          ) : (
            <span className="text-[9px] font-bold">{leadRank}</span>
          )}
        </span>
      )}
    </span>
  );
}
