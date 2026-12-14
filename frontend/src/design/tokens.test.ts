import { describe, expect, it } from 'vitest';

import { contrast } from '@/lib/color';

import { COLOR_TOKENS, SURFACE_TOKENS, TEXT_TOKENS } from './tokens';

describe.each(['dark', 'light'] as const)('%s theme tokens (WCAG AA)', (theme) => {
  const t = COLOR_TOKENS[theme];
  it.each(TEXT_TOKENS)('%s text reaches 4.5:1 on every surface', (tok) => {
    for (const s of SURFACE_TOKENS)
      expect(contrast(t[tok], t[s]), `${tok} on ${s}`).toBeGreaterThanOrEqual(4.5);
  });
  it('control borders reach 3:1 on every surface', () => {
    for (const s of SURFACE_TOKENS)
      expect(contrast(t['border-strong'], t[s])).toBeGreaterThanOrEqual(3);
  });
  it('text on the accent fill reaches 4.5:1', () => {
    expect(contrast(t['accent-ink'], t.accent)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(t['accent-ink'], t['accent-hover'])).toBeGreaterThanOrEqual(4.5);
  });
  it('the focus ring color (accent-fg) reaches 3:1 on every surface', () => {
    for (const s of SURFACE_TOKENS)
      expect(contrast(t['accent-fg'], t[s])).toBeGreaterThanOrEqual(3);
  });
});
