(() => {
  'use strict';

  const types = {
    high: {label: '压力线', point: '最高价', color: '#bf4f44'},
    low: {label: '支撑线', point: '最低价', color: '#227f85'},
  };

  function candleDate(time) {
    if (typeof time === 'string') return time;
    if (!time || !Number.isInteger(time.year)) return '';
    return `${time.year}-${String(time.month).padStart(2, '0')}-${String(time.day).padStart(2, '0')}`;
  }

  function validAnchor(anchor) {
    return anchor && /^\d{4}-\d{2}-\d{2}$/.test(anchor.date) && Number.isFinite(anchor.price);
  }

  class DailyTrendLines {
    constructor(controls = null) {
      this.controls = controls;
      this.book = new Map();
      this.lines = [];
      this.mode = null;
      this.first = null;
      this.open = false;
      this.message = '';
      this.onPress = event => {
        this.press = this.mode && event.button === 0
          ? {id: event.pointerId, x: event.clientX, y: event.clientY} : null;
      };
      this.onRelease = event => {
        const press = this.press;
        this.press = null;
        if (!press || press.id !== event.pointerId ||
            Math.hypot(event.clientX - press.x, event.clientY - press.y) > 5) return;
        const scale = this.chart.timeScale();
        const x = event.clientX - this.pane.getBoundingClientRect().left - this.chart.priceScale('left', 0).width();
        if (x >= 0 && x < scale.width()) this.pick(scale.coordinateToTime(x));
      };
      this.onCancel = () => { this.press = null; };
      this.view = {zOrder: () => 'top', renderer: () => ({draw: target => this.draw(target)})};
      if (controls) {
        controls.toggle.addEventListener('click', () => {
          if (this.open) this.cancel();
          else this.showTools();
        });
        controls.high.addEventListener('click', () => this.start('high'));
        controls.low.addEventListener('click', () => this.start('low'));
        controls.undo.addEventListener('click', () => this.undo());
      }
      this.render();
    }

    bind(chart, series, symbol, rows, visibleFrom) {
      this.unbind();
      this.chart = chart;
      this.series = series;
      this.symbol = symbol;
      this.bars = new Map(rows.map((bar, index) => [bar.date, {bar, index}]));
      this.firstVisible = this.bars.get(visibleFrom)?.index ?? 0;
      this.lines = this.load(symbol);
      series.attachPrimitive(this);
      // Native pointer events also capture two quick picks, which the chart treats as a double click.
      this.pane = chart.panes()[0].getHTMLElement();
      this.pane?.addEventListener('pointerdown', this.onPress, true);
      this.pane?.addEventListener('pointerup', this.onRelease, true);
      this.pane?.addEventListener('pointercancel', this.onCancel, true);
      this.render();
    }

    unbind() {
      this.pane?.removeEventListener('pointerdown', this.onPress, true);
      this.pane?.removeEventListener('pointerup', this.onRelease, true);
      this.pane?.removeEventListener('pointercancel', this.onCancel, true);
      this.series?.detachPrimitive(this);
      this.pane = null;
      this.chart = null;
      this.series = null;
      this.cancel();
    }

    load(symbol) {
      if (this.book.has(symbol)) return this.book.get(symbol);
      let lines = [];
      try {
        const saved = JSON.parse(localStorage.getItem('market_studio_trend_lines:' + symbol));
        if (Array.isArray(saved)) {
          lines = saved.filter(line => line && (line.kind === 'high' || line.kind === 'low') &&
            validAnchor(line.from) && validAnchor(line.to) && line.from.date < line.to.date);
        }
      } catch (_) { /* Chart remains usable without local storage. */ }
      this.book.set(symbol, lines);
      return lines;
    }

    save() {
      try { localStorage.setItem('market_studio_trend_lines:' + this.symbol, JSON.stringify(this.lines)); }
      catch (_) { /* The in-memory drawing is still available in this tab. */ }
    }

    showTools() {
      if (!this.chart) return;
      this.open = true;
      this.message = '选择连高点或连低点，再点击两根日 K';
      this.render();
    }

    start(kind) {
      if (!this.chart || !(kind === 'high' || kind === 'low')) return;
      this.open = true;
      this.mode = kind;
      this.first = null;
      this.press = null;
      this.message = `点击第一根日 K，吸附${types[kind].point}`;
      this.render();
    }

    cancel() {
      this.open = false;
      this.mode = null;
      this.first = null;
      this.press = null;
      this.message = '';
      this.render();
    }

    pick(time) {
      if (!this.mode) return;
      const date = candleDate(time);
      const price = this.bars.get(date)?.bar[this.mode];
      if (!Number.isFinite(price)) return;
      const anchor = {date, price};
      if (!this.first) {
        this.first = anchor;
        const label = price.toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 4});
        this.message = `${date} · ${label}。点击另一根日 K`;
      } else if (this.first.date !== date) {
        const [from, to] = this.first.date < date ? [this.first, anchor] : [anchor, this.first];
        this.lines.push({kind: this.mode, from, to});
        this.message = `已画${types[this.mode].label}。可继续点击两根日 K`;
        this.first = null;
        this.save();
      } else {
        this.message = '已选这根日 K，请点击另一根';
      }
      this.render();
    }

    undo() {
      if (!this.chart || !this.lines.length) return;
      this.lines.pop();
      this.save();
      this.message = this.first ? '已撤销上一条线。点击第二根日 K' : '已撤销上一条线';
      this.render();
    }

    render() {
      const c = this.controls;
      if (c) {
        c.toggle.disabled = !this.chart;
        c.toggle.setAttribute('aria-expanded', String(this.open));
        c.panel.hidden = !this.open;
        c.high.setAttribute('aria-pressed', String(this.mode === 'high'));
        c.low.setAttribute('aria-pressed', String(this.mode === 'low'));
        c.undo.disabled = !this.lines.length;
        c.status.textContent = this.message;
        c.container.classList.toggle('drawing-trend-line', Boolean(this.mode));
      }
      this.requestUpdate?.();
    }

    attached({requestUpdate}) { this.requestUpdate = requestUpdate; }
    detached() { this.requestUpdate = null; }
    paneViews() { return [this.view]; }
    updateAllViews() {}

    coordinates(anchor) {
      const index = this.bars.get(anchor.date)?.index;
      if (index == null) return null;
      const x = this.chart.timeScale().logicalToCoordinate(index - this.firstVisible);
      const y = this.series.priceToCoordinate(anchor.price);
      return Number.isFinite(x) && Number.isFinite(y) ? {x, y} : null;
    }

    draw(target) {
      if (!this.chart || (!this.lines.length && !this.first)) return;
      target.useMediaCoordinateSpace(({context: ctx, mediaSize}) => {
        const dot = point => {
          ctx.beginPath();
          ctx.arc(point.x, point.y, 3, 0, 2 * Math.PI);
          ctx.fill();
        };
        const segment = (a, b) => {
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        };
        ctx.save();
        ctx.lineWidth = 2;
        for (const line of this.lines) {
          const a = this.coordinates(line.from), b = this.coordinates(line.to);
          if (!a || !b || b.x <= a.x || a.x >= mediaSize.width) continue;
          ctx.strokeStyle = ctx.fillStyle = types[line.kind].color;
          ctx.setLineDash([]);
          segment(a, b);
          dot(a);
          dot(b);
          if (b.x < mediaSize.width) {
            const y = b.y + (b.y - a.y) * (mediaSize.width - b.x) / (b.x - a.x);
            ctx.setLineDash([5, 4]);
            segment(b, {x: mediaSize.width, y});
          }
        }
        if (this.first) {
          const p = this.coordinates(this.first);
          ctx.fillStyle = types[this.mode].color;
          if (p) dot(p);
        }
        ctx.restore();
      });
    }
  }

  globalThis.DailyTrendLines = DailyTrendLines;
})();
