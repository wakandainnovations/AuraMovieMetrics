import { describe, expect, it } from 'vitest';

import { formatRuntime, formatTimecode } from './format';

describe('formatTimecode', () => {
  it.each([
    [0, {}, '00:00'],
    [59.9, {}, '00:59'],
    [6127.5, {}, '1:42:07'],
    [6127.5, { fps: 24 }, '1:42:07:12'],
    [42, { forceHours: true }, '0:00:42'],
    [-1, {}, '--:--'],
    [Number.NaN, {}, '--:--'],
  ])('%s %o → %s', (s, opts, out) => expect(formatTimecode(s, opts)).toBe(out));
});

describe('formatRuntime', () => {
  it('formats hours and minutes', () => {
    expect(formatRuntime(9240)).toBe('2h 34m');
    expect(formatRuntime(2820)).toBe('47m');
    expect(formatRuntime(3600)).toBe('1h 00m');
    expect(formatRuntime(null)).toBe('—');
  });
});
