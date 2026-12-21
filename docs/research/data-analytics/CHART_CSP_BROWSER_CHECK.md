# Chart CSP browser check

| | |
| --- | --- |
| Date | 2026-12-21 |
| Status | Research evidence for ADR 0018 (accepted 2026-12-21). No product code. |

A follow-up to the research report "Flint visualization for Neuron" (2026-12-20, `reports/` on branch `claude/new-session-wedz68`), which said this was its biggest open question. It is evidence for [ADR 0018](../../decisions/0018-charts-in-data-answers.md). That report inferred whether each library works under Neuron's deployed Content Security Policy; this check tests it in a real browser.

## Answer

| Approach | Works under the deployed policy? |
|---|---|
| **Vega-Lite with `vega-interpreter`** (the report's recommended path) | **Yes.** No violations, tooltip works. |
| **ECharts** with a string-template tooltip | **Yes.** No violations, styled tooltip. |
| ECharts with its default tooltip | Partly. The chart draws, but 7 inline-style violations strip the tooltip's formatting. |
| **Flint**, static (compile to Vega-Lite, render with our own Vega view) | **Yes**, with no tooltip. The JavaScript is 1.2 MB gzipped. |
| **Flint**, interactive on Vega-Lite | Broken as shipped (details below). Works only with a CSS shim, and still logs a violation on every chart. 1.4 MB gzipped. |
| Flint, interactive on ECharts | Yes, with no violations. 560 KB gzipped. |
| Vega-Lite without the interpreter (control) | **No.** The chart is blank: the policy blocks `eval`. |

So the report's recommendation holds: a Neuron-owned chart format, rendered by Vega-Lite with the interpreter, with ECharts as the fallback. The new finding is Flint's size: even the smallest import is about 6 times Neuron's whole current web bundle. Together with the broken interactive tooltip, that adds two more reasons not to adopt Flint now.

## Setup

- **Policy:** a local server sent the exact headers from `scripts/web_headers.py` (`security_headers(...)`):
  ```
  default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self';
  connect-src …; frame-src …; frame-ancestors 'self'; base-uri 'none'; form-action 'none';
  object-src 'none'; worker-src 'none'
  ```
  It ran in development mode, which only drops `upgrade-insecure-requests` and HSTS; neither affects rendering.
- **Libraries:**

  | Library | Version |
  |---|---|
  | vega | 6.4.3 |
  | vega-lite | 6.5.0 |
  | vega-interpreter | 2.3.3 |
  | echarts | 6.1.0 |
  | flint-chart | 1.2.2 |

  Each variant was bundled with esbuild into a single same-origin ES module, so `script-src 'self'` allows it.
- **Data:** one bar chart, 10 rows (region and revenue), the same data for every variant.
- **Browser:** headless Chromium (Playwright). For each page I recorded:
  - whether the chart finished rendering and how many SVG shapes it drew;
  - `securitypolicyviolation` events and CSP console errors;
  - what appears when the pointer hovers a bar;
  - a screenshot.

## Results

| Variant | Draws | CSP violations | Hover tooltip | JS, min+gzip |
|---|---|---|---|---|
| Vega-Lite + `vega-interpreter` (`ast: true`) | Yes | 0 | Browser's native tooltip ("region: Lakes / revenue: 130") | 278 KB |
| Vega-Lite, default (control) | **No, blank** | 1: `script-src` `eval` ("EvalError … 'unsafe-eval' is not an allowed source") | — | 276 KB |
| ECharts, default HTML tooltip | Yes | 7 inline-style errors in the console | Shows, but its inner markup loses its styles: "North120" run together, no colour marker | 372 KB\* |
| ECharts, string-template tooltip (`formatter: '{b}: {c}'`) | Yes | 0 | Styled box, "North: 120" | 372 KB\* |
| ECharts, `renderMode: 'richText'` (SVG and canvas) | Yes | 0 | None seen by the test (not investigated) | 372 KB\* |
| Flint static: `assembleVegaLite` → our own Vega view + interpreter | Yes | 0 | None: Flint's spec adds no tooltip | **1,202 KB** |
| Flint `mountChart`, Vega-Lite backend + interpreter | Yes | 1: `style-src-elem` (injected `<style>`) | **Broken:** tooltip text drops below the chart unstyled | **1,385 KB** |
| Same, plus Flint's tooltip CSS in our own stylesheet | Yes | 1 (still logged) | Works, styled box | 1,385 KB |
| Flint `mountChart`, ECharts backend | Yes | 0 | Styled box, but labelled "series0: 120" | 560 KB |

\* The full ECharts build. A modular build with only the bar chart, the grid and the tooltip is much smaller; the alternatives research measured 164 KB for the "simple" build. For scale, Neuron's whole web bundle today is about 190 KB gzipped.

Screenshots, in table order (top row: Vega-Lite + interpreter, Vega-Lite default, ECharts default, ECharts template; bottom row: Flint static, Flint interactive, Flint interactive + CSS shim, Flint on ECharts):

![Screenshots of the eight variants](assets/chart-csp-check.png)

## What the browser blocked, and why

- **Vega without the interpreter** compiles chart expressions with `new Function`. The policy treats that as `eval` and blocks it, so the chart never renders. With `vega-interpreter` and `parse(spec, null, { ast: true })`, Vega evaluates expressions itself, and nothing is blocked. Vega's default tooltip handler only sets a `title` attribute, which the policy allows.
- **ECharts' default tooltip** builds its HTML with `innerHTML`, including `style="…"` attributes on the colour marker. The policy drops those inline styles; ECharts' own positioning still works because it sets styles through the DOM style API, which the policy allows. A plain string template avoids the inline styles entirely and needs no JavaScript function in the option, so the option stays pure JSON.
- **Flint's interactive Vega-Lite renderer** builds its tooltip with vega-tooltip and appends `<style>` to `<head>` (`dist/vegalite/interactive.js`, around line 53959). It has no nonce option and no way to skip the injection. Under `style-src 'self'` the tag is blocked, so the tooltip has no positioning and renders as plain text under the chart. Putting vega-tooltip's default CSS (class-scoped) in our own stylesheet restores it. The blocked tag still raises a violation on every chart, which would flood any CSP violation reporting.
- **Flint's size:** most of it is Flint itself, not the renderer. In the static variant, `flint-chart` contributes 2,721 KB of minified code, while vega-lite contributes 251 KB. Importing only the `flint-chart/vegalite` entry does not avoid this.

## What this changes in the report

- **Confirmed:** Vega-Lite + `vega-interpreter` renders under the deployed policy with no changes to the policy. Phase 0's spike question is answered yes.
- **Confirmed:** ECharts is a working fallback, provided tooltips use string templates (no functions, no HTML) and the build is modular.
- **New:** Flint adds 1.2 to 1.4 MB gzipped. That is about 6 to 7 times the current web bundle and far over the roughly 400 KB chart budget suggested in the 2026-11-12 proposal. This is a hard blocker for shipping Flint in the browser, independent of issue #129. If Flint is ever used, it should run at build time or in a Node sidecar to produce Vega-Lite specs, not in the browser.
- **New:** Flint's interactive Vega-Lite mode needs a CSS shim under Neuron's policy, and the residual violation cannot be removed without patching Flint.

## Limits of this check

- One chart type (bar) and 10 rows. Line, scatter, layered and faceted charts weren't tried.
- Only a light hover check of interactions. No keyboard, screen reader or axe run; accessibility is still untested.
- The `richText` tooltip result is unexplained: either the hover missed or the mode needs more setup.
- Bundle sizes are for single-variant esbuild bundles, not Vite chunks inside `web/`; the real numbers would differ somewhat.
- The test ran outside `web/`, so Neuron's own source scan in `tests/unit/test_web_headers.py`, which bans `<style>` creation and `innerHTML` in `web/src`, was not exercised. Library code isn't covered by that scan, so the browser policy is the real control.

## Reproduce

The harness is on branch `claude/new-session-wedz68`, in `research_notes/Flint visualization for Neuron/csp-check/harness/`:
- `serve.py` serves a folder with Neuron's real headers on 127.0.0.1:8971.
- `drive.js` runs each page in Playwright.
- The other `.js` files are the variants; bundle each with `esbuild <file> --bundle --minify --format=esm`, after `npm install vega vega-lite vega-interpreter echarts flint-chart esbuild` in a separate folder.
- Each page is a one-line HTML file that loads `/watch.js`, then `/<variant>.js` as a module.
