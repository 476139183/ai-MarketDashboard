const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const rows = [
  {date: '2026-11-23', high: 120, low: 105},
  {date: '2026-11-24', high: 112, low: 101},
  {date: '2026-11-25', high: 110, low: 98},
  {date: '2026-11-26', high: 109, low: 100},
];

function setup(storage = new Map()) {
  const context = vm.createContext({localStorage: {
    getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
  }});
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'static/daily-trend-lines.js'), 'utf8'), context);
  const view = new context.DailyTrendLines();
  const listeners = {};
  const pane = {
    addEventListener(name, fn) { listeners[name] = fn; },
    removeEventListener(name, fn) { assert.equal(listeners[name], fn); delete listeners[name]; },
    getBoundingClientRect() { return {left: 0}; },
  };
  const chart = {
    panes() { return [{getHTMLElement: () => pane}]; },
    priceScale() { return {width: () => 0}; },
    timeScale() {
      return {logicalToCoordinate: index => 40 + index * 30,
        coordinateToTime: x => x === 100 ? {year: 2026, month: 11, day: 25} : rows[Math.round((x - 40) / 30)]?.date,
        width: () => 170};
    },
  };
  const series = {
    attachPrimitive(primitive) { this.primitive = primitive; primitive.attached({requestUpdate() {}}); },
    detachPrimitive(primitive) { assert.equal(this.primitive, primitive); primitive.detached(); this.primitive = null; },
    priceToCoordinate(price) { return 150 - price; },
  };
  view.bind(chart, series, 'NVDA', rows, rows[0].date);
  const gesture = (from, to = from) => {
    listeners.pointerdown({button: 0, pointerId: 1, clientX: from, clientY: 20});
    listeners.pointerup({pointerId: 1, clientX: to, clientY: 20});
  };
  return {view, chart, series, storage, gesture};
}

test('主图拖动和价格轴不会落点，连续点击吸附最高价并按日期排序', () => {
  const {view, gesture} = setup();
  view.start('high');
  gesture(40, 70);
  gesture(175);
  assert.equal(view.first, null);
  gesture(100);
  gesture(100);
  assert.equal(view.lines.length, 0);
  gesture(40);
  assert.equal(view.lines.length, 1);
  const line = view.lines[0];
  assert.equal(line.from.date, rows[0].date);
  assert.equal(line.from.price, 120);
  assert.equal(line.to.date, rows[2].date);
  assert.equal(line.to.price, 110);
  assert.equal(view.mode, 'high');
});

test('打开工具时等待明确选择，低点模式连续画线，关闭后重新选择', () => {
  const {view, gesture} = setup();
  view.showTools();
  gesture(40);
  assert.equal(view.first, null);
  assert.match(view.message, /选择连高点或连低点/);
  view.start('low');
  gesture(40);
  gesture(70);
  gesture(70);
  gesture(100);
  assert.deepEqual(Array.from(view.lines, line => line.kind), ['low', 'low']);
  view.cancel();
  view.showTools();
  gesture(100);
  assert.equal(view.first, null);
  assert.equal(view.mode, null);
});

test('低点线延伸向右，切换范围与刷新保留，切换股票隔离，撤销可记住', () => {
  const {view, chart, series, storage, gesture} = setup();
  view.start('low');
  gesture(40);
  gesture(100);
  assert.equal(view.lines[0].from.price, 105);
  assert.equal(view.lines[0].to.price, 98);
  view.bind(chart, series, 'NVDA', rows, rows[1].date);
  const paths = [];
  const ctx = {
    save() {}, restore() {}, setLineDash() {}, beginPath() {}, arc() {}, fill() {},
    moveTo(x, y) { paths.push([x, y]); },
    lineTo(x, y) { paths.push([x, y]); }, stroke() {},
  };
  series.primitive.paneViews()[0].renderer().draw({
    useMediaCoordinateSpace(fn) { fn({context: ctx, mediaSize: {width: 130, height: 100}}); },
  });
  assert.deepEqual(paths.slice(0, 4), [[10, 45], [70, 52], [70, 52], [130, 59]]);
  view.bind(chart, series, 'AAPL', rows, rows[0].date);
  assert.equal(view.lines.length, 0);
  const reloaded = setup(storage).view;
  assert.equal(reloaded.lines.length, 1);
  reloaded.undo();
  assert.equal(setup(storage).view.lines.length, 0);
});
