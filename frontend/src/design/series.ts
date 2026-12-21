/* Categorical series for comparing films (P19 Compare). The dataviz reference palette's first four
 * slots, in fixed order and never cycled: a film keeps its slot when another is added or removed
 * (color follows the entity). Validated with the dataviz validator (adjacent pairs, the line-chart
 * case): light on #FFFFFF, dark on #13131A, both pass the CVD and normal-vision gates; three
 * light slots sit below 3:1, so every series is also direct-labelled, dash-coded and has a table
 * view (docs/DESIGN.md §3a). Not status colors and not emotion colors. */
export const SERIES = [
  { id: 1, light: '#257de0', dark: '#338ced', dash: '' },
  { id: 2, light: '#f47230', dark: '#e76624', dash: '6 4' },
  { id: 3, light: '#00b894', dark: '#00a888', dash: '2 3' },
  { id: 4, light: '#f2a600', dark: '#d28e05', dash: '8 3 2 3' },
] as const;

export const seriesVar = (i: number) => `rgb(var(--series-${(i % SERIES.length) + 1}))`;
export const seriesDash = (i: number) => SERIES[i % SERIES.length]?.dash ?? '';
