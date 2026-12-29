// Draw the dashboard's "Model Error vs. Incident Momentum" card (calosrv panels/perf_bins.js) as a print-theme SVG,
// with the dashboard's own modules. Only the x axis interval and name differ from the card (and --recolour rewrites
// colours in the finished SVG).
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { readFileSync, writeFileSync } from 'node:fs';

const args = process.argv.slice(2);
const opt = { recolour: [] };
for (let i = 0; i < args.length; i += 1) {
  const a = args[i];
  if (!a.startsWith('--')) throw new Error(`unexpected argument ${a}`);
  const k = a.slice(2);
  const v = args[++i];
  if (v === undefined) throw new Error(`--${k} needs a value`);
  if (k === 'recolour') opt.recolour.push(v); else opt[k] = v;
}
if (!opt.payload || !opt.out) throw new Error('usage: --payload in.json --out out.svg [--quantity q] [--shower s] [--width-mm n] [--x-interval n] [--x-name s] [--recolour old=new]...');

const js = (p) => new URL(`../../../calosrv/static/js/${p}`, import.meta.url).href;
const vendor = fileURLToPath(new URL('../../../calosrv/static/js/vendor/echarts.min.js', import.meta.url));
const echarts = createRequire(vendor)(vendor);
echarts.setPlatformAPI({ measureText: (text, font) => ({ width: String(text).length * Number(String(font).match(/([\d.]+)px/)?.[1] ?? 12) * 0.55 }) });

// The panel's constructor path wants a global `echarts` and a DOM element; a zero-size fake keeps paint() idle.
const noop = new Proxy(function () {}, { get: () => noop, apply: () => noop });
globalThis.echarts = { init: () => noop };
const element = { clientWidth: 0, clientHeight: 0, style: {}, classList: { toggle() {} }, closest: () => null };

const scale = await import(js('scale.js'));
const { THEME } = scale;
const { PRINT_TOKENS, widthToPx } = await import(js('export/tokens.js'));
const { PerfBinsPanel } = await import(js('panels/perf_bins.js'));
const { legendOffNames, setExportHidden } = await import(js('panels/chart_panel.js'));

const xInterval = opt['x-interval'] !== undefined ? Number(opt['x-interval']) : null;
const xName = opt['x-name'] ?? null;
class Panel extends PerfBinsPanel {
  buildOption(a) {
    const { option } = super.buildOption(a);
    if (xInterval !== null) option.xAxis.interval = xInterval;
    if (xName !== null) option.xAxis.name = xName;
    return { option };
  }
}

const payload = JSON.parse(readFileSync(opt.payload, 'utf8'));
const opts = { quantity: opt.quantity ?? 'median_rel', shower: opt.shower ?? 'both' };
const width = widthToPx(Number(opt['width-mm'] ?? 175));

let svg;
let height;
let gridTop = null;
const saved = { ...THEME };
try {
  scale.setScreenTheme('dark');
  Object.assign(THEME, PRINT_TOKENS);
  const panel = new Panel(element, {});
  panel.render(payload, opts);
  setExportHidden(legendOffNames(panel));
  ({ height } = panel.exportMetrics(width));
  const { option } = panel.buildOption({ payload, opts, metrics: { width, height } });
  const grid = Array.isArray(option.grid) ? option.grid[0] : option.grid;
  if (Number.isFinite(grid?.top)) gridTop = grid.top;
  const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width, height });
  chart.setOption(option, { notMerge: true });
  svg = chart.renderToSVGString();
  chart.dispose();
} finally {
  setExportHidden(null);
  if (typeof scale.restoreScreenTheme === 'function') scale.restoreScreenTheme();
  Object.assign(THEME, saved);
}

// Recolour: every form ECharts emits.
const recoloured = {};
for (const pair of opt.recolour) {
  const [oldC, newC] = pair.split('=');
  const hex = (c) => c.replace('#', '').toLowerCase();
  const rgb = (c) => [0, 2, 4].map((i) => parseInt(hex(c).slice(i, i + 2), 16));
  const [r, g, b] = rgb(oldC);
  const [nr, ng, nb] = rgb(newC);
  const patterns = [
    [new RegExp(`#${hex(oldC)}`, 'gi'), `#${hex(newC)}`],
    [new RegExp(`rgb\\(\\s*${r}\\s*,\\s*${g}\\s*,\\s*${b}\\s*\\)`, 'gi'), `rgb(${nr},${ng},${nb})`],
    [new RegExp(`rgba\\(\\s*${r}\\s*,\\s*${g}\\s*,\\s*${b}\\s*,`, 'gi'), `rgba(${nr},${ng},${nb},`],
  ];
  let count = 0;
  for (const [re, to] of patterns) svg = svg.replace(re, () => { count += 1; return to; });
  recoloured[oldC] = count;
  for (const [re] of patterns) {
    if (re.test(svg)) { console.error(`recolour failed: a form of ${oldC} remains in the SVG`); process.exit(2); }
  }
}
writeFileSync(opt.out, svg);
console.log(JSON.stringify({ width, height, grid_top: gridTop, recoloured }));
