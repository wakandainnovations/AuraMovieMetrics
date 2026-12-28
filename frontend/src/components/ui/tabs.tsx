import { Tabs as T } from 'radix-ui';
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef } from 'react';

import { cn } from '@/lib/cn';

export const Tabs = T.Root;

export const TabsList = forwardRef<
  ElementRef<typeof T.List>,
  ComponentPropsWithoutRef<typeof T.List>
>(({ className, ...props }, ref) => (
  <T.List
    ref={ref}
    className={cn(
      'inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-xl bg-surface-2 p-1',
      className,
    )}
    {...props}
  />
));
TabsList.displayName = 'TabsList';

export const TabsTrigger = forwardRef<
  ElementRef<typeof T.Trigger>,
  ComponentPropsWithoutRef<typeof T.Trigger>
>(({ className, ...props }, ref) => (
  <T.Trigger
    ref={ref}
    className={cn(
      'inline-flex h-8 items-center gap-2 rounded-lg px-3 text-sm font-medium text-ink-muted transition-[background-color,color,box-shadow] duration-fast ease-out hover:text-ink data-[state=active]:bg-surface-1 data-[state=active]:text-ink data-[state=active]:shadow-1 [&_svg]:size-4',
      className,
    )}
    {...props}
  />
));
TabsTrigger.displayName = 'TabsTrigger';

export const TabsContent = forwardRef<
  ElementRef<typeof T.Content>,
  ComponentPropsWithoutRef<typeof T.Content>
>(({ className, ...props }, ref) => (
  <T.Content
    ref={ref}
    className={cn('mt-4 animate-fade-in focus-visible:outline-none', className)}
    {...props}
  />
));
TabsContent.displayName = 'TabsContent';
