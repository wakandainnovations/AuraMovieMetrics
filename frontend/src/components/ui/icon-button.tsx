import { cva, type VariantProps } from 'class-variance-authority';
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';

import { cn } from '@/lib/cn';

import { Tooltip } from './tooltip';

const iconButtonVariants = cva(
  'inline-flex shrink-0 items-center justify-center rounded-lg transition-[background-color,color,transform] duration-fast ease-out active:scale-95 disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        ghost: 'text-ink-muted hover:bg-surface-2 hover:text-ink',
        secondary: 'bg-surface-2 text-ink hover:bg-surface-3',
        primary: 'bg-accent text-accent-ink hover:bg-accent-hover',
      },
      size: {
        sm: 'size-8 [&_svg]:size-4',
        md: 'size-10 [&_svg]:size-[18px]',
        lg: 'size-12 [&_svg]:size-5',
      },
    },
    defaultVariants: { variant: 'ghost', size: 'md' },
  },
);

export interface IconButtonProps
  extends
    Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'aria-label'>,
    VariantProps<typeof iconButtonVariants> {
  /** Required: icon-only controls need an accessible name. Also shown as the tooltip. */
  label: string;
  /** Optional shortcut shown in the tooltip. */
  shortcut?: ReactNode;
  tooltip?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(
  ({ label, shortcut, tooltip = true, className, variant, size, children, ...props }, ref) => {
    const btn = (
      <button
        ref={ref}
        type="button"
        aria-label={label}
        className={cn(iconButtonVariants({ variant, size }), className)}
        {...props}
      >
        {children}
      </button>
    );
    return tooltip ? (
      <Tooltip content={label} shortcut={shortcut}>
        {btn}
      </Tooltip>
    ) : (
      btn
    );
  },
);
IconButton.displayName = 'IconButton';
