import { useEffect } from 'react';

/* PDF export = the browser's print dialog with a print stylesheet (styles/index.css @media print,
 * `print:` utilities). Paper wants the light theme, so the page switches to it for the print and
 * back afterwards. That covers both the Export button and ⌘P. */

let saved: { dark: boolean; light: boolean } | null = null;

function toLight() {
  const el = document.documentElement;
  if (saved) return;
  saved = { dark: el.classList.contains('dark'), light: el.classList.contains('light') };
  el.classList.remove('dark');
  el.classList.add('light');
}

function restore() {
  const el = document.documentElement;
  if (!saved) return;
  el.classList.toggle('dark', saved.dark);
  el.classList.toggle('light', saved.light);
  saved = null;
}

/** While mounted, printing (⌘P or `printReport`) uses the light theme. */
export function usePrintTheme() {
  useEffect(() => {
    window.addEventListener('beforeprint', toLight);
    window.addEventListener('afterprint', restore);
    return () => {
      window.removeEventListener('beforeprint', toLight);
      window.removeEventListener('afterprint', restore);
      restore();
    };
  }, []);
}

/** Opens the print dialog ("Save as PDF"). */
export function printReport() {
  toLight();
  // let the light tokens paint before the dialog snapshots the page
  requestAnimationFrame(() => {
    window.print();
    restore();
  });
}
