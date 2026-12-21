import * as vega from 'vega'; import { compile } from 'vega-lite';
import { vlSpec, done } from './data.js';
try {
  const view = new vega.View(vega.parse(compile(vlSpec).spec), { renderer: 'svg', container: '#chart', hover: true });
  view.runAsync().then(() => done(true), (e) => done(false, { e: String(e) }));
} catch (e) { done(false, { e: String(e) }); }
