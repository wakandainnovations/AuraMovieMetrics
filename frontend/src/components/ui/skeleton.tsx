import type { HTMLAttributes } from 'react';

import { cn } from '@/lib/cn';

/** Loading placeholder with a slow shimmer (static under reduced motion). */
export function Skeleton({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      aria-hidden
      className={cn('skeleton-shimmer animate-shimmer rounded-lg', className)}
      {...props}
    />
  );
}
