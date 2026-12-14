import { X } from 'lucide-react';
import { Dialog as D } from 'radix-ui';
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

export const Dialog = D.Root;
export const DialogTrigger = D.Trigger;
export const DialogClose = D.Close;

export const DialogOverlay = forwardRef<
  ElementRef<typeof D.Overlay>,
  ComponentPropsWithoutRef<typeof D.Overlay>
>(({ className, ...props }, ref) => (
  <D.Overlay
    ref={ref}
    className={cn(
      'fixed inset-0 z-overlay bg-scrim/60 backdrop-blur-sm data-[state=open]:animate-fade-in data-[state=closed]:animate-fade-out',
      className,
    )}
    {...props}
  />
));
DialogOverlay.displayName = 'DialogOverlay';

export interface DialogContentProps extends Omit<
  ComponentPropsWithoutRef<typeof D.Content>,
  'title'
> {
  title: ReactNode;
  description?: ReactNode;
  footer?: ReactNode;
  size?: 'sm' | 'md' | 'lg';
}

export const DialogContent = forwardRef<ElementRef<typeof D.Content>, DialogContentProps>(
  ({ className, title, description, footer, size = 'md', children, ...props }, ref) => (
    <D.Portal>
      <DialogOverlay />
      <D.Content
        ref={ref}
        className={cn(
          'glass fixed left-1/2 top-1/2 z-modal flex max-h-[85vh] w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl shadow-3 ring-1 ring-border data-[state=open]:animate-pop-in focus-visible:outline-none',
          { sm: 'max-w-sm', md: 'max-w-lg', lg: 'max-w-2xl' }[size],
          className,
        )}
        {...props}
      >
        <header className="flex items-start justify-between gap-4 px-6 pb-2 pt-6">
          <div className="space-y-1">
            <D.Title className="font-display text-xl font-semibold text-ink">{title}</D.Title>
            {description ? (
              <D.Description className="text-sm text-ink-muted">{description}</D.Description>
            ) : (
              <D.Description className="sr-only">{title}</D.Description>
            )}
          </div>
          <D.Close
            aria-label="Close"
            className="-mr-2 -mt-1 rounded-lg p-2 text-ink-muted transition-colors duration-fast hover:bg-surface-2 hover:text-ink [&_svg]:size-4"
          >
            <X />
          </D.Close>
        </header>
        <div className="overflow-y-auto px-6 py-4">{children}</div>
        {footer && (
          <footer className="flex items-center justify-end gap-2 border-t border-border px-6 py-4">
            {footer}
          </footer>
        )}
      </D.Content>
    </D.Portal>
  ),
);
DialogContent.displayName = 'DialogContent';
