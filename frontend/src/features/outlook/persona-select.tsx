import { Check, ChevronsUpDown } from 'lucide-react';
import { useId, useState } from 'react';

import { cn } from '@/lib/cn';

/* The audience picker (P25): an ARIA 1.2 editable combobox. Arrow keys move, Enter picks, Escape
 * closes, typing filters; focus never leaves the input. */

export interface AudienceOption {
  id: string;
  label: string;
  hint?: string | undefined;
}

export function PersonaSelect({
  label = 'Audience',
  options,
  value,
  onChange,
  className,
}: {
  label?: string;
  options: AudienceOption[];
  value: string;
  onChange: (id: string) => void;
  className?: string;
}) {
  const uid = useId();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState<string | null>(null); // null = not typing
  const [active, setActive] = useState(0);
  const current = options.find((o) => o.id === value);
  const needle = (text ?? '').trim().toLowerCase();
  const shown = needle ? options.filter((o) => o.label.toLowerCase().includes(needle)) : options;
  const at = Math.min(active, shown.length - 1);

  const show = () => {
    if (open) return;
    setActive(
      Math.max(
        0,
        options.findIndex((o) => o.id === value),
      ),
    );
    setOpen(true);
  };
  const close = () => {
    setOpen(false);
    setText(null);
  };
  const pick = (o: AudienceOption | undefined) => {
    if (o && o.id !== value) onChange(o.id);
    close();
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    const n = shown.length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!open) show();
      else if (n) setActive((at + (e.key === 'ArrowDown' ? 1 : n - 1)) % n);
    } else if (open && (e.key === 'Home' || e.key === 'End')) {
      e.preventDefault();
      setActive(e.key === 'Home' ? 0 : n - 1);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (open) pick(shown[at]);
      else show();
    } else if (e.key === 'Escape' && open) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  };

  return (
    <div className={cn('relative w-64', className)}>
      <label htmlFor={`${uid}-in`} className="mb-1.5 block text-xs font-medium text-ink-muted">
        {label}
      </label>
      <div className="relative">
        <input
          id={`${uid}-in`}
          role="combobox"
          aria-expanded={open}
          aria-controls={`${uid}-list`}
          aria-autocomplete="list"
          aria-activedescendant={open && shown[at] ? `${uid}-${shown[at].id}` : undefined}
          autoComplete="off"
          spellCheck={false}
          value={text ?? current?.label ?? ''}
          onChange={(e) => {
            // the caret may sit after the chosen label: what is typed there is the filter
            const v = e.target.value;
            const own = current?.label ?? '';
            setText(text === null && own && v.startsWith(own) ? v.slice(own.length) : v);
            setActive(0);
            setOpen(true);
          }}
          onFocus={(e) => e.target.select()}
          onClick={show}
          onBlur={close}
          onKeyDown={onKeyDown}
          className="h-10 w-full rounded-xl border border-border-strong bg-surface-2 pl-3 pr-9 text-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-fg"
        />
        <ChevronsUpDown
          className="pointer-events-none absolute right-3 top-3 size-4 text-ink-subtle"
          aria-hidden
        />
      </div>
      <ul
        id={`${uid}-list`}
        role="listbox"
        aria-label={label}
        hidden={!open}
        className="absolute z-popover mt-2 max-h-80 w-full min-w-72 overflow-y-auto rounded-xl bg-surface-3 p-1 shadow-3 ring-1 ring-border"
      >
        {shown.map((o, i) => (
          <li
            key={o.id}
            id={`${uid}-${o.id}`}
            role="option"
            aria-selected={o.id === value}
            // keep focus in the input: blur would close the list before the click lands
            onMouseDown={(e) => e.preventDefault()}
            onMouseMove={() => setActive(i)}
            onClick={() => pick(o)}
            className={cn(
              'flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-sm text-ink',
              i === at && 'bg-surface-1 ring-1 ring-accent-fg',
            )}
          >
            <Check
              className={cn('size-4 shrink-0 text-accent-fg', o.id !== value && 'invisible')}
              aria-hidden
            />
            <span className="min-w-0">
              {o.label}
              {o.hint && <span className="block text-2xs text-ink-muted">{o.hint}</span>}
            </span>
          </li>
        ))}
        {shown.length === 0 && (
          <li role="option" aria-selected={false} aria-disabled className="px-3 py-2 text-sm">
            No audience matches
          </li>
        )}
      </ul>
    </div>
  );
}
