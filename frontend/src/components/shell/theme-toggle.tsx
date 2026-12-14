import { Moon, Sun } from 'lucide-react';

import { IconButton } from '@/components/ui';
import { useUiStore } from '@/lib/store';

export function ThemeToggle() {
  const theme = useUiStore((s) => s.theme);
  const toggle = useUiStore((s) => s.toggleTheme);
  const next = theme === 'dark' ? 'light' : 'dark';
  return (
    <IconButton label={`Switch to ${next} theme`} onClick={toggle} size="sm" className="size-9">
      {theme === 'dark' ? <Sun /> : <Moon />}
    </IconButton>
  );
}
