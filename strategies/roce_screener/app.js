/* ROCE筛选器 - 前端逻辑 */
(function () {
  const BASE = '/api/strategy/roce_screener';
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c =>
    ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const num = (v, d) => v == null ? '—' : Number(v).toFixed(d == null ? 2 : d);
  const pct = (v, d) => v == null ? '—' : num(v, d == null ? 2 : d) + '%';
  const rate = v => v == null ? '<span class="mut">—</span>' : `<span class="${v < 0 ? 'grn' : 'blue'}">${pct(v)}</span>`;
  const peHtml = v => v == null ? '—' : (v <= 0
    ? `<span class="grn" title="亏损或负PE">${num(v, 2)}</span>` : `<span class="blue">${num(v, 2)}</span>`);
  const yi = v => v == null ? '—' : (v / 1e8).toFixed(2) + ' 亿';
  const state = { items: [], status: {}, params: {}, detail: null,
                  detailCode: null, sort: {key: 'ttm_roce', dir: -1} };
  let lastSig = '', lastFailed = -1;

  async function api(action, body) {
    const r = await fetch(BASE + '/' + action, {
      method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-cache'},
      body: JSON.stringify(body || {})
    });
    return r.json();
  }

  function switchTab(name) {
    document.querySelectorAll('nav .tab').forEach(x => x.classList.toggle('active', x.dataset.view === name));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
    if (name === 'params') { loadParams(); loadFailed(); }
    if (name === 'detail' && state.detailCode) loadDetail(state.detailCode);
  }

  // ---------- 任务状态与进度 ----------
  const LABEL = {idle: '未启动', running: '后台运行中', paused: '已暂停',
                 stopped: '已停止', finished: '抓取完成'};
  function fmtSec(s) {
    if (s == null) return '—';
    const v = Math.round(s);
    return v >= 3600 ? (v / 3600).toFixed(1) + ' 小时' : v >= 60 ? (v / 60).toFixed(1) + ' 分' : v + ' 秒';
  }

  function renderStatus() {
    const j = state.status || {};
    const t = j.task || {};
    const st = t.status || 'idle';
    const badge = $('#taskBadge');
    badge.textContent = LABEL[st] || st;
    badge.className = 'badge ' + (st === 'running' ? 'run' : st === 'finished' ? 'ok'
      : st === 'paused' || st === 'stopped' ? 'warn' : '');
    $('#taskMsg').textContent = [t.message, t.current_code ? `当前：${t.current_code} ${t.current_name || ''}` : '']
      .filter(Boolean).join(' · ');
    const p = j.total ? Math.round((j.done || 0) / j.total * 1000) / 10 : 0;
    $('#progressBar').style.width = p + '%';
    $('#taskStats').innerHTML =
      `<span>全量 <b>${j.total || 0}</b></span><span>已处理 <b>${j.done || 0}</b>（${p}%）</span>`
      + `<span class="grn">成功 <b>${j.ok_count || 0}</b></span>`
      + `<span class="red" id="failedStatLink" style="cursor:pointer;text-decoration:underline" title="点击查看失败日志">失败 <b>${j.failed || 0}</b></span>`
      + `<span>无财务数据 <b>${j.na || 0}</b></span>`
      + `<span class="mut">已排除近2年无年报 <b>${j.delisted != null ? j.delisted : (state.excludedStale || 0)}</b></span>`
      + `<span>待处理 <b>${j.pending || 0}</b></span>`
      + `<span>已耗时 <b>${fmtSec(j.elapsed_sec)}</b></span>`
      + `<span>预计剩余 <b>${fmtSec(j.eta_sec)}</b></span>`;
    const alive = !!j.worker_alive;
    $('#startBtn').disabled = alive;
    $('#pauseBtn').disabled = !alive;
    $('#resumeBtn').disabled = alive || !['paused', 'stopped', 'running', 'idle'].includes(st);
    $('#stopBtn').disabled = !alive;
  }

  async function refreshStatus(forceOverview) {
    const j = await api('status', {});
    if (!j.ok) return;
    state.status = j;
    state.params = j.params || state.params;
    renderStatus();
    if (j.failed !== lastFailed) { lastFailed = j.failed; loadFailed(); }
    const sig = `${j.task.status}|${j.done}|${j.failed}|${j.total}`;
    if (forceOverview || (sig !== lastSig && (j.task.status === 'finished' || !state.items.length))) {
      lastSig = sig;
      await loadOverview(false);
    }
    lastSig = sig;
  }

  async function loadOverview(notify) {
    const j = await api('overview', {});
    if (!j.ok) return;
    state.items = j.items || [];
    state.params = j.params || state.params;
    state.excludedStale = j.excluded_stale || 0;
    $('#peDate').textContent = j.pe_date || '—';
    renderKpis(); renderOverview();
    if (notify) $('#taskOpMsg').textContent = '总览已加载：' + state.items.length + ' 只';
  }

  function renderKpis() {
    const list = state.items || [];
    const done = list.filter(x => x.status === 'done');
    const ttm = done.map(x => x.ttm_roce).filter(v => v != null);
    const latest = done.map(x => x.latest_roce).filter(v => v != null);
    const thr = Number(state.params.threshold || 20);
    const nTtm = ttm.filter(v => v >= thr).length;
    const nLatest = latest.filter(v => v >= thr).length;
    const avg = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null;
    $('#kpis').innerHTML = `
      <div class="kpi"><div class="lb">全量 A股</div><div class="v neutral">${list.length}</div><div class="s">沪深 + 北交所，已排除金融类与近2年无年报 ${(state.status.delisted != null ? state.status.delisted : (state.excludedStale || 0))} 只</div></div>
      <div class="kpi"><div class="lb">已算出 ROCE</div><div class="v neutral">${done.length}</div><div class="s">失败 ${(state.status.failed || 0)} · 无数据 ${(state.status.na || 0)}</div></div>
      <div class="kpi main"><div class="lb">TTM ROCE ≥ ${thr}%</div><div class="v">${nTtm}</div><div class="s">基于最新报告期滚动 12 个月</div></div>
      <div class="kpi main"><div class="lb">最新年报 ROCE ≥ ${thr}%</div><div class="v">${nLatest}</div><div class="s">年报营业利润 ÷ 期末投入资本</div></div>
      <div class="kpi"><div class="lb">平均最新年报 ROCE</div><div class="v neutral">${pct(avg(latest))}</div><div class="s">已算出标的算术平均</div></div>`;
    if (state.autoFitTable) state.autoFitTable();
  }

  // ---------- 总览筛选与排序 ----------
  function filtered() {
    const kw = ($('#qKey').value || '').trim().toUpperCase();
    const onlyDone = $('#qDone').checked, onlyPass = $('#qPass').checked;
    const limits = [['#qTtm', 'ttm_roce'], ['#qLatest', 'latest_roce'],
                    ['#qAvg3', 'avg3'], ['#qAvg5', 'avg5']].map(([sel, k]) => {
      const v = $(sel).value;
      return [k, v === '' ? null : Number(v)];
    });
    const yOn = $('#qYearsOn').checked;
    const yN = Math.max(1, Math.min(20, Number($('#qYearsN').value) || 5));
    const yM = $('#qYearsM').value === '' ? null : Number($('#qYearsM').value);
    const yMode = $('#qYearsMode').value;
    const psOn = $('#qPeStaticOn').checked;
    const psX = $('#qPeStaticX').value === '' ? null : Number($('#qPeStaticX').value);
    const ptOn = $('#qPeTtmOn').checked;
    const ptX = $('#qPeTtmX').value === '' ? null : Number($('#qPeTtmX').value);
    return (state.items || []).filter(x => {
      if (onlyDone && x.status !== 'done') return false;
      if (kw && !(x.code.includes(kw) || (x.name || '').toUpperCase().includes(kw))) return false;
      for (const [k, lim] of limits) if (lim != null && (x[k] == null || x[k] < lim)) return false;
      if (onlyPass) {
        const thr = Number(state.params.threshold || 20);
        if (x.latest_roce == null || x.latest_roce < thr) return false;
      }
      if (yOn && yM != null) {
        const arr = (x.recent_roces || []).slice(0, yN);
        if (arr.length < yN) return false;
        if (yMode === 'avg') {
          if (arr.reduce((a, b) => a + b, 0) / arr.length < yM) return false;
        } else if (arr.some(v => v < yM)) return false;
      }
      if (psOn && psX != null) {
        const v = x.pe_static;
        if (v == null || v <= 0 || v > psX) return false;
      }
      if (ptOn && ptX != null) {
        const v = x.pe_ttm;
        if (v == null || v <= 0 || v > ptX) return false;
      }
      return true;
    });
  }

  function sortTargets(list) {
    const s = state.sort || {};
    if (!s.key) return list;
    return list.slice().sort((a, b) => {
      const va = a[s.key], vb = b[s.key];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * s.dir;
      return String(va).localeCompare(String(vb), 'zh-CN') * s.dir;
    });
  }
  function th(label, key, align) {
    const s = state.sort || {};
    const mark = s.key === key ? (s.dir === -1 ? ' ▼' : ' ▲') : '';
    const cls = align === 'num' ? 'num' : align === 'ctr' ? 'ctr' : '';
    return `<th class="sortable ${cls}" data-k="${key}" title="点击按此列排序">${label}${mark}</th>`;
  }

  function filterDesc() {
    const parts = [];
    if ($('#qTtm').value !== '') parts.push('TTM≥' + $('#qTtm').value);
    if ($('#qLatest').value !== '') parts.push('最新年报≥' + $('#qLatest').value);
    if ($('#qAvg3').value !== '') parts.push('近3年≥' + $('#qAvg3').value);
    if ($('#qAvg5').value !== '') parts.push('近5年≥' + $('#qAvg5').value);
    if ($('#qYearsOn').checked) {
      parts.push(`近${$('#qYearsN').value}年${$('#qYearsMode').value === 'avg' ? '平均' : '逐年均'}≥${$('#qYearsM').value}%`);
    }
    if ($('#qPeStaticOn').checked) parts.push('静态PE≤' + $('#qPeStaticX').value);
    if ($('#qPeTtmOn').checked) parts.push('TTM PE≤' + $('#qPeTtmX').value);
    return parts.length ? '（' + parts.join('，') + '）' : '';
  }

  function renderOverview() {
    const list = sortTargets(filtered());
    $('#rowCount').textContent = list.length;
    $('#filterCount').textContent = `显示 ${list.length} / ${(state.items || []).length} 只${filterDesc()}`;
    let html = `<thead><tr>${th('代码', 'code')}${th('名称', 'name')}${th('状态', 'status')}`
      + `${th('TTM ROCE', 'ttm_roce', 'num')}${th('TTM报告期', 'ttm_date', 'ctr')}`
      + `${th('最新年报ROCE', 'latest_roce', 'num')}${th('年报年度', 'latest_year', 'num')}`
      + `${th('近3年平均', 'avg3', 'num')}${th('近5年平均', 'avg5', 'num')}`
      + `${th('静态PE', 'pe_static', 'num')}${th('TTM PE', 'pe_ttm', 'num')}`
      + `${th('年报数', 'annual_count', 'num')}${th('最早年报', 'first_year', 'num')}<th>操作</th></tr></thead><tbody>`;
    if (!list.length) {
      $('#overviewTable').innerHTML = html
        + `<tr><td class="hint" colspan="14" style="padding:18px">暂无数据。点击上方「启动后台全量抓取」，后台运行完成后点「加载总览」。</td></tr></tbody>`;
      return;
    }
    list.forEach(x => {
      const stTag = x.status === 'done' ? '<span class="tag ok">完成</span>'
        : x.status === 'failed' ? '<span class="tag err" title="' + esc(x.error) + '">失败</span>'
        : x.status === 'na' ? '<span class="tag warn">无数据</span>' : '<span class="tag">待抓</span>';
      html += `<tr>
        <td><a class="idx-link" data-code="${esc(x.code)}" href="javascript:;">${esc(x.code)}</a></td>
        <td>${esc(x.name)}</td><td>${stTag}</td>
        <td class="num">${rate(x.ttm_roce)}</td><td class="hint ctr">${esc(x.ttm_date || '—')}</td>
        <td class="num">${rate(x.latest_roce)}</td><td class="num">${x.latest_year || '—'}</td>
        <td class="num">${rate(x.avg3)}</td><td class="num">${rate(x.avg5)}</td>
        <td class="num">${peHtml(x.pe_static)}</td><td class="num">${peHtml(x.pe_ttm)}</td>
        <td class="num">${x.annual_count || '—'}</td><td class="num">${x.first_year || '—'}</td>
        <td><button class="btn sm idx-link" data-code="${esc(x.code)}">明细</button></td></tr>`;
    });
    $('#overviewTable').innerHTML = html + '</tbody>';
  }

  ['#qKey', '#qTtm', '#qLatest', '#qAvg3', '#qAvg5', '#qDone', '#qPass',
   '#qYearsOn', '#qYearsN', '#qYearsM', '#qYearsMode',
   '#qPeStaticOn', '#qPeStaticX', '#qPeTtmOn', '#qPeTtmX'].forEach(s => {
    $(s).addEventListener('input', renderOverview);
    $(s).addEventListener('change', renderOverview);
  });
  $('#clearFilter').addEventListener('click', () => {
    ['#qKey', '#qTtm', '#qLatest', '#qAvg3', '#qAvg5'].forEach(s => $(s).value = '');
    $('#qDone').checked = true; $('#qPass').checked = false;
    $('#qYearsOn').checked = false; $('#qYearsN').value = 5;
    $('#qYearsM').value = 20; $('#qYearsMode').value = 'each';
    $('#qPeStaticOn').checked = false; $('#qPeStaticX').value = 20;
    $('#qPeTtmOn').checked = false; $('#qPeTtmX').value = 20;
    renderOverview();
  });
  $('#overviewTable').addEventListener('click', e => {
    const head = e.target.closest('th[data-k]');
    if (head) {
      const key = head.dataset.k;
      if (state.sort && state.sort.key === key) state.sort.dir *= -1;
      else state.sort = {key, dir: ['code', 'name', 'status'].includes(key) ? 1 : -1};
      renderOverview(); return;
    }
    const link = e.target.closest('.idx-link');
    if (link) { state.detailCode = link.dataset.code; switchTab('detail'); }
  });
  $('#applyFilter').addEventListener('click', () => {
    if ($('#qYearsOn').checked && ($('#qYearsN').value === '' || $('#qYearsM').value === '')) {
      $('#filterCount').textContent = '请填写近 N 年与 M% 阈值';
      return;
    }
    if (($('#qPeStaticOn').checked && $('#qPeStaticX').value === '')
        || ($('#qPeTtmOn').checked && $('#qPeTtmX').value === '')) {
      $('#filterCount').textContent = '请填写已启用的 PE 上限 X';
      return;
    }
    if (!(state.items || []).length) {
      $('#filterCount').textContent = '总览尚未加载，请先点「加载总览」或等待后台抓取';
      return;
    }
    if ($('#qYearsOn').checked && !state.items.some(x => x.recent_roces)) {
      $('#filterCount').textContent = '当前总览数据缺少近N年年报序列，请重启本地服务并重新加载总览';
      return;
    }
    renderOverview();
    $('#filterCount').textContent = `已应用筛选：显示 ${$('#rowCount').textContent} / ${state.items.length} 只${filterDesc()}`;
  });
  $('#exportCsv').addEventListener('click', () => {
    const list = sortTargets(filtered());
    const head = ['代码', '名称', '状态', 'TTM ROCE(%)', 'TTM报告期', '最新年报ROCE(%)',
                  '年报年度', '近3年平均(%)', '近5年平均(%)', '静态PE', 'TTM PE', '年报数', '最早年报'];
    const lines = [head.join(',')];
    list.forEach(x => lines.push([x.code, '"' + String(x.name || '').replace(/"/g, '""') + '"',
      x.status, x.ttm_roce == null ? '' : x.ttm_roce.toFixed(2), x.ttm_date || '',
      x.latest_roce == null ? '' : x.latest_roce.toFixed(2), x.latest_year || '',
      x.avg3 == null ? '' : x.avg3.toFixed(2), x.avg5 == null ? '' : x.avg5.toFixed(2),
      x.pe_static == null ? '' : x.pe_static.toFixed(2),
      x.pe_ttm == null ? '' : x.pe_ttm.toFixed(2),
      x.annual_count || '', x.first_year || ''].join(',')));
    const blob = new Blob(['﻿' + lines.join('\n')], {type: 'text/csv;charset=utf-8'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = 'roce_screener.csv'; a.click();
    URL.revokeObjectURL(a.href);
  });

  // ---------- 任务控制 ----------
  async function taskAction(action, body) {
    $('#taskOpMsg').textContent = '处理中…';
    const j = await api(action, body || {});
    if (!j.ok) { $('#taskOpMsg').textContent = j.error || '操作失败'; return; }
    state.status = j; renderStatus();
    $('#taskOpMsg').textContent = action === 'start' ? '后台任务已启动'
      : action === 'resume' ? '已继续断点续跑' : action === 'pause' ? '正在暂停'
      : action === 'stop' ? '正在停止' : action === 'refresh_universe' ? '名单已刷新：' + j.count + ' 只'
      : '操作完成';
  }
  $('#startBtn').addEventListener('click', () => {
    $('#taskOpMsg').textContent = (state.status.total || 0) ? '正在启动后台抓取…'
      : '首次启动需拉取全量A股名单（约 1~2 分钟），随后进入后台抓取…';
    taskAction('start', {});
  });
  $('#resumeBtn').addEventListener('click', () => taskAction('resume', {}));
  $('#pauseBtn').addEventListener('click', () => taskAction('pause', {}));
  $('#stopBtn').addEventListener('click', () => taskAction('stop', {}));
  $('#universeBtn').addEventListener('click', () => {
    if (confirm('刷新全量A股名单？不会清除已抓取的财务缓存。')) taskAction('refresh_universe', {});
  });
  $('#peRefreshBtn').addEventListener('click', async () => {
    $('#taskOpMsg').textContent = '正在刷新全市场 PE 快照…';
    const j = await api('pe_refresh', {});
    $('#taskOpMsg').textContent = j.ok
      ? `PE 快照已更新：${j.trade_date}（${j.count} 只）` : ('PE 刷新失败：' + (j.trade_date || '接口异常'));
    if (j.ok) await loadOverview(true);
  });
  $('#loadOverviewBtn').addEventListener('click', () => loadOverview(true));
  $('#taskStats').addEventListener('click', e => {
    if (e.target.closest('#failedStatLink')) { switchTab('params'); loadFailed(); }
  });

  // ---------- 个股明细 ----------
  async function loadDetail(code) {
    if (!code) return;
    state.detailCode = code;
    $('#detailCode').value = code;
    $('#detailTitle').textContent = '加载中…';
    const j = await api('detail', {code});
    if (!j.ok) { $('#detailTitle').textContent = j.error || '加载失败'; return; }
    state.detail = j;
    const s = j.stock || {};
    $('#detailTitle').innerHTML = `<b>${esc(s.name)}</b> · ${esc(s.code)} · ${esc(s.market)} · 状态 ${esc(s.status)}`
      + (j.in_universe === false ? ' <span class="tag warn">按需查询（未入全量名单，财务数据已缓存）</span>' : '');
    $('#f10Link').href = j.f10_url || '#';
    $('#dyfLink').href = j.dyf_url || '#';
    $('#detailKpis').innerHTML = `
      <div class="kpi main"><div class="lb">TTM ROCE（${esc(j.ttm.date || '—')}）</div>
        <div class="v">${pct(j.ttm_roce)}</div><div class="s">滚动 12 个月营业利润 ÷ 最新期末投入资本</div></div>
      <div class="kpi"><div class="lb">最新年报 ROCE（${j.latest_year || '—'}）</div>
        <div class="v neutral">${pct(j.latest_roce)}</div><div class="s">年报营业利润 ÷ 年末投入资本</div></div>
      <div class="kpi"><div class="lb">近3年平均 ROCE</div>
        <div class="v neutral">${pct(j.avg3)}</div><div class="s">最近 ${Math.min(3, j.annual_count || 0)} 个已披露年报均值</div></div>
      <div class="kpi"><div class="lb">近5年平均 ROCE</div>
        <div class="v neutral">${pct(j.avg5)}</div><div class="s">最近 ${Math.min(5, j.annual_count || 0)} 个已披露年报均值</div></div>`;
    const t = j.ttm || {};
    $('#ttmExplain').textContent =
      `标的：${s.name} (${s.code}) · 最新报告期 ${t.date || '—'} · 共缓存 ${j.report_count || 0} 个报告期\n`
      + `TTM营业利润：${t.op == null ? '—' : yi(t.op)}（${t.formula || '数据不足'}）\n`
      + `投入资本：${t.ce == null ? '—' : yi(t.ce)} = 总资产 ${yi(t.total_assets)} − 流动负债 ${yi(t.current_liab)}（${t.date || ''}）\n`
      + `TTM ROCE = ${t.op == null ? '—' : (t.op / 1e8).toFixed(2) + ' 亿'} ÷ ${t.ce == null ? '—' : (t.ce / 1e8).toFixed(2) + ' 亿'} × 100% = ${pct(j.ttm_roce)}`
      + (j.pe_date ? `\n估值快照（${j.pe_date}）：静态PE ${num(j.pe_static, 2)} · TTM PE ${num(j.pe_ttm, 2)} · 收盘价 ${num(j.pe_close, 2)}` : '')
      + (j.note ? `\n说明：${j.note}` : '');
    const rows = j.annual || [];
    $('#annualCount').textContent = rows.length;
    let html = `<thead><tr><th>年度</th><th class="num">营业利润（亿元）</th><th class="num">总资产（亿元）</th>
      <th class="num">流动负债（亿元）</th><th class="num">投入资本（亿元）</th><th class="num">ROCE</th></tr></thead><tbody>`;
    rows.forEach(x => {
      html += `<tr><td>${x.year}</td><td class="num">${yi(x.operate_profit)}</td>
        <td class="num">${yi(x.total_assets)}</td><td class="num">${yi(x.current_liab)}</td>
        <td class="num">${yi(x.capital_employed)}</td><td class="num">${rate(x.roce)}</td></tr>`;
    });
    $('#annualTable').innerHTML = html + (rows.length ? '</tbody>' :
      '<tr><td class="hint" colspan="6" style="padding:14px">暂无年报数据，等待后台抓取或该标的无通用企业财务报表</td></tr></tbody>');
  }
  $('#goDetail').addEventListener('click', () => loadDetail($('#detailCode').value.trim()));
  $('#detailCode').addEventListener('keydown', e => { if (e.key === 'Enter') loadDetail($('#detailCode').value.trim()); });

  // ---------- 参数与数据库 ----------
  async function loadParams() {
    const [p, db] = await Promise.all([api('params_get', {}), api('db_stats', {})]);
    if (p.ok) {
      const d = p.params;
      $('#pMin').value = d.min_delay; $('#pMax').value = d.max_delay;
      $('#pInnerMin').value = d.inner_delay_min; $('#pInnerMax').value = d.inner_delay_max;
      $('#pRetry').value = d.retry; $('#pRetryBase').value = d.retry_base;
      $('#pTimeout').value = d.timeout; $('#pThreshold').value = d.threshold;
      const total = (state.status.total || 5583);
      const sec = total * ((d.min_delay + d.max_delay) / 2 + (d.inner_delay_min + d.inner_delay_max) / 2 + 0.5);
      $('#etaHint').textContent = `按当前间隔估算全量 ${total} 只需约 ${fmtSec(sec)}`;
    }
    if (db.ok) renderDb(db);
  }
  function renderDb(db) {
    $('#dbStats').innerHTML = Object.keys(db.stats || {}).map(t =>
      `<span class="tag">${esc(t)}：${db.stats[t]} 条</span>`).join('')
      + `<span class="hint">可清理白名单：${(db.whitelist || []).join(' / ')}</span>`;
  }
  $('#saveParams').addEventListener('click', async () => {
    const j = await api('params_update', {
      min_delay: Number($('#pMin').value), max_delay: Number($('#pMax').value),
      inner_delay_min: Number($('#pInnerMin').value), inner_delay_max: Number($('#pInnerMax').value),
      retry: Number($('#pRetry').value), retry_base: Number($('#pRetryBase').value),
      timeout: Number($('#pTimeout').value), threshold: Number($('#pThreshold').value)
    });
    $('#paramMsg').textContent = j.ok ? '参数已保存' : (j.error || '保存失败');
    if (j.ok) { state.params = j.params; renderKpis(); renderOverview(); loadParams(); }
  });
  $('#refreshDb').addEventListener('click', () => api('db_stats', {}).then(renderDb));
  async function loadFailed() {
    const j = await api('failed_list', {limit: 100});
    if (!j.ok) {
      $('#failedMsg').textContent = '加载失败：' + (j.error || '接口异常，请重启本地服务后重试');
      return;
    }
    $('#failedMsg').textContent = '';
    $('#failedBadge').textContent = j.failed != null ? j.failed : (j.items || []).length;
    const rows = j.items || [];
    if (!rows.length) {
      $('#failedTable').innerHTML = '<tbody><tr><td class="hint" style="padding:14px">暂无失败记录（后台每只抓取失败后立即写入，无需等待全部跑完）</td></tr></tbody>';
      return;
    }
    let html = `<thead><tr><th>代码</th><th>名称</th><th>市场</th><th>失败原因</th><th>时间</th></tr></thead><tbody>`;
    rows.forEach(x => {
      html += `<tr><td><a class="idx-link" data-code="${esc(x.code)}" href="javascript:;">${esc(x.code)}</a></td>`
        + `<td>${esc(x.name)}</td><td class="hint">${esc(x.market)}</td>`
        + `<td class="hint" style="white-space:normal;max-width:620px" title="${esc(x.error)}">${esc(x.error || '—')}</td>`
        + `<td class="hint">${esc(x.updated_at)}</td></tr>`;
    });
    $('#failedTable').innerHTML = html + '</tbody>';
  }
  $('#failedTable').addEventListener('click', e => {
    const a = e.target.closest('.idx-link'); if (a) { state.detailCode = a.dataset.code; switchTab('detail'); }
  });
  $('#refreshFailed').addEventListener('click', loadFailed);
  $('#retryFailed').addEventListener('click', async () => {
    const j = await api('retry_failed', {});
    if (!j.ok) { $('#failedMsg').textContent = j.error || '操作失败'; return; }
    $('#failedMsg').textContent = `已将 ${j.count} 只失败标的重新排队，点击「继续断点续跑」可重试`;
    state.status = j; renderStatus(); loadFailed();
  });
  $('#cleanCache').addEventListener('click', async () => {
    if (!confirm('确认清理全量财务缓存？已抓进度将重置，需重新后台抓取。')) return;
    const j = await api('db_clean', {tables: ['rs_financial']});
    if (j.ok) { alert(Object.values(j.result).join('；')); await refreshStatus(true); await loadParams(); }
  });

  // ---------- 页签、侧栏与初始化 ----------
  document.querySelectorAll('nav .tab').forEach(t =>
    t.addEventListener('click', () => switchTab(t.dataset.view)));
  $('#collapseBtn').addEventListener('click', () => $('#sidebar').classList.toggle('collapsed'));
  async function loadStrategies() {
    try {
      const j = await (await fetch('/api/strategies')).json();
      $('#strategyList').innerHTML = (j.strategies || []).map(s => {
        const active = s.id === 'roce_screener';
        const href = s._layout === 'folder' ? '/strategy/' + encodeURIComponent(s._dir || s.id) + '/index.html' : '/';
        return `<div class="strat ${active ? 'active' : ''}" data-href="${href}" title="${esc(s.name || '')}">`
          + `<span class="ic">${esc(s.icon || '策')}</span>`
          + `<span class="txt"><span class="nm">${esc(s.name || '')}</span></span>`
          + `<span class="tag ${active ? 'on' : ''}">${active ? '当前' : '切换'}</span></div>`;
      }).join('');
    } catch (e) {}
  }
  $('#strategyList').addEventListener('click', e => {
    const d = e.target.closest('[data-href]'); if (d) location.href = d.dataset.href;
  });

  // ---------- 总览表格高度可拖拽调整、表头冻结 ----------
  function initTableResize() {
    const box = $('#overviewBox'), handle = $('#overviewResize');
    const KEY = 'rs_overview_height';
    const fit = () => {
      const top = box.getBoundingClientRect().top;
      box.style.height = Math.max(260, window.innerHeight - top - 56) + 'px';
    };
    const saved = Number(localStorage.getItem(KEY) || 0);
    if (saved >= 200) box.style.height = saved + 'px';
    else fit();
    state.autoFitTable = () => { if (!localStorage.getItem(KEY)) fit(); };
    requestAnimationFrame(() => state.autoFitTable());
    let startY = 0, startH = 0;
    handle.addEventListener('mousedown', e => {
      e.preventDefault(); startY = e.clientY; startH = box.getBoundingClientRect().height;
      const onMove = ev => {
        const h = Math.max(200, Math.min(window.innerHeight - 80, startH + ev.clientY - startY));
        box.style.height = h + 'px';
        try { localStorage.setItem(KEY, String(h)); } catch (err) {}
      };
      const onUp = () => {
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
    handle.addEventListener('dblclick', () => {
      try { localStorage.removeItem(KEY); } catch (err) {}
      fit();
    });
    window.addEventListener('resize', () => state.autoFitTable());
  }

  const qCode = new URLSearchParams(location.search).get('code');
  if (qCode) { state.detailCode = qCode; switchTab('detail'); }
  initTableResize();
  loadStrategies();
  refreshStatus(true);
  setInterval(() => refreshStatus(false), 3000);
})();
