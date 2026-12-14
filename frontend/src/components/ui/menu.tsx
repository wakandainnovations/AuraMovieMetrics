import { Check, Circle } from 'lucide-react';
import { DropdownMenu as M } from 'radix-ui';
import { forwardRef, type ComponentPropsWithoutRef, type ElementRef, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

/* Dropdown menu (Radix): roving focus, type-ahead, Esc to close, radio + checkbox items. */

export const Menu = M.Root;
export const MenuTrigger = M.Trigger;
export const MenuGroup = M.Group;
export const MenuRadioGroup = M.RadioGroup;

export const MenuContent = forwardRef<
  ElementRef<typeof M.Content>,
  ComponentPropsWithoutRef<typeof M.Content>
>(({ className, sideOffset = 6, align = 'end', ...props }, ref) => (
  <M.Portal>
    <M.Content
      ref={ref}
      sideOffset={sideOffset}
      align={align}
      className={cn(
        'z-popover min-w-44 animate-pop-in rounded-xl bg-surface-3 p-1 text-sm text-ink shadow-3 ring-1 ring-border focus-visible:outline-none',
        className,
      )}
      {...props}
    />
  </M.Portal>
));
MenuContent.displayName = 'MenuContent';

const itemCls =
  'relative flex cursor-default select-none items-center gap-2 rounded-lg py-1.5 pl-8 pr-3 outline-none transition-colors duration-fast data-[disabled]:pointer-events-none data-[highlighted]:bg-surface-2 data-[disabled]:opacity-50 [&_svg]:size-4';

export const MenuItem = forwardRef<
  ElementRef<typeof M.Item>,
  ComponentPropsWithoutRef<typeof M.Item> & { icon?: ReactNode; hint?: ReactNode }
>(({ className, icon, hint, children, ...props }, ref) => (
  <M.Item ref={ref} className={cn(itemCls, className)} {...props}>
    {icon && <span className="absolute left-2.5 text-ink-muted">{icon}</span>}
    <span className="flex-1">{children}</span>
    {hint && <span className="text-2xs text-ink-subtle">{hint}</span>}
  </M.Item>
));
MenuItem.displayName = 'MenuItem';

export const MenuCheckboxItem = forwardRef<
  ElementRef<typeof M.CheckboxItem>,
  ComponentPropsWithoutRef<typeof M.CheckboxItem> & { hint?: ReactNode }
>(({ className, hint, children, ...props }, ref) => (
  <M.CheckboxItem ref={ref} className={cn(itemCls, className)} {...props}>
    <M.ItemIndicator className="absolute left-2.5 text-accent-fg">
      <Check aria-hidden />
    </M.ItemIndicator>
    <span className="flex-1">{children}</span>
    {hint && <span className="text-2xs text-ink-subtle">{hint}</span>}
  </M.CheckboxItem>
));
MenuCheckboxItem.displayName = 'MenuCheckboxItem';

export const MenuRadioItem = forwardRef<
  ElementRef<typeof M.RadioItem>,
  ComponentPropsWithoutRef<typeof M.RadioItem>
>(({ className, children, ...props }, ref) => (
  <M.RadioItem ref={ref} className={cn(itemCls, className)} {...props}>
    <M.ItemIndicator className="absolute left-3 text-accent-fg">
      <Circle aria-hidden className="!size-2 fill-current" />
    </M.ItemIndicator>
    {children}
  </M.RadioItem>
));
MenuRadioItem.displayName = 'MenuRadioItem';

export function MenuLabel({ children }: { children: ReactNode }) {
  return (
    <M.Label className="px-3 pb-1 pt-2 text-2xs font-medium uppercase tracking-wider text-ink-subtle">
      {children}
    </M.Label>
  );
}

export const MenuSeparator = () => <M.Separator className="my-1 h-px bg-border" />;
