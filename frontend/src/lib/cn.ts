import { clsx, type ClassValue } from 'clsx';
import { extendTailwindMerge } from 'tailwind-merge';

// Teach tailwind-merge our custom scales so `cn('shadow-1', 'shadow-2')` dedupes correctly.
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      shadow: [{ shadow: ['1', '2', '3', 'glow'] }],
      'font-size': [{ text: ['2xs'] }],
      z: [
        {
          z: ['base', 'raised', 'sticky', 'nav', 'overlay', 'modal', 'popover', 'toast', 'tooltip'],
        },
      ],
    },
  },
});

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
