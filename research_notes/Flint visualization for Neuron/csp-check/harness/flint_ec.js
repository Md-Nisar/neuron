import { mountChart } from 'flint-chart/interactive/echarts';
import { flintInput, done } from './data.js';
Promise.resolve(mountChart(document.getElementById('chart'), flintInput, { backend: 'echarts', renderer: 'svg', availableSize: { width: 520, height: 300 } }))
  .then(() => done(true), (e) => done(false, { e: String(e) }));
