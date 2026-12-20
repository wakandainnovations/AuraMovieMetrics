import { useEffect, useRef, useState } from 'react';

/** "S12" for a 0-based scene idx. */
export const sceneNo = (idx: number | null | undefined) => (idx == null ? null : `S${idx + 1}`);

/** Width of an element (for SVG charts drawn at their real pixel size). */
export function useElementWidth<T extends HTMLElement>(initial = 960) {
  const ref = useRef<T>(null);
  const [w, setW] = useState(initial);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => {
      const cw = e?.contentRect.width;
      if (cw && Math.abs(cw - w) > 1) setW(cw);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [w]);
  return [ref, w] as const;
}
