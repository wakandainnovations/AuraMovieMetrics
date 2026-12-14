import { Tooltip as T } from 'radix-ui';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

export const TooltipProvider = T.Provider;

export interface TooltipProps {
  content: ReactNode;
  shortcut?: ReactNode;
  side?: 'top' | 'right' | 'bottom' | 'left';
  children: ReactNode;
  className?: string;
}

/** Hover/focus hint. Never put essential information only in a tooltip. */
export function Tooltip({ content, shortcut, side = 'top', children, className }: TooltipProps) {
  return (
    <T.Root>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content
          side={side}
          sideOffset={6}
          className={cn(
            'z-tooltip flex animate-fade-in items-center gap-2 rounded-md bg-surface-3 px-2.5 py-1.5 text-xs text-ink shadow-2 ring-1 ring-border',
            className,
          )}
        >
          {content}
          {shortcut && <span className="text-ink-subtle">{shortcut}</span>}
        </T.Content>
      </T.Portal>
    </T.Root>
  );
}
