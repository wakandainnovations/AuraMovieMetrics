import { cva, type VariantProps } from 'class-variance-authority';
import type { HTMLAttributes } from 'react';

import { cn } from '@/lib/cn';

export const badgeVariants = cva(
  'inline-flex items-center gap-1 whitespace-nowrap rounded-full font-medium [&_svg]:size-3.5',
  {
    variants: {
      tone: {
        neutral: 'bg-surface-3 text-ink-muted',
        accent: 'bg-accent/15 text-accent-fg',
        ok: 'bg-ok/15 text-ok',
        warn: 'bg-warn/15 text-warn',
        bad: 'bg-bad/15 text-bad',
        info: 'bg-info/15 text-info',
        outline: 'ring-1 ring-inset ring-border-strong/60 text-ink-muted',
      },
      size: { sm: 'h-5 px-2 text-2xs', md: 'h-6 px-2.5 text-xs' },
    },
    defaultVariants: { tone: 'neutral', size: 'md' },
  },
);

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, tone, size, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ tone, size }), className)} {...props} />;
}
