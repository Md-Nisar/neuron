import { mountChart } from "flint-chart/interactive/vegalite";
import { expressionInterpreter } from "vega-interpreter";

const MARKUP = `<img src=x onerror="document.title='ran'">`;
const LABELS = [MARKUP, "javascript:alert(1)", "\u202Etxt.exe", `"])+alert(1)+(["\\`, "x".repeat(256)];
const opts = { backend: "vegalite", renderer: "svg", expressionInterpreter, availableSize: { width: 640, height: 320 } };

const bar = mountChart(document.getElementById("bar"), {
  data: { values: LABELS.map((dept, i) => ({ dept, headcount: 10 + i })) },
  chart_spec: { chartType: "Bar Chart", encodings: { x: { field: "dept" }, y: { field: "headcount" } } },
  field_display_names: { dept: MARKUP, headcount: `headcount ${MARKUP}` },
  interaction_spec: { interactions: [{ type: "click-highlight" }] },
}, opts);

const line = mountChart(document.getElementById("line"), {
  data: { values: ["2026-01-01", "2026-02-01", "2026-03-01"].flatMap((month, i) => [
    { month, series: MARKUP, value: 4 + i }, { month, series: "leavers", value: 1 + i }]) },
  chart_spec: { chartType: "Line Chart", encodings: { x: { field: "month" }, y: { field: "value" }, color: { field: "series" } } },
  interaction_spec: { interactions: [{ type: "legend-toggle" }, { type: "inspect-index" }] },
}, opts);

Promise.all([bar.ready, line.ready, bar.warnings, line.warnings]).then(([, , bw, lw]) => {
  document.getElementById("status").textContent = "ready";
  window.__warnings = [...bw, ...lw].map((w) => w.message ?? JSON.stringify(w));
}).catch((e) => { document.getElementById("status").textContent = "error: " + e.message; });
