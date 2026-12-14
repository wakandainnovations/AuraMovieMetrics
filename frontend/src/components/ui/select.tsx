import { Check, ChevronDown } from 'lucide-react';
import { Select as S } from 'radix-ui';
import type { ReactNode } from 'react';

import { cn } from '@/lib/cn';

export interface SelectOption<V extends string> {
  value: V;
  label: ReactNode;
  icon?: ReactNode;
}

export interface SelectProps<V extends string> {
  value: V;
  onValueChange: (v: V) => void;
  options: readonly SelectOption<V>[];
  /** Accessible name when there is no visible <label>. */
  label?: string;
  id?: string;
  placeholder?: string;
  className?: string;
  size?: 'sm' | 'md';
  leading?: ReactNode;
}

export function Select<V extends string>({
  value,
  onValueChange,
  options,
  label,
  id,
  placeholder,
  className,
  size = 'md',
  leading,
}: SelectProps<V>) {
  return (
    <S.Root value={value} onValueChange={(v) => onValueChange(v as V)}>
      <S.Trigger
        id={id}
        aria-label={label}
        className={cn(
          'inline-flex min-w-0 items-center justify-between gap-2 rounded-lg border border-border-strong bg-surface-2 px-3 text-sm text-ink transition-colors duration-fast hover:border-ink-subtle focus-visible:border-accent-fg data-[placeholder]:text-ink-subtle [&_svg]:size-4',
          size === 'sm' ? 'h-8' : 'h-10',
          className,
        )}
      >
        <span className="flex min-w-0 items-center gap-2 truncate">
          {leading && <span className="text-ink-subtle">{leading}</span>}
          <S.Value placeholder={placeholder} />
        </span>
        <S.Icon className="text-ink-subtle">
          <ChevronDown />
        </S.Icon>
      </S.Trigger>
      <S.Portal>
        <S.Content
          position="popper"
          sideOffset={6}
          className="z-popover max-h-[var(--radix-select-content-available-height)] min-w-[var(--radix-select-trigger-width)] animate-pop-in overflow-hidden rounded-lg bg-surface-3 p-1 shadow-3 ring-1 ring-border"
        >
          <S.Viewport>
            {options.map((o) => (
              <S.Item
                key={o.value}
                value={o.value}
                className="relative flex cursor-default select-none items-center gap-2 rounded-md py-2 pl-8 pr-3 text-sm text-ink outline-none data-[highlighted]:bg-surface-2 data-[state=checked]:text-accent-fg [&_svg]:size-4"
              >
                <S.ItemIndicator className="absolute left-2">
                  <Check />
                </S.ItemIndicator>
                {o.icon}
                <S.ItemText>{o.label}</S.ItemText>
              </S.Item>
            ))}
          </S.Viewport>
        </S.Content>
      </S.Portal>
    </S.Root>
  );
}
