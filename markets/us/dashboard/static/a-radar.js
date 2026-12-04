(() => {
  const PIN_KEY = 'market_studio_tomorrow_obs';
  const WATCH_KEY = 'market_studio_watchlist';
  const el = (id) => document.getElementById(id);
  let radar = null;
  let filter = 'all';
  let pins = {signal_date: null, items: []};

  el('workspace-date').textContent = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: 'long', day: 'numeric', weekday: 'short',
  }).format(new Date());

  function loadPins() {
    try {
      const raw = JSON.parse(localStorage.getItem(PIN_KEY) || 'null');
      if (raw && Array.isArray(raw.items)) pins = raw;
    } catch (_) { pins = {signal_date: null, items: []}; }
  }

  function savePins() {
    try { localStorage.setItem(PIN_KEY, JSON.stringify(pins)); } catch (_) { /* 会话内仍可用 */ }
  }

  function pinCodes() {
    return new Set(visiblePins().map((x) => x.code));
  }

  function visiblePins() {
    if (!radar) return [];
    const excludedCodes = new Set(radar.excluded_industry_codes || []);
    return pins.items.filter(({code, name}) => !/^(688|689)/.test(code)
      && !excludedCodes.has(code) && !/银行|农商行|保险/.test(name || ''));
  }

  function syncResearchWatch(code) {
    try {
      const saved = JSON.parse(localStorage.getItem(WATCH_KEY) || 'null');
      let list = Array.isArray(saved) ? saved.slice() : [];
      if (!list.includes(code)) list = [...list.filter(Boolean).slice(-49), code];
      localStorage.setItem(WATCH_KEY, JSON.stringify(list));
    } catch (_) { /* 研究页自选同步失败不影响盯盘 */ }
  }

  function allRows() {
    if (!radar) return [];
    return [...(radar.strategy_candidates || []), ...(radar.watch_pool || [])];
  }

  function isPinned(code) {
    return pinCodes().has(code);
  }

  function togglePin(row, force) {
    const exists = isPinned(row.code);
    const shouldPin = force == null ? !exists : !!force;
    if (shouldPin && !exists) {
      pins.items = [{
        code: row.code, name: row.name, category: row.category,
        rule_labels: row.rule_labels || [], close: row.close,
      }, ...pins.items.filter((x) => x.code !== row.code)].slice(0, 40);
      pins.signal_date = radar?.signal_date || pins.signal_date;
      syncResearchWatch(row.code);
    } else if (!shouldPin && exists) {
      pins.items = pins.items.filter((x) => x.code !== row.code);
    }
    savePins();
    renderPins();
    renderBoard();
  }

  function openResearch(code) {
    location.href = '/research?symbol=' + encodeURIComponent(code);
  }

  function renderPins() {
    const box = el('pin-list');
    const items = visiblePins();
    el('pin-count').textContent = String(items.length);
    if (!items.length) {
      box.innerHTML = '<p class="sidebar-hint" style="padding:8px 12px">还没有盯住的票。<br>在右侧点「盯住」。</p>';
      return;
    }
    box.replaceChildren(...items.map((row) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pin-item';
      btn.innerHTML = `<span class="pin-code">${row.code}</span><span><strong>${row.name || row.code}</strong><small>${(row.rule_labels || []).join(' · ') || '明日观察'}</small></span>`;
      btn.addEventListener('click', () => openResearch(row.code));
      return btn;
    }));
  }

  function filteredRows() {
    const rows = allRows();
    if (filter === 'strategy') return rows.filter((x) => x.category === '策略候选');
    if (filter === 'watch') return rows.filter((x) => x.category !== '策略候选');
    if (filter === 'pinned') return rows.filter((x) => isPinned(x.code));
    return rows;
  }

  function changeHtml(pct) {
    if (pct == null || Number.isNaN(Number(pct))) return '<span class="flat">—</span>';
    const n = Number(pct);
    const cls = n > 0 ? 'up' : n < 0 ? 'down' : 'flat';
    const text = `${n > 0 ? '+' : ''}${n.toFixed(2)}%`;
    return `<span class="${cls}">${text}</span>`;
  }

  function changeText(value) {
    return Number.isFinite(value) ? `${value > 0 ? '+' : ''}${value.toFixed(2)}%` : '—';
  }

  function planBlock(row) {
    const s = row.sniper || row.trade_plan?.sniper;
    if (!s) return '<p class="radar-plan-note">暂无次日点位（日线不足）</p>';
    const checks = (row.checklist || row.trade_plan?.checklist || []).map((c) => {
      const cls = c.status === '满足' ? '' : c.status === '注意' ? 'warn' : 'bad';
      return `<i class="${cls}">${c.status} ${c.item}</i>`;
    }).join('');
    return `
      <div class="radar-plan">
        <div><span>理想买≈MA5</span><strong>${s.ideal_buy}</strong></div>
        <div><span>次优买≈MA10</span><strong>${s.secondary_buy}</strong></div>
        <div><span>止损参考</span><strong>${s.stop_loss}</strong></div>
        <div><span>目标参考</span><strong>${s.take_profit}</strong></div>
      </div>
      <div class="radar-check">${checks}</div>
      <p class="radar-plan-note">${row.summary || row.trade_plan?.summary || ''}</p>`;
  }

  function renderBoard() {
    if (!el('setup-board').open) return;
    const list = el('board-list');
    const rows = filteredRows();
    if (!rows.length) {
      list.innerHTML = '<p class="radar-empty">这一栏暂时没有股票。可切换筛选，或点右上角刷新名单。</p>';
      return;
    }
    list.replaceChildren(...rows.map((row, idx) => {
      const pinned = isPinned(row.code);
      const item = document.createElement('article');
      item.className = 'radar-row radar-row-rich';
      const badge = row.category === '策略候选'
        ? '<span class="radar-badge priority">优先</span>'
        : '<span class="radar-badge watch">观察</span>';
      const ready = row.plan_ready ? '<span class="radar-badge priority">计划可观察</span>' : '';
      const tags = (row.rule_labels || []).map((x) => `<i>${x}</i>`).join('');
      item.innerHTML = `
        <div class="radar-row-top">
          <span class="rank">${idx + 1}</span>
          <button type="button" class="radar-stock" data-act="open">
            <strong>${badge}${ready}${row.name || row.code}</strong>
            <small>${row.code}${row.board ? ' · ' + row.board : ''}</small>
          </button>
          <div class="radar-signals">${tags || '<i>信号</i>'}</div>
          <div class="radar-px"><strong>${row.close ?? '—'}</strong>${changeHtml(row.change_pct)}</div>
          <div class="radar-ops">
            <button type="button" class="outline-button ${pinned ? 'pinned' : ''}" data-act="pin">${pinned ? '已盯' : '盯住'}</button>
            <button type="button" class="outline-button" data-act="open">看盘</button>
          </div>
        </div>
        ${planBlock(row)}`;
      item.querySelectorAll('[data-act="open"]').forEach((node) => node.addEventListener('click', () => openResearch(row.code)));
      item.querySelector('[data-act="pin"]').addEventListener('click', () => togglePin(row));
      return item;
    }));
  }

  function paint(data) {
    radar = data;
    el('market-label').textContent = data.market_label || '—';
    el('setup-summary-date').textContent = data.signal_date ? ` · ${data.signal_date}` : '';
    el('strategy-count').textContent = String(data.strategy_count ?? 0);
    el('watch-count').textContent = String(data.watch_count ?? 0);
    if (data.signal_date && pins.signal_date && pins.signal_date !== data.signal_date && (pins.items || []).length) {
      // 新信号日到来时保留手动盯住，但提示日期变化
      pins.signal_date = data.signal_date;
      savePins();
    }
    const stale = data.stale ? '（名单偏旧，建议刷新）' : '';
    const versionNote = data.configured_strategy_version === 'a-setups-v2' && data.strategy_version !== 'a-setups-v2'
      ? ' · 分型v2已就绪，下次盘后名单生效；当前显示旧名单' : '';
    const busy = data.status === 'running' ? '正在扫描沪深股票，请稍候…' : '';
    const scopeLabel = {sh_sz_main_chinext_no_banks_insurers: '沪深主板及创业板（剔除银行与保险）', sh_sz_main_chinext: '沪深主板及创业板（旧范围）', sh_sz_a: '沪深股票（旧范围）'}[data.universe_scope];
    const coverage = scopeLabel
      ? `${scopeLabel} ${data.universe_size} 只 · 日线就绪 ${data.scanned} / ${data.daily_requested_count} 只`
      : `热榜日线 ${data.scanned ?? '—'} / ${data.universe_size ?? '—'} 只`;
    el('radar-status').textContent = busy
      || `更新于 ${data.generated_at || '—'} · ${coverage}${data.strategy_version === 'a-setups-v2' ? ` · 分型确认 ${data.confirmed_count ?? 0} 只` : ''}${versionNote}${stale}`;
    el('radar-limits').textContent = (data.limitations || []).join(' · ') || el('radar-limits').textContent;
    el('service-dot').classList.toggle('connected', true);
    el('service-label').textContent = data.status === 'running' ? '扫描中' : '名单就绪';
    renderPins();
    renderBoard();
    renderManualTrend(data.manual_trend_watch, data.signal_date, data.status, data.error);
    renderResearchTrends(data.manual_trend_watch);
    renderSelection(data.selection_research);
  }

  function renderManualTrend(rows, date, scanStatus, error) {
    el('manual-trend-count').textContent = rows == null ? '—' : String(rows.length);
    el('btn-pin-all').disabled = !(rows || []).length;
    let status = rows == null ? '等待盘后名单' : `${date || '最近交易日'}收盘`;
    if (scanStatus === 'running') status += ' · 正在刷新';
    if (error) status += ' · 刷新失败';
    if (rows && rows.length === 0) status += ' · 本次暂无符合个股';
    el('manual-trend-status').textContent = status;
    el('manual-trend-list').replaceChildren(...(rows || []).map(row => {
      const item = document.createElement('article');
      item.className = 'radar-row radar-row-rich';
      const link = document.createElement('a');
      link.href = '/research?symbol=' + encodeURIComponent(row.code);
      link.textContent = `${row.name} ${row.code}`;
      const metrics = document.createElement('p');
      metrics.className = 'radar-plan-note';
      if (row.watch_kind === 'strong_trend') {
        metrics.textContent = `强趋势观察 · 收盘 ${row.close} · 近5日 ${changeText(row.return5)} · 近20日 ${changeText(row.return20)} · MA5 ${row.ma5} · ${row.extended ? '短线偏热，等回踩' : '关注回踩确认'}`;
      } else {
        const label = row.watch_kind === 'near_ma10' ? '接近 MA10 · ' : '';
        metrics.textContent = `${label}收盘 ${row.close} · MA10 ${row.ma10} · 量比 ${row.volume_ratio} 倍 · 振幅 ${Number(row.amplitude_pct).toFixed(2)}%`;
      }
      item.appendChild(link);
      item.appendChild(metrics);
      return item;
    }));
  }

  function renderResearchTrends(rows) {
    const strong = (rows || []).filter(row => row.watch_kind === 'strong_trend');
    el('research-trend').hidden = !strong.length;
    el('research-trend-list').replaceChildren(...strong.map(row => {
      const link = document.createElement('a');
      link.className = 'outline-button';
      link.href = '/research?symbol=' + encodeURIComponent(row.code);
      link.textContent = `${row.name} ${row.code} · 近20日 ${changeText(row.return20)}`;
      return link;
    }));
  }

  function renderSelection(screen) {
    el('selection-panel').hidden=!screen;
    if(!screen)return;
    el('selection-summary-date').textContent = ` · 历史研究 ${screen.signal_date}`;
    const stages={candidate:'盘后候选',security:'风险证券',suspended:'停牌',data:'数据未就绪',liquidity:'流动性不足',market:'指数急跌防守',range:'价格区间不足',oversold:'未达超跌条件',recovery:'收复不足',plan:'计划空间不足'};
    el('selection-status').textContent=`信号日 ${screen.signal_date} · 沪深名单 ${screen.total} 只 · 本页展示 ${screen.visible_candidate_count ?? screen.candidate_count} 只 · `+Object.entries(screen.stages||{}).map(([k,v])=>`${stages[k]||k} ${v}`).join('；');
    const rows=(screen.candidates||[]).map(row=>{
      const box=document.createElement('article');box.className='radar-row radar-row-rich';
      const link=document.createElement('a');link.href='/research?symbol='+encodeURIComponent(row.code);link.textContent=row.name+' '+row.code;box.appendChild(link);
      const text=document.createElement('p'),z=row.plan.sniper;
      text.className='radar-plan-note';text.textContent=`昨日收盘 ${row.plan.signal_close.toFixed(2)} · 计划区 ${z.secondary_buy}～${z.ideal_buy} · 止损 ${z.stop_loss} · 均值目标 ${z.take_profit} · 等待盘中确认`;
      box.appendChild(text);return box;
    });
    if(!rows.length){const note=document.createElement('p');note.textContent='当前采集范围内没有合格计划；请同时查看数据未就绪数量。';rows.push(note);}
    el('selection-list').replaceChildren(...rows);
  }

  async function load(refresh = false) {
    el('radar-status').textContent = refresh ? '正在重新扫描…大约 1–2 分钟' : '正在读取名单…';
    el('btn-refresh').disabled = true;
    try {
      const res = await fetch('/api/a-radar' + (refresh ? '?refresh=1' : ''), { cache: 'no-store' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || '读取失败');
      paint(data);
      if (data.status === 'running') setTimeout(() => load(false), 4000);
    } catch (err) {
      el('radar-status').textContent = err.message || String(err);
      el('manual-trend-status').textContent = radar?.signal_date
        ? `${radar.signal_date}收盘 · 读取失败，显示上次名单`
        : '名单读取失败，请刷新重试';
      el('service-dot').classList.remove('connected');
      el('service-label').textContent = '读取失败';
    } finally {
      el('btn-refresh').disabled = false;
    }
  }

  document.querySelectorAll('.radar-filter button').forEach((btn) => {
    btn.addEventListener('click', () => {
      filter = btn.dataset.filter || 'all';
      document.querySelectorAll('.radar-filter button').forEach((node) => {
        const on = node === btn;
        node.classList.toggle('selected', on);
        node.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      renderBoard();
    });
  });

  el('btn-refresh').addEventListener('click', () => load(true));
  function showResearch(show) {
    el('featured-view').hidden = show;
    el('research-view').hidden = !show;
    for (const [id, active] of [['radar-view-featured', !show], ['radar-view-research', show]]) {
      const button = el(id);
      button.classList.toggle('selected', active);
      button.setAttribute('aria-pressed', String(active));
    }
  }
  el('radar-view-featured').addEventListener('click', () => showResearch(false));
  el('radar-view-research').addEventListener('click', () => showResearch(true));
  el('setup-board').addEventListener('toggle', renderBoard);
  el('btn-pin-all').addEventListener('click', () => {
    (radar?.manual_trend_watch || []).forEach((row) => togglePin(row, true));
    el('saved-watch').open = true;
  });
  el('btn-clear-pins').addEventListener('click', () => {
    pins = {signal_date: radar?.signal_date || null, items: []};
    savePins();
    renderPins();
    renderBoard();
  });

  loadPins();
  renderPins();
  load(false);
})();
