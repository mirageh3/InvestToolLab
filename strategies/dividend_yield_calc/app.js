/* 分红率计算器 - 前端逻辑 */
(function () {
  const BASE = '/api/strategy/dividend_yield_calc';
  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>\"]/g, c =>
    ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const num = (v, d) => v == null ? '—' : Number(v).toFixed(d == null ? 2 : d);
  const pct = (v, d) => v == null ? '—' : num(v, d == null ? 2 : d) + '%';
  const rateHtml = v => v == null ? '—' : `<span class="red">${pct(v)}</span>`;
  let state = { targets: [], params: {}, detail: null, detailCode: null, sources: [], stats: {},
                sort: {key: 'yield_normal', dir: -1} };
  let suggestTimer = null;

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
    if (name === 'detail') {
      fillDetailSelect();
      const code = state.detailCode || $('#detailSelect').value || (state.targets[0] && state.targets[0].code);
      if (code) loadDetail(code); else renderDetailEmpty();
    }
    if (name === 'params') loadParams();
  }

  async function loadTargets(fast) {
    const j = await api(fast ? 'targets_list' : 'targets_refresh', {});
    if (j.ok) { state.targets = j.targets || []; state.params = j.params || state.params; }
    renderKpis(); renderOverview(); fillDetailSelect();
    if (state.detailCode && $('#view-detail').classList.contains('active')) loadDetail(state.detailCode);
  }

  function renderKpis() {
    const list = state.targets || [];
    const avg = arr => arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : null;
    const normals = list.map(x => x.yield_normal).filter(v => v != null);
    const ttms = list.map(x => x.yield_1y).filter(v => v != null);
    const special = list.reduce((a, x) => a + (x.count_special || 0), 0);
    $('#kpis').innerHTML = `
      <div class="kpi"><div class="lb">跟踪标的</div><div class="v neutral">${list.length}</div><div class="s">开放基金 / ETF / A股 / B股</div></div>
      <div class="kpi main"><div class="lb">平均常态年度股息率</div><div class="v">${pct(avg(normals))}</div><div class="s">剔除特别分红，近 ${state.params.normal_years || 3} 年均值</div></div>
      <div class="kpi"><div class="lb">平均 TTM 股息率</div><div class="v">${pct(avg(ttms))}</div><div class="s">近 12 个月实际除息</div></div>
      <div class="kpi"><div class="lb">特别分红标记</div><div class="v neutral">${special}</div><div class="s">自动识别并可从常态口径剔除</div></div>`;
    $('#targetCount').textContent = list.length;
    $('#refreshHint').textContent = state.updated_at ? '最近计算 ' + state.updated_at : '';
  }

  function sortTargets(list) {
    const s = state.sort || {};
    if (!s.key) return list;
    return list.slice().sort((a, b) => {
      const va = a[s.key], vb = b[s.key];
      if (va == null && vb == null) return 0;
      if (va == null) return 1;   // 无数据恒排末尾，不随升降序翻转
      if (vb == null) return -1;
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * s.dir;
      return String(va).localeCompare(String(vb), 'zh-CN') * s.dir;
    });
  }
  function th(label, key, numCol) {
    const s = state.sort || {};
    const mark = s.key === key ? (s.dir === -1 ? ' ▼' : ' ▲') : '';
    return `<th class="sortable ${numCol ? 'num' : ''}" data-k="${key}" title="点击按此列排序">${label}${mark}</th>`;
  }

  function renderOverview() {
    const list = sortTargets(state.targets || []);
    if (!list.length) {
      $('#overviewTable').innerHTML = '<tbody><tr><td class="hint" style="padding:18px">清单为空，请在上方输入代码添加标的</td></tr></tbody>';
      return;
    }
    let html = `<thead><tr>${th('代码', 'code')}${th('名称', 'name')}${th('类型', 'kind_label')}${th('现价/净值', 'price', true)}
      ${th('常态年度股息率', 'yield_normal', true)}${th('中位数年度', 'yield_normal_median', true)}${th('静态股息率', 'yield_static', true)}${th('TTM股息率', 'yield_1y', true)}
      ${th('近N年平均', 'yield_avg', true)}${th('今年已分红', 'ytd_amount', true)}${th('近5年平均ROCE', 'roce_avg5', true)}
      <th>标记</th><th>操作</th></tr></thead><tbody>`;
    list.forEach(x => {
      const tags = [];
      if (x.count_special) tags.push(`<span class="tag err">特别 ${x.count_special}</span>`);
      if (x.count_plan) tags.push(`<span class="tag plan">预案 ${x.count_plan}</span>`);
      if (x.include_plan) tags.push('<span class="tag ok">含预案</span>');
      html += `<tr>
        <td><a class="idx-link" data-code="${esc(x.code)}" href="javascript:;">${esc(x.code)}</a></td>
        <td>${esc(x.name)}</td>
        <td><span class="badge">${esc(x.kind_label)}</span></td>
        <td class="num">${num(x.price, 3)} <span class="hint">${esc(x.currency)}</span><div class="hint">${esc(x.quote_date || '')} ${esc(x.quote_source || '')}</div></td>
        <td class="num">${rateHtml(x.yield_normal)}</td>
        <td class="num">${rateHtml(x.yield_normal_median)}</td>
        <td class="num">${x.yield_static == null ? '—' : rateHtml(x.yield_static) + `<div class="hint">${esc(x.static_year)} 年度</div>`}</td>
        <td class="num">${rateHtml(x.yield_1y)}</td>
        <td class="num">${rateHtml(x.yield_avg)}</td>
        <td class="num">${num(x.ytd_amount, 4)} <span class="hint">${esc(x.currency)}/股</span></td>
        <td class="num">${x.roce_avg5 == null ? '—' : `<span class="roce-v">${pct(x.roce_avg5)}</span>`}</td>
        <td>${tags.join(' ') || '—'}</td>
        <td><button class="btn sm idx-link" data-code="${esc(x.code)}">详情</button>
            <button class="btn sm danger del-btn" data-code="${esc(x.code)}">删除</button></td>
      </tr>`;
    });
    $('#overviewTable').innerHTML = html + '</tbody>';
  }

  // ---------- 添加与联想 ----------
  $('#addKey').addEventListener('input', e => {
    const key = e.target.value.trim();
    clearTimeout(suggestTimer);
    suggestTimer = setTimeout(async () => {
      if (!key) { $('#suggestBox').style.display = 'none'; return; }
      const j = await api('suggest', {key});
      const box = $('#suggestBox');
      if (!j.ok || !(j.rows || []).length) { box.style.display = 'none'; return; }
      box.innerHTML = j.rows.map(r =>
        `<div data-code="${esc(r.code)}" data-kind="${esc(r.kind)}" data-name="${esc(r.name)}">`
        + `<b>${esc(r.code)}</b> ${esc(r.name)} <span class="badge">${esc(r.kind_label)}</span>`
        + `<span class="hint">${esc(r.security_type || '')}</span></div>`).join('');
      box.style.display = '';
    }, 220);
  });
  $('#suggestBox').addEventListener('click', e => {
    const d = e.target.closest('[data-code]'); if (!d) return;
    $('#addKey').value = d.dataset.code;
    $('#addKind').value = d.dataset.kind;
    $('#addMsg').textContent = `已识别：${d.dataset.name}（${d.dataset.kind}）`;
    $('#suggestBox').style.display = 'none';
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('.rel')) $('#suggestBox').style.display = 'none';
  });
  $('#addBtn').addEventListener('click', async () => {
    const code = $('#addKey').value.trim();
    if (!code) { $('#addMsg').textContent = '请输入 6 位代码或名称'; return; }
    const kind = $('#addKind').value;
    $('#addMsg').textContent = '正在抓取分红与现价并计算…';
    const j = await api('target_add', {code, kind, include_plan: $('#addPlan').checked});
    if (!j.ok) { $('#addMsg').textContent = '添加失败：' + (j.error || '未知错误'); return; }
    $('#addMsg').textContent = `已添加 ${j.name}（${j.kind_label}，${j.currency}），${
      j.dividend_count || 0} 条分红，常态 ${pct(j.yield_normal)}，TTM ${pct(j.yield_1y)}`;
    $('#addKey').value = ''; $('#addKind').value = ''; $('#addPlan').checked = false;
    await loadTargets(true);
    if (j.code) loadDetail(j.code);
  });
  $('#addKey').addEventListener('keydown', e => { if (e.key === 'Enter') $('#addBtn').click(); });
  $('#refreshAll').addEventListener('click', async () => {
    const btn = $('#refreshAll'); btn.disabled = true;
    $('#refreshMsg').textContent = '正在逐只刷新分红与现价…';
    await loadTargets(false);
    btn.disabled = false;
    $('#refreshMsg').textContent = '刷新完成';
  });
  $('#overviewTable').addEventListener('click', async e => {
    const head = e.target.closest('th[data-k]');
    if (head) {
      const key = head.dataset.k;
      if (state.sort && state.sort.key === key) state.sort.dir *= -1;
      else state.sort = {key, dir: ['code', 'name', 'kind_label'].includes(key) ? 1 : -1};
      renderOverview();
      return;
    }
    const link = e.target.closest('.idx-link');
    if (link) {
      state.detailCode = link.dataset.code;
      switchTab('detail');
      return;
    }
    const del = e.target.closest('.del-btn');
    if (del) {
      const code = del.dataset.code;
      if (!confirm('确认删除标的 ' + code + ' 及其分红缓存？')) return;
      const j = await api('target_delete', {code});
      if (j.ok) { if (state.detailCode === code) { state.detailCode = null; state.detail = null; renderDetailEmpty(); } await loadTargets(true); }
    }
  });

  // ---------- 标的详情 ----------
  function fillDetailSelect() {
    const sel = $('#detailSelect');
    const cur = state.detailCode || sel.value;
    sel.innerHTML = (state.targets || []).map(x =>
      `<option value="${esc(x.code)}">${esc(x.name)} (${esc(x.code)} · ${esc(x.kind_label)})</option>`).join('');
    if (cur && (state.targets || []).some(x => x.code === cur)) sel.value = cur;
  }
  $('#detailSelect').addEventListener('change', e => loadDetail(e.target.value));

  function renderDetailEmpty() {
    state.detailCode = null; state.detail = null;
    $('#detailPrice').textContent = '暂无跟踪标的，请先到计算总览添加';
    $('#detailPage').style.display = 'none';
    $('#goRoce').style.display = 'none';
    $('#addWatchBtn').style.display = 'none';
    $('#watchHint').textContent = '';
    $('#detailKpis').innerHTML = ''; $('#divTable').innerHTML = '';
    $('#roceKpis').innerHTML = ''; $('#roceTable').innerHTML = '';
    $('#roceHint').textContent = ''; $('#roceNote').textContent = '';
    $('#detailExplain').textContent = ''; $('#divCount').textContent = '0';
    drawYearChart();
  }

  async function loadDetail(code) {
    if (!code) return renderDetailEmpty();
    state.detailCode = code;
    $('#detailMsg').textContent = '加载中…';
    const j = await api('detail_auto', {code});
    $('#detailMsg').textContent = '';
    if (!j.ok) { $('#detailPrice').textContent = j.error || '加载失败'; return; }
    state.detail = j;
    const q = j.quote || {};
    $('#detailPrice').innerHTML = `${esc(j.name)} · ${esc(j.kind_label)} · 现价/净值 <b>${num(q.price, 3)} ${esc(j.currency)}</b> <span class="hint">${esc(q.quote_date || '')} ${esc(q.source || '')}</span>`;
    $('#detailPage').style.display = ''; $('#detailPage').href = j.page_url || '#';
    $('#goRoce').style.display = ''; $('#goRoce').href = j.roce_url || ('/strategy/roce_screener/index.html?code=' + encodeURIComponent(code));
    $('#addWatchBtn').style.display = j.in_watchlist ? 'none' : '';
    $('#watchHint').innerHTML = j.in_watchlist
      ? '' : '<span class="tag warn">按需计算（未加入分红率总览清单，数据已缓存）</span>';
    if (!j.in_watchlist && !Array.from($('#detailSelect').options).some(o => o.value === code)) {
      const opt = document.createElement('option');
      opt.value = code; opt.textContent = `${j.name} (${code}) · 按需`;
      $('#detailSelect').appendChild(opt);
    }
    $('#detailSelect').value = code;
    $('#optPlan').checked = !!j.include_plan;
    $('#optExSpecial').checked = !!j.exclude_special;
    $('#optYears').value = String(j.normal_years || 3);
    $('#optStart').value = j.avg_start || '';
    $('#optEnd').value = j.avg_end || '';

    const cur = j.currency;
    $('#detailKpis').innerHTML = `
      <div class="kpi main"><div class="lb">常态年度股息率（主口径 · 近 ${j.normal_years} 年）</div>
        <div class="v">${pct(j.yield_normal)}</div>
        <div class="s">年均 ${num(j.annual_avg, 4)} ${esc(cur)}/股 ÷ 现价 ${num(q.price, 3)}；中位数口径 ${pct(j.yield_normal_median)}</div></div>
      <div class="kpi"><div class="lb">近1年（TTM）股息率</div>
        <div class="v">${pct(j.yield_1y)}</div>
        <div class="s">近12个月实际除息 ${num(j.sum_1y, 4)} ${esc(cur)}/股${j.exclude_special && j.count_special ? `（已剔除特别 ${j.count_special} 笔，含特别为 ${pct(j.yield_1y_with_special)}）` : ''}</div></div>
      <div class="kpi"><div class="lb">近N年平均股息率（${esc(j.avg_start)} ~ ${esc(j.avg_end)}）</div>
        <div class="v">${pct(j.yield_avg)}</div>
        <div class="s">区间 ${num(j.sum_avg, 4)} ÷ ${num(j.avg_months, 1)} 月 × 12 = 年均 ${num(j.annualized_avg, 4)} ÷ 现价</div></div>
      <div class="kpi"><div class="lb">今年已分红金额（${new Date().getFullYear()} 年）</div>
        <div class="v neutral">${num(j.ytd_amount, 4)} <span style="font-size:12px">${esc(cur)}/股</span></div>
        <div class="s">${j.count_ytd} 次 · 对应股息率 <b class="red">${pct(j.yield_ytd)}</b></div></div>
      <div class="kpi"><div class="lb">静态股息率（${j.static_year} 完整年度）</div>
        <div class="v">${pct(j.yield_static)}</div>
        <div class="s">${esc(j.static_year)} 年度已除息 ${num(j.static_amount, 4)} ${esc(cur)}/股 ÷ 现价 ${num(q.price, 3)}；特别 ${j.count_special} 笔 · 预案 ${j.count_plan} 笔（预计 ${num(j.plan_sum, 4)}）</div></div>`;

    $('#divCount').textContent = (j.records || []).length;
    let html = `<thead><tr><th>公告日期</th><th>除息日</th><th>年度</th>
      <th class="num">每10股 RMB</th><th class="num">税前红利（${esc(cur)}/股）</th><th class="num">官方汇率</th>
      <th>进度</th><th>标记</th><th>排除</th><th>说明</th></tr></thead><tbody>`;
    (j.records || []).forEach(r => {
      const key = `${esc(r.ann_date)}|${esc(r.ex_date)}`;
      const marks = [];
      if (r.special) marks.push('<span class="tag err">特别分红</span>');
      if (r.is_plan) marks.push('<span class="tag plan">待实施预案</span>');
      if (r.excluded) marks.push('<span class="tag warn">已手动排除</span>');
      if (r.included && !r.excluded) marks.push('<span class="tag ok">计入</span>');
      html += `<tr style="${r.excluded ? 'opacity:.5' : ''}">
        <td>${esc(r.ann_date)}</td><td>${esc(r.ex_date || '—')}</td><td>${r.year || ''}</td>
        <td class="num">${num(r.per10_rmb, 4)}</td>
        <td class="num"><b>${num(r.per_share_native, 4)}</b></td>
        <td class="num">${r.fx_rate == null ? '—' : num(r.fx_rate, 4)}</td>
        <td>${esc(r.progress || '')}</td><td>${marks.join(' ') || '—'}</td>
        <td><input type="checkbox" class="excl-box" data-key="${key}" ${r.excluded ? 'checked' : ''}></td>
        <td class="hint">${esc(r.note || '')}</td></tr>`;
    });
    $('#divTable').innerHTML = html + '</tbody>';
    $('#detailExplain').textContent =
      `标的：${j.name} (${j.code}) · 类型 ${j.kind_label} · 分母 ${num(q.price, 3)} ${cur}（${q.source || ''} ${q.quote_date || ''}）\n`
      + `口径：常态=${num(j.annual_avg, 4)} ÷ ${num(q.price, 4)} = ${pct(j.yield_normal)}；`
      + `TTM=${num(j.sum_1y, 4)} ÷ ${num(q.price, 4)} = ${pct(j.yield_1y)}（窗口自 ${j.cutoff_1y}）；`
      + `近N年平均=${num(j.sum_avg, 4)} ÷ ${num(j.avg_months, 1)} 月 × 12 ÷ ${num(q.price, 4)} = ${pct(j.yield_avg)}；`
      + `中位数年度=${num(j.annual_median, 4)} ÷ ${num(q.price, 4)} = ${pct(j.yield_normal_median)}；`
      + `静态(${j.static_year})=${num(j.static_amount, 4)} ÷ ${num(q.price, 4)} = ${pct(j.yield_static)}；`
      + `今年已分红=${num(j.ytd_amount, 4)} ${cur}/股（对应 ${pct(j.yield_ytd)}）\n`
      + `特别分红识别：近 8 笔中位数 × ${j.special_mult} 且前后 2 年邻域中位数 × ${j.special_mult}，自动标记 ${j.count_special} 笔；`
      + `手动排除 ${j.count_excluded} 笔；预案${j.include_plan ? '参与（按公告日归属年度）' : '不参与'}（${j.count_plan} 笔，预计 ${num(j.plan_sum, 4)} ${cur}/股）\n`
      + `${j.kind === 'bshare' ? 'B股分红直接采用新浪公告披露的 USD/HKD 税前红利（每10股→每股），不折人民币；外币折算汇率仅供溯源。' : '分红金额与现价同币种，直接相除。'}`;
    renderRoce(j.roce);
    drawYearChart();
  }

  function renderRoce(r) {
    if (!r || !r.applicable) {
      $('#roceHint').textContent = '';
      $('#roceKpis').innerHTML = `<div class="kpi"><div class="lb">ROCE 适用性</div>
        <div class="v neutral" style="font-size:16px">不适用</div>
        <div class="s">${esc((r && r.reason) || '开放基金/ETF 无企业营业利润与资产负债表')}</div></div>`;
      $('#roceTable').innerHTML = '';
      $('#roceNote').textContent = '';
      return;
    }
    const rows = r.rows || [];
    $('#roceHint').textContent = rows.length
      ? `已缓存 ${rows.length} 个年报 · 最新 ${r.latest_year} 年报` : '';
    const fmt = v => v == null ? '—' : (v / 1e8).toFixed(2) + ' 亿';
    $('#roceKpis').innerHTML = `
      <div class="kpi main"><div class="lb">最新年报 ROCE（${r.latest_year || '—'}）</div>
        <div class="v" style="color:var(--pri)">${pct(r.latest_roce)}</div>
        <div class="s">营业利润 ÷ (总资产 − 流动负债)，期末截面口径</div></div>
      <div class="kpi"><div class="lb">近3年平均 ROCE</div>
        <div class="v neutral">${pct(r.avg3)}</div>
        <div class="s">最近 ${Math.min(3, r.count || 0)} 个已披露年报算术平均</div></div>
      <div class="kpi"><div class="lb">近5年平均 ROCE</div>
        <div class="v neutral">${pct(r.avg5)}</div>
        <div class="s">最近 ${Math.min(5, r.count || 0)} 个已披露年报算术平均；总览同列</div></div>`;
    if (!rows.length) {
      $('#roceTable').innerHTML =
        `<tbody><tr><td class="hint" style="padding:12px">${esc(r.reason || '暂无 ROCE 数据')}</td></tr></tbody>`;
      $('#roceNote').textContent = '';
      return;
    }
    let html = `<thead><tr><th>年度</th><th class="num">营业利润（亿元）</th><th class="num">总资产（亿元）</th>
      <th class="num">流动负债（亿元）</th><th class="num">投入资本（亿元）</th><th class="num">ROCE</th><th>数据源</th></tr></thead><tbody>`;
    rows.forEach(x => {
      html += `<tr><td>${x.year}</td><td class="num">${fmt(x.operate_profit)}</td>
        <td class="num">${fmt(x.total_assets)}</td><td class="num">${fmt(x.current_liab)}</td>
        <td class="num">${fmt(x.capital_employed)}</td>
        <td class="num"><b class="roce-v">${pct(x.roce)}</b></td>
        <td class="hint">${esc(x.source || '')}</td></tr>`;
    });
    $('#roceTable').innerHTML = html + '</tbody>';
    $('#roceNote').textContent =
      '口径：ROCE = 年报营业利润 ÷ (年末总资产 − 年末流动负债) × 100%，投入资本为期末截面值；金额按人民币亿元展示，比率不受币种影响。'
      + '数据源：东方财富 F10 通用企业利润表 RPT_F10_FINANCE_GINCOME 与资产负债表 RPT_F10_FINANCE_GBALANCE，缓存到 dyf_roce。'
      + '缺失年报不补 0，近3/5年平均仅按已披露年报计算；银行/保险等金融类无流动负债口径，不适用。';
  }

  $('#refreshRoce').addEventListener('click', async () => {
    const code = $('#detailSelect').value; if (!code) return;
    $('#roceHint').textContent = '正在从东方财富抓取年报财务数据…';
    const j = await api('roce_refresh', {code});
    if (j.ok) {
      renderRoce(j.roce);
      if (j.reason) $('#roceHint').textContent = j.reason;
      loadTargets(true);
    } else {
      $('#roceHint').textContent = j.error || '重抓失败';
    }
  });

  function drawYearChart() {
    const canvas = $('#yearChart');
    if (!canvas) return;
    const d = state.detail;
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth || 900, H = canvas.clientHeight || 300;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!d || !(d.yearly || []).length) {
      ctx.fillStyle = '#6b7280'; ctx.font = '13px sans-serif';
      ctx.fillText('暂无数据', 30, 40); return;
    }
    const rows = d.yearly.filter(r => r.year >= new Date().getFullYear() - 11);
    const n = rows.length, L = 56, R = 20, T = 24, B = 30;
    const pw = W - L - R, ph = H - T - B;
    const ymax = Math.max.apply(null, rows.map(r => r.amount).concat([0.01])) * 1.15;
    const Y = v => T + ph - v / ymax * ph;
    const bw = Math.min(42, pw / n * 0.62);
    ctx.strokeStyle = '#eef2f7'; ctx.fillStyle = '#6b7280'; ctx.font = '10px sans-serif';
    for (let k = 0; k <= 4; k++) {
      const v = ymax * k / 4, y = Y(v);
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(W - R, y); ctx.stroke();
      ctx.fillText(v.toFixed(2), 6, y + 3);
    }
    rows.forEach((r, i) => {
      const x = L + (i + 0.5) * pw / n - bw / 2;
      const y = Y(r.amount), h = Math.max(1, T + ph - y);
      if (r.amount > 0) {
        ctx.fillStyle = r.special_count ? '#dc2626' : (r.plan_count && d.include_plan ? '#7dd3fc' : '#2563eb');
        ctx.fillRect(x, y, bw, h);
        ctx.fillStyle = '#374151'; ctx.font = '10px sans-serif';
        ctx.fillText(r.amount.toFixed(3), x - 4, y - 6);
      }
      ctx.fillStyle = '#6b7280'; ctx.font = '10px sans-serif';
      ctx.fillText(String(r.year), x + bw / 2 - 11, H - 8);
      if (r.special_count) { ctx.fillStyle = '#dc2626'; ctx.fillText('★', x + bw / 2 - 3, y - 18); }
    });
    $('#chartLegend').innerHTML =
      `<span><i style="display:inline-block;width:10px;height:10px;background:#2563eb;border-radius:2px;margin-right:4px"></i>常态年度分红（${esc(d.currency)}/股）</span>`
      + `<span><i style="display:inline-block;width:10px;height:10px;background:#dc2626;border-radius:2px;margin-right:4px"></i>含特别分红年度（★）</span>`
      + `<span><i style="display:inline-block;width:10px;height:10px;background:#7dd3fc;border-radius:2px;margin-right:4px"></i>预案归属年度</span>`
      + `<span class="hint">柱高为计入口径的年度合计（剔除特别分红/手动排除后）</span>`;
  }
  window.addEventListener('resize', () => { if (state.detail && $('#view-detail').classList.contains('active')) drawYearChart(); });

  function applyDetailOpts() {
    const code = $('#detailSelect').value; if (!code) return;
    api('target_update', {
      code, include_plan: $('#optPlan').checked,
      exclude_special: $('#optExSpecial').checked,
      normal_years: Number($('#optYears').value),
      avg_start: $('#optStart').value, avg_end: $('#optEnd').value
    }).then(j => {
      if (!j.ok) { alert(j.error || '更新失败'); return; }
      loadDetail(code);
    });
  }
  $('#applyOpt').addEventListener('click', applyDetailOpts);
  $('#refreshOne').addEventListener('click', async () => {
    const code = $('#detailSelect').value; if (!code) return;
    $('#detailMsg').textContent = '正在重抓分红与现价…';
    const j = await api('detail', {code, refresh: true});
    $('#detailMsg').textContent = '';
    if (j.ok) { state.detail = j; loadDetail(code); loadTargets(true); }
    else alert(j.error || '重抓失败');
  });
  $('#addWatchBtn').addEventListener('click', async () => {
    const code = state.detailCode; if (!code) return;
    const j = await api('target_add', {code, kind: state.detail && state.detail.kind});
    if (!j.ok) { alert(j.error || '加入清单失败'); return; }
    await loadTargets(true);
    loadDetail(code);
  });
  $('#divTable').addEventListener('change', async e => {
    const box = e.target.closest('.excl-box'); if (!box) return;
    const [ann, ex] = box.dataset.key.split('|');
    const j = await api('record_toggle', {
      code: $('#detailSelect').value, ann_date: ann, ex_date: ex,
      excluded: box.checked
    });
    if (j.ok) loadDetail(j.code); else alert(j.error || '操作失败');
  });

  // ---------- 参数设置 ----------
  async function loadParams() {
    const [p, s, db] = await Promise.all([api('params_get', {}), api('source_info', {}), api('db_stats', {})]);
    if (p.ok) {
      $('#pMult').value = p.params.special_mult;
      $('#pYears').value = String(p.params.normal_years);
      $('#pPlan').checked = !!p.params.include_plan;
      $('#pExSpecial').checked = !!p.params.exclude_special;
    }
    if (s.ok) $('#sourceTable').innerHTML =
      '<thead><tr><th>用途</th><th>数据源</th><th>说明</th></tr></thead><tbody>'
      + (s.sources || []).map(r => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td><td class="hint">${esc(r[2])}</td></tr>`).join('') + '</tbody>';
    if (db.ok) renderDb(db);
  }
  function renderDb(db) {
    $('#dbStats').innerHTML = Object.keys(db.stats || {}).map(t =>
      `<span class="tag">${esc(t)}：${db.stats[t]} 条</span>`).join('')
      + `<span class="hint">可清理白名单：${(db.whitelist || []).join(' / ')}</span>`;
  }
  $('#saveParams').addEventListener('click', async () => {
    const j = await api('params_update', {
      special_mult: Number($('#pMult').value),
      normal_years: Number($('#pYears').value),
      include_plan: $('#pPlan').checked,
      exclude_special: $('#pExSpecial').checked
    });
    $('#paramMsg').textContent = j.ok ? '已保存并重算全部标的' : (j.error || '保存失败');
    if (j.ok) { state.params = j.params; renderKpis(); renderOverview(); fillDetailSelect(); }
  });
  $('#refreshDb').addEventListener('click', () => api('db_stats', {}).then(renderDb));
  $('#cleanCache').addEventListener('click', async () => {
    if (!confirm('确认清理分红明细与现价缓存？跟踪清单与参数将保留，重新刷新即可恢复。')) return;
    const j = await api('db_clean', {tables: ['dyf_dividends', 'dyf_quotes']});
    if (j.ok) { alert(Object.values(j.result).join('；')); await loadTargets(true); await loadParams(); }
  });

  // ---------- 集思录持仓增量导入 ----------
  const jslGroups = () => Array.from(document.querySelectorAll('.jsl-grp:checked')).map(x => x.value);
  async function loadJslStatus() {
    const j = await api('jsl_status', {});
    if (!j.ok) return;
    $('#jslCookieState').innerHTML = j.cookie_configured
      ? `<span class="tag ok">Cookie 已配置 ${esc(j.cookie_masked)}</span>`
      : '<span class="tag warn">Cookie 未配置</span>';
    if (j.login_status && (j.login_status.status === 'starting' || j.login_status.status === 'waiting')) {
      $('#jslLoginMsg').textContent = j.login_status.message || '登录窗口已打开';
      pollJslLogin();
    }
  }
  async function pollJslLogin() {
    let tries = 0;
    const timer = setInterval(async () => {
      tries++;
      try {
        const st = await (await fetch('/api/login/status')).json();
        $('#jslLoginMsg').textContent = st.message || st.status;
        if (st.status === 'success' || st.status === 'failed' || tries > 160) {
          clearInterval(timer);
          await loadJslStatus();
          if (st.status === 'success') $('#jslLoginMsg').textContent = 'Cookie 已自动保存，可预览或增量导入持仓';
        }
      } catch (e) { clearInterval(timer); }
    }, 2000);
  }
  $('#jslLoginBtn').addEventListener('click', async () => {
    $('#jslLoginMsg').textContent = '正在打开集思录登录浏览器…';
    const j = await (await fetch('/api/login/start', {method: 'POST'})).json();
    if (!j.ok) { $('#jslLoginMsg').textContent = '启动失败：' + (j.error || ''); return; }
    $('#jslLoginMsg').textContent = j.message || '请在弹出的浏览器中登录集思录';
    pollJslLogin();
  });
  async function jslCall(action) {
    const groups = jslGroups();
    if (!groups.length) { $('#jslImportMsg').textContent = '请至少勾选一个导入类别'; return null; }
    const j = await api(action, {position_url: $('#jslUrl').value.trim(), groups});
    if (!j.ok) {
      $('#jslImportMsg').textContent = (action === 'jsl_preview' ? '预览失败：' : '导入失败：') + (j.error || '');
      return null;
    }
    return j;
  }
  $('#jslPreviewBtn').addEventListener('click', async () => {
    const j = await jslCall('jsl_preview'); if (!j) return;
    $('#jslImportMsg').textContent = `${j.msg}；待新增 ${j.new_count}，已存在 ${j.exists_count}`;
    if (!(j.items || []).length) { $('#jslPreviewBox').innerHTML = ''; return; }
    $('#jslPreviewBox').innerHTML = '<table><thead><tr><th>代码</th><th>名称</th><th>持仓类别</th><th>计算类型</th><th>状态</th></tr></thead><tbody>'
      + j.items.map(x => `<tr><td>${esc(x.code)}</td><td>${esc(x.name)}</td><td>${esc(x.group_label)}</td><td>${esc(x.kind_label)}</td><td>${x.exists ? '<span class="tag warn">已存在</span>' : '<span class="tag ok">待新增</span>'}</td></tr>`).join('')
      + '</tbody></table>';
  });
  $('#jslImportBtn').addEventListener('click', async () => {
    const btn = $('#jslImportBtn'); btn.disabled = true;
    $('#jslImportMsg').textContent = '正在增量导入并计算分红率…';
    const j = await jslCall('jsl_import');
    btn.disabled = false;
    if (!j) return;
    $('#jslImportMsg').textContent = `新增 ${j.added.length} 只，已存在跳过 ${j.skipped.length} 只，失败 ${j.failed.length} 只；${j.msg}`;
    $('#jslPreviewBox').innerHTML = '';
    state.params = j.params || state.params;
    renderKpis(); renderOverview(); fillDetailSelect();
    loadJslStatus();
  });

  // ---------- 页签与侧栏 ----------
  document.querySelectorAll('nav .tab').forEach(t =>
    t.addEventListener('click', () => switchTab(t.dataset.view)));
  async function loadStrategies() {
    try {
      const j = await (await fetch('/api/strategies')).json();
      const list = j.strategies || [];
      $('#strategyList').innerHTML = list.map(s => {
        const active = s.id === 'dividend_yield_calc';
        const dir = s._dir || s.id;
        const href = s._layout === 'folder' ? '/strategy/' + encodeURIComponent(dir) + '/index.html' : '/';
        return `<div class="strat ${active ? 'active' : ''}" data-href="${href}" title="${esc(s.name || '')}">`
          + `<span class="ic">${esc(s.icon || '策')}</span>`
          + `<span class="txt"><span class="nm">${esc(s.name || '')}</span></span>`
          + `<span class="tag ${active ? 'on' : ''}">${active ? '当前' : '切换'}</span></div>`;
      }).join('');
    } catch (e) {}
  }
  $('#strategyList').addEventListener('click', e => {
    const d = e.target.closest('[data-href]'); if (!d) return;
    if (d.dataset.href === location.pathname) return;
    location.href = d.dataset.href;
  });
  $('#collapseBtn').addEventListener('click', () => {
    const a = $('#sidebar'); a.classList.toggle('collapsed');
    $('#collapseBtn').textContent = a.classList.contains('collapsed') ? '»' : '«';
  });

  const qCode = new URLSearchParams(location.search).get('code');
  if (qCode) { state.detailCode = qCode; switchTab('detail'); }
  loadStrategies();
  loadTargets(true);
  loadJslStatus();
})();
