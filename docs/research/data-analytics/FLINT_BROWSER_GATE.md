# Flint browser gate (2026-12-21)

Step 1 of [ADR 0019](../../decisions/0019-model-chosen-flint-charts.md)'s plan. The question was
whether Flint's interactive Vega-Lite runtime can draw charts under Neuron's deployed content
security policy, unchanged, with hostile labels and no HTML injection.

**Result: it passes, with one stylesheet and one display rule.**

![Flint charts under the deployed policy](assets/flint-browser-gate.png)

The screenshot shows a bar chart and a line chart drawn by Flint under the deployed headers. The
labels are hostile markup and render as text. The second bar was clicked, so click-highlight
dims the others. The tooltip is styled and escapes HTML.

## Set-up

- **Harness:** [`flint-gate/`](flint-gate/) holds the page, the mount script, a static server
  and the check. It was built with Vite in a scratch folder outside the repository.
- **Packages:** `flint-chart` 1.2.2, its `vega` 6.4.3, and `vega-interpreter` 2.3.3.
- **Mount:** `mountChart` from `flint-chart/interactive/vegalite`, with
  `{renderer: "svg", expressionInterpreter}`. Flint already parses Vega with `ast: true` and
  passes the interpreter to `new View`, so no `eval` runs.
- **Headers:** the policy and headers that `scripts/web_headers.py --development` prints:
  `script-src 'self'; style-src 'self'; img-src 'self'; default-src 'none'`, and the rest.
- **Charts:**
  - A bar chart with `click-highlight`. Its categories were:
    - `<img src=x onerror="document.title='ran'">`;
    - `javascript:alert(1)`;
    - `\u202Etxt.exe`;
    - `"])+alert(1)+(["\`;
    - 256 × `x`.

    Its display names held markup.
  - A line chart with `legend-toggle` and `inspect-index`, where one series is named with
    markup.
- **Browser:** Chromium driven by Playwright. The check hovered and clicked a real bar.

## Results

| Check | First run | With the stylesheet |
| --- | --- | --- |
| Charts drawn, interactions mounted, no Flint warnings | yes | yes |
| Click-highlight (opacity of clicked bar / the others) | 0.9 / 0.25 | 0.9 / 0.25 |
| CSP reports or page errors | 1: inline `<style id="vega-tooltip-style">` blocked | **none** |
| `<style>` elements in the page | 1 (blocked, so the tooltip was unstyled) | **0** |
| Tooltip HTML escaped (`&lt;img …&gt;`) | yes | yes |
| `img[src=x]` created, `javascript:` links, page title changed | none | none |

**The stylesheet fix.**
- Flint's Vega-Lite tooltip uses `vega-tooltip`. It injects its CSS only when no element has
  the id `vega-tooltip-style`.
- Flint's range-filter preset does the same with `flint-filter-styles`.
- Two `<link rel="stylesheet">` elements with those ids, pointing at a same-origin file
  ([`flint-chart.css`](flint-gate/flint-chart.css), 1.2 KB, copied from what `vega-tooltip`
  writes), stop both injections.
- The policy stays as it is.

## Findings for the build

1. **Bidirectional text.** `\u202Etxt.exe` draws as "exe.txt" in the axis label. Text cells must
   go through `displaySafe` in the browser before Flint mounts them, as ADR 0018's chart does.
2. **Size.**
   - The bundled runtime is about **750 KB gzipped**: a 67 KB entry and a 682 KB `interactive`
     chunk. That was over ADR 0019's 700 KB budget; the owner raised it to 800 KB on 2026-12-21.
   - Map topologies (US counties, states, world) are split into their own chunks and load
     only for map charts, which ADR 0019 excludes.
   - The chunk loads lazily, only when a chart is shown.
3. **Not exercised:**
   - the range-filter preset, whose style id is covered by the same stylesheet;
   - the per-chart tooltip path (`flint-vega-tooltip-N`), which injects a `<style>` with no id
     check. The shared path was the one taken here. The build's Playwright test must keep
     failing on any CSP report, so a chart type that takes the other path is caught;
   - axe on Flint's SVG;
   - keyboard use.
4. **Flint issue #129** (unescaped SVG values) was not rechecked against the repository. The
   values here were escaped in attributes and tooltips.
