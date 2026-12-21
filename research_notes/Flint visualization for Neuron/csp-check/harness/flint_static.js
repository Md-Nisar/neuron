import { assembleVegaLite } from 'flint-chart/vegalite'; import * as vega from 'vega'; import { compile } from 'vega-lite'; import { expressionInterpreter } from 'vega-interpreter';
import { flintInput, done } from './data.js';
try {
  const vl = assembleVegaLite(flintInput);
  const view = new vega.View(vega.parse(compile(vl).spec, null, { ast: true }), { expr: expressionInterpreter, renderer: 'svg', container: '#chart', hover: true });
  view.runAsync().then(() => done(true), (e) => done(false, { e: String(e) }));
} catch (e) { done(false, { e: String(e) }); }
