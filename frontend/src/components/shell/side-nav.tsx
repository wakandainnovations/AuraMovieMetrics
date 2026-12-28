import { Link } from '@tanstack/react-router';
import { PanelLeftClose, PanelLeftOpen } from 'lucide-react';

import { NAV_ITEMS } from '@/app/nav';
import { IconButton, Kbd, MOD, Sheet, SheetContent, Tooltip } from '@/components/ui';
import { cn } from '@/lib/cn';
import { useUiStore } from '@/lib/store';

/** Collapsible primary navigation. ⌘B toggles; collapsed items show tooltips. */
export function SideNav() {
  const collapsed = useUiStore((s) => s.navCollapsed);
  const toggle = useUiStore((s) => s.toggleNav);
  const main = NAV_ITEMS.filter((i) => i.to !== '/settings');
  const settings = NAV_ITEMS.find((i) => i.to === '/settings');

  return (
    <nav
      aria-label="Primary"
      className={cn(
        'sticky top-0 z-nav hidden h-screen shrink-0 flex-col md:flex border-r border-border bg-surface-1 transition-[width] duration-slow ease-out',
        collapsed ? 'w-[68px]' : 'w-60',
      )}
    >
      <div className={cn('flex h-16 items-center gap-3 px-4', collapsed && 'justify-center px-0')}>
        <Logo />
        {!collapsed && (
          <div className="leading-tight">
            <p className="font-display text-[17px] font-semibold tracking-tight text-ink">Aura</p>
            <p className="text-2xs uppercase tracking-[0.2em] text-ink-subtle">Movie Metrics</p>
          </div>
        )}
      </div>
      <ul className="mt-2 flex flex-1 flex-col gap-1 px-3">
        {main.map((item) => (
          <li key={item.to}>
            <NavLink item={item} collapsed={collapsed} />
          </li>
        ))}
      </ul>
      <div className="flex flex-col gap-1 border-t border-border px-3 py-3">
        {settings && <NavLink item={settings} collapsed={collapsed} />}
        <IconButton
          label={collapsed ? 'Expand navigation' : 'Collapse navigation'}
          shortcut={<Kbd>{MOD}B</Kbd>}
          onClick={toggle}
          aria-expanded={!collapsed}
          className={cn('mt-1', collapsed ? 'mx-auto' : 'ml-auto')}
          size="sm"
        >
          {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
        </IconButton>
      </div>
    </nav>
  );
}

/** The same navigation on phones: a sheet opened from the top bar. */
export function MobileNav() {
  const open = useUiStore((s) => s.menuOpen);
  const setOpen = useUiStore((s) => s.setMenuOpen);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetContent side="left" title="Aura Movie Metrics" className="w-72">
        <nav aria-label="Primary">
          <ul className="flex flex-col gap-1">
            {NAV_ITEMS.map((item) => (
              <li key={item.to}>
                <NavLink item={item} collapsed={false} onNavigate={() => setOpen(false)} />
              </li>
            ))}
          </ul>
        </nav>
      </SheetContent>
    </Sheet>
  );
}

function NavLink({
  item,
  collapsed,
  onNavigate,
}: {
  item: (typeof NAV_ITEMS)[number];
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const Icon = item.icon;
  const link = (
    <Link
      to={item.to}
      {...(onNavigate ? { onClick: onNavigate } : {})}
      aria-label={collapsed ? item.label : undefined}
      className={cn(
        'group relative flex h-10 items-center gap-3 rounded-lg px-3 text-sm font-medium text-ink-muted transition-colors duration-fast ease-out hover:bg-surface-2 hover:text-ink',
        'data-[status=active]:bg-surface-2 data-[status=active]:text-ink',
        collapsed && 'justify-center px-0',
      )}
    >
      <span
        aria-hidden
        className="absolute -left-3 top-2 h-6 w-1 scale-y-0 rounded-r-full bg-accent transition-transform duration-base ease-out group-data-[status=active]:scale-y-100"
      />
      <Icon
        className="size-[18px] shrink-0 group-data-[status=active]:text-accent-fg"
        aria-hidden
      />
      {!collapsed && <span className="truncate">{item.label}</span>}
    </Link>
  );
  return collapsed ? (
    <Tooltip content={item.label} side="right">
      {link}
    </Tooltip>
  ) : (
    link
  );
}

export function Logo({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden className="shrink-0">
      <defs>
        <linearGradient id="amm-logo" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#FFD27A" />
          <stop offset="100%" stopColor="#E8A317" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill="url(#amm-logo)" />
      {/* aperture ring + waveform: the virtual audience "watching" */}
      <circle cx="16" cy="16" r="9" fill="none" stroke="#1A1408" strokeWidth="2" opacity="0.85" />
      <path
        d="M9 16h3l2-4 3 8 2-4h4"
        fill="none"
        stroke="#1A1408"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
