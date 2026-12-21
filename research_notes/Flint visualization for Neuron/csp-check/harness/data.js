export const rows = [
  { region: 'North', revenue: 120 }, { region: 'South', revenue: 90 },
  { region: 'East', revenue: 150 }, { region: 'West', revenue: 70 },
  { region: 'Central', revenue: 110 }, { region: 'Coast', revenue: 95 },
  { region: 'Hills', revenue: 60 }, { region: 'Lakes', revenue: 130 },
  { region: 'Plains', revenue: 85 }, { region: 'Valley', revenue: 140 },
];
export const vlSpec = {
  $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
  width: 480, height: 260, data: { values: rows },
  mark: { type: 'bar', tooltip: true },
  encoding: { x: { field: 'region', type: 'nominal', sort: '-y' }, y: { field: 'revenue', type: 'quantitative' } },
};
export const flintInput = {
  data: { values: rows },
  semantic_types: { region: 'Category', revenue: 'Quantity' },
  chart_spec: { chartType: 'Bar Chart', encodings: { x: { field: 'region' }, y: { field: 'revenue' } } },
};
export function done(ok, extra = {}) { window.__done = { ok, ...extra }; }
