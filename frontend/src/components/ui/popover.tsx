import { Popover as P } from 'radix-ui';
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef } from 'react';

import { cn } from '@/lib/cn';

export const Popover = P.Root;
export const PopoverTrigger = P.Trigger;
export const PopoverClose = P.Close;

export const PopoverContent = forwardRef<
  ElementRef<typeof P.Content>,
  ComponentPropsWithoutRef<typeof P.Content>
>(({ className, sideOffset = 8, align = 'start', ...props }, ref) => (
  <P.Portal>
    <P.Content
      ref={ref}
      sideOffset={sideOffset}
      align={align}
      className={cn(
        'z-popover w-72 animate-pop-in rounded-xl bg-surface-3 p-4 text-sm text-ink shadow-3 ring-1 ring-border focus-visible:outline-none',
        className,
      )}
      {...props}
    />
  </P.Portal>
));
PopoverContent.displayName = 'PopoverContent';
