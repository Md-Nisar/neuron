import { mountChart } from 'flint-chart/interactive/vegalite'; import { expressionInterpreter } from 'vega-interpreter';
import { flintInput, done } from './data.js';
Promise.resolve(mountChart(document.getElementById('chart'), { ...flintInput, interaction_spec: { interactions: [{ type: 'click-highlight' }] } }, { backend: 'vegalite', renderer: 'svg', expressionInterpreter, availableSize: { width: 520, height: 300 } }))
  .then(() => done(true), (e) => done(false, { e: String(e) }));
