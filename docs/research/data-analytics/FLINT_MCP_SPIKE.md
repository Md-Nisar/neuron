# Flint MCP server spike (2026-12-21)

Evidence for [ADR 0019](../../decisions/0019-model-chosen-flint-charts.md). The package was
installed in an isolated scratch folder, outside the repository, and probed over stdio with a
small JSON-RPC client. Nothing from it is in Neuron.

## Package

- `flint-chart-mcp` 1.2.2, MIT, repository `microsoft/flint-chart`.
  - First published 2026-06-27; this version published 2026-12-16.
  - Flint 1.0 was released 2026-10-19 and 1.1 on 2026-11-15.
- Direct dependencies:
  - Flint and the backends: `flint-chart`, `vega`, `vega-lite`, `vega-interpreter`, `echarts`,
    `chart.js`;
  - rendering: `@napi-rs/canvas`, `@resvg/resvg-js`;
  - MCP: `@modelcontextprotocol/sdk`, `@modelcontextprotocol/ext-apps`;
  - `zod`.
- `npm audit` on the install reported 0 vulnerabilities.
- Command-line options that matter here:
  - `--transport stdio|http`;
  - `--backends`;
  - `--allowed-hosts` and `--allowed-origins`, which turn on DNS-rebinding protection;
  - `--disable-file-reference`.
- It needs no model key and no headless browser.

## Tools

- **`show`:** the MCP Apps card at `ui://flint-chart/view.html`.
- **`render_chart`:** a PNG or SVG.
- **`compile_chart`:** a native spec, with warnings and a computed size.
- **`validate_chart`:** errors, warnings and a "what to fix" report.
- **Catalogues:** `list_chart_types`, `list_interaction_presets`, `list_themes`.
- **`get_flint_skill`:** authoring instructions for the model, in five skills: `chart`, `theme`,
  `interaction`, `board` and `app`.
- **`validate_board`.**

The server's instructions tell the model to load the `chart` skill once, then call `show`, and to
fix and call it again when `show` returns errors.

## Findings

1. **Local file reads.**

   | Setting | Result for `data.url: "/etc/hostname"` |
   | --- | --- |
   | Default | Refused only by file type: "local files must be .json, .csv, or .tsv". Any such file is readable. |
   | `--disable-file-reference` | Refused: "local data.url file references are disabled". |

2. **Hostile labels.**
   - Bar categories used for the test:
     - `<img src=x onerror=alert(1)>`;
     - `"])+alert(1)+(["\\`;
     - `datum.x + ''`.
   - Where they ended up:
     - in `data.values`;
     - as quoted strings inside an axis `labelExpr`, which Flint generates to wrap long labels.
   - The expression parsed with Vega's own parser and called only `indexof` and `toString`. No
     label became code.
3. **Interactions.**
   - `validate_chart` accepted
     `interaction_spec: {interactions: [{type: "click-highlight"}, {type: "axis-highlight", options: {event: "hover"}}]}`
     with nothing to fix.
   - `compile_chart` emitted no `params`.
   - Flint's interaction skill says a mounted chart adds tooltips and legend focus.
   - The package exports `flint-chart/interactive/*`. Interactions are applied by the browser
     runtime at mount.
4. **Browser runtime** (`flint-chart` 1.2.2, measured on the published files before bundling):

   | File | Gzipped size |
   | --- | --- |
   | `dist/interactive/vegalite.js` (dispatcher) | 94 KB |
   | `dist/vegalite/interactive.js` | 614 KB |
   | `dist/vegalite/index.js` | 467 KB |

   - It creates two `<style>` elements:
     - tooltip styles;
     - `flint-filter-styles` for the range-filter preset, which is skipped if an element with
       that id exists.
   - It sets tooltip HTML with `innerHTML` through a vendored `vega-tooltip` `formatTooltip` with
     a `sanitize` option.
   - It also uses `innerHTML` for a toolbar icon and for canvas "furniture" markup.
   - No `eval` or `new Function` was found in the interactive Vega-Lite file.

## Not checked

- Behaviour in a browser under the deployed policy. That is PR 1 of ADR 0019's plan.
- The bundled size after Vite deduplicates Vega.
- Flint issue #129 (unescaped SVG values), which ADR 0018 recorded as open.
- The ECharts and Chart.js backends, and the `show` card.
