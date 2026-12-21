import * as echarts from 'echarts'; import { rows, done } from './data.js';
const c = echarts.init(document.getElementById('chart'), null, { renderer: 'canvas', width: 520, height: 300 });
c.setOption({ animation: false, tooltip: { trigger: 'item', renderMode: 'richText' }, xAxis: { type: 'category', data: rows.map(r => r.region) }, yAxis: { type: 'value' }, series: [{ type: 'bar', data: rows.map(r => r.revenue) }] });
done(true);
