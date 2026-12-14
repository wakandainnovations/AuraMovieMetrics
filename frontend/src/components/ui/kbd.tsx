import type { HTMLAttributes } from 'react';

import { cn } from '@/lib/cn';

export const isMac =
  typeof navigator !== 'undefined' &&
  /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/** Platform-aware modifier: ⌘ on Apple, Ctrl elsewhere. */
export const MOD = isMac ? '⌘' : 'Ctrl';

export function Kbd({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return (
    <kbd
      className={cn(
        'inline-flex h-5 min-w-5 items-center justify-center rounded border border-border-strong/50 bg-surface-2 px-1 font-mono text-2xs font-medium text-ink-muted shadow-[inset_0_-1px_0_rgb(var(--border-strong)/0.4)]',
        className,
      )}
      {...props}
    />
  );
}
