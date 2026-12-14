import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from 'lucide-react';
import { Toast as T } from 'radix-ui';
import type { ReactNode } from 'react';
import { create } from 'zustand';

import { cn } from '@/lib/cn';

export type ToastTone = 'info' | 'success' | 'warning' | 'error';

interface ToastItem {
  id: number;
  tone: ToastTone;
  title: ReactNode;
  description?: ReactNode;
  action?: { label: string; onClick: () => void };
  duration?: number;
}

interface ToastState {
  toasts: ToastItem[];
  push: (t: Omit<ToastItem, 'id'>) => number;
  dismiss: (id: number) => void;
}

let nextId = 1;
export const useToastStore = create<ToastState>((set) => ({
  toasts: [],
  push: (t) => {
    const id = nextId++;
    set((s) => ({ toasts: [...s.toasts.slice(-3), { ...t, id }] }));
    return id;
  },
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}));

type ToastOpts = Omit<ToastItem, 'id' | 'tone' | 'title'>;
const make =
  (tone: ToastTone) =>
  (title: ReactNode, opts: ToastOpts = {}) =>
    useToastStore.getState().push({ tone, title, ...opts });

/** Imperative API: `toast.success('Queued', { description: '…' })`. */
export const toast = Object.assign(make('info'), {
  success: make('success'),
  warning: make('warning'),
  error: make('error'),
  dismiss: (id: number) => useToastStore.getState().dismiss(id),
});

const TONE: Record<ToastTone, { icon: ReactNode; cls: string; label: string }> = {
  info: { icon: <Info />, cls: 'text-info', label: 'Info' },
  success: { icon: <CircleCheck />, cls: 'text-ok', label: 'Success' },
  warning: { icon: <TriangleAlert />, cls: 'text-warn', label: 'Warning' },
  error: { icon: <CircleAlert />, cls: 'text-bad', label: 'Error' },
};

/** Mount once (AppShell). Renders the toast queue in an aria-live region (Radix). */
export function Toaster() {
  const toasts = useToastStore((s) => s.toasts);
  const dismiss = useToastStore((s) => s.dismiss);
  return (
    <T.Provider swipeDirection="right" duration={5000}>
      {toasts.map((t) => {
        const tone = TONE[t.tone];
        return (
          <T.Root
            key={t.id}
            type={t.tone === 'error' ? 'foreground' : 'background'}
            {...(t.duration ? { duration: t.duration } : {})}
            onOpenChange={(open) => !open && dismiss(t.id)}
            className="glass group pointer-events-auto flex w-full items-start gap-3 rounded-xl p-4 shadow-3 ring-1 ring-border data-[state=open]:animate-toast-in data-[state=closed]:animate-fade-out data-[swipe=move]:translate-x-[var(--radix-toast-swipe-move-x)] data-[swipe=end]:animate-fade-out"
          >
            <span
              className={cn('mt-0.5 [&_svg]:size-5', tone.cls)}
              role="img"
              aria-label={tone.label}
            >
              {tone.icon}
            </span>
            <div className="min-w-0 flex-1 space-y-1">
              <T.Title className="text-sm font-semibold text-ink">{t.title}</T.Title>
              {t.description && (
                <T.Description className="text-sm text-ink-muted">{t.description}</T.Description>
              )}
              {t.action && (
                <T.Action altText={t.action.label} asChild>
                  <button
                    type="button"
                    onClick={t.action.onClick}
                    className="mt-1 text-sm font-medium text-accent-fg hover:underline"
                  >
                    {t.action.label}
                  </button>
                </T.Action>
              )}
            </div>
            <T.Close
              aria-label="Dismiss"
              className="rounded-md p-1 text-ink-subtle hover:bg-surface-2 hover:text-ink [&_svg]:size-4"
            >
              <X />
            </T.Close>
          </T.Root>
        );
      })}
      <T.Viewport className="fixed bottom-0 right-0 z-toast flex w-[min(24rem,100vw)] flex-col gap-2 p-4 outline-none" />
    </T.Provider>
  );
}
