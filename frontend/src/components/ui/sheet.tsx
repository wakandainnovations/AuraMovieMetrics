import { X } from 'lucide-react';
import { Dialog as D } from 'radix-ui';
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { DialogOverlay } from './dialog';

export const Sheet = D.Root;
export const SheetTrigger = D.Trigger;
export const SheetClose = D.Close;

export interface SheetContentProps extends Omit<
  ComponentPropsWithoutRef<typeof D.Content>,
  'title'
> {
  title: ReactNode;
  description?: ReactNode;
  side?: 'right' | 'left';
}

/** Side panel (detail views, filters on small screens). A modal dialog anchored to an edge. */
export const SheetContent = forwardRef<ElementRef<typeof D.Content>, SheetContentProps>(
  ({ className, title, description, side = 'right', children, ...props }, ref) => (
    <D.Portal>
      <DialogOverlay />
      <D.Content
        ref={ref}
        className={cn(
          'glass fixed inset-y-0 z-modal flex w-[min(28rem,calc(100vw-3rem))] flex-col shadow-3 ring-1 ring-border focus-visible:outline-none',
          side === 'right'
            ? 'right-0 rounded-l-2xl data-[state=open]:animate-slide-in-right'
            : 'left-0 rounded-r-2xl data-[state=open]:animate-slide-in-left',
          className,
        )}
        {...props}
      >
        <header className="flex items-start justify-between gap-4 border-b border-border px-6 py-5">
          <div className="space-y-1">
            <D.Title className="font-display text-lg font-semibold">{title}</D.Title>
            <D.Description className={description ? 'text-sm text-ink-muted' : 'sr-only'}>
              {description ?? title}
            </D.Description>
          </div>
          <D.Close
            aria-label="Close"
            className="-mr-2 rounded-lg p-2 text-ink-muted hover:bg-surface-2 hover:text-ink [&_svg]:size-4"
          >
            <X />
          </D.Close>
        </header>
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
      </D.Content>
    </D.Portal>
  ),
);
SheetContent.displayName = 'SheetContent';
