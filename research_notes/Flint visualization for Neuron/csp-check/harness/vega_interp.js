import * as vega from 'vega'; import { compile } from 'vega-lite'; import { expressionInterpreter } from 'vega-interpreter';
import { vlSpec, done } from './data.js';
const vg = compile(vlSpec).spec;
const view = new vega.View(vega.parse(vg, null, { ast: true }), { expr: expressionInterpreter, renderer: 'svg', container: '#chart', hover: true });
view.runAsync().then(() => done(true), (e) => done(false, { e: String(e) }));
