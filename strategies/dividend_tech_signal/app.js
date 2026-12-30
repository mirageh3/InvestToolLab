/* 红利类指数技术买卖点提示 - 前端逻辑 */
(function () {
  const BASE = '/api/strategy/dividend_tech_signal';
  const STREAM = BASE + '/stream/';
  const COLORS = ['#2563eb', '#d97706', '#7c3aed', '#0891b2', '#e11d48'];
  let state = { indices: [], params: null, phase: '', detail: null, stats: {}, sources: [] };
  let chartData = null;

  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const num = (v, d) => v == null ? '—' : Number(v).toFixed(d == null ? 2 : d);
  const pct = (v, d) => v == null ? '—' : (v * 100).toFixed(d == null ? 2 : d) + '%';
  // 距达成涨跌幅：正值（需上涨）红、负值（需下跌）绿
  const dpct = v => v == null ? '' :
    `<span style="color:${v > 0 ? '#dc2626' : (v < 0 ? '#16a34a' : '#6b7280')};font-size:11px">(${v > 0 ? '+' : ''}${(v * 100).toFixed(2)}%)</span>`;

  async function api(action, body) {
    const r = await fetch(BASE + '/' + action, {
      method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-cache'},
      body: JSON.stringify(body || {})
    });
    return r.json();
  }

  async function stream(action, body, onFrame) {
    const r = await fetch(STREAM + action, {
      method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body || {})
    });
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '', doneSeen = false;
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 2);
        if (line.startsWith('data: ')) {
          try {
            const obj = JSON.parse(line.slice(6));
            onFrame(obj);
            if (obj.type === 'done') { doneSeen = true; break; }
          } catch (e) {}
        }
      }
      if (doneSeen) break;
    }
  }

  function applyPayload(p) {
    if (!p) return;
    state.indices = p.indices || [];
    state.params = p.params || state.params;
    state.phase = p.phase || '';
    renderKpis(); renderOverview(); fillDetailSelect();
    if (state.detail && $('#view-detail').classList.contains('active')) loadDetail(state.detail.code);
  }

  // ---------- 页签 ----------
  document.querySelectorAll('nav .tab').forEach(t => t.addEventListener('click', () => {
    document.querySelectorAll('nav .tab').forEach(x => x.classList.toggle('active', x === t));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + t.dataset.view));
    if (t.dataset.view === 'detail') {
      fillDetailSelect();
      const code = $('#detailSelect').value || (state.indices[0] && state.indices[0].code);
      if (code) loadDetail(code); else renderDetailEmpty();
    }
    if (t.dataset.view === 'params') { renderParams(); loadDb(); loadSources(); }
  }));

  // ---------- 候选框与添加 ----------
  let suggestTimer = null;
  $('#idxKey').addEventListener('input', e => {
    clearTimeout(suggestTimer);
    const key = e.target.value.trim();
    suggestTimer = setTimeout(async () => {
      const j = await api('suggest', {key});
      const box = $('#suggestBox');
      if (!j.ok || !j.rows.length) { box.style.display = 'none'; return; }
      box.innerHTML = j.rows.map(x =>
        `<div data-code="${esc(x.code)}" data-name="${esc(x.name)}">${esc(x.code)} · ${esc(x.name)}</div>`).join('');
      box.style.display = 'block';
    }, 180);
  });
  $('#suggestBox').addEventListener('click', e => {
    const d = e.target.closest('[data-code]'); if (!d) return;
    $('#idxKey').value = d.dataset.code + ' ' + d.dataset.name;
    $('#idxKey').dataset.code = d.dataset.code;
    $('#idxKey').dataset.name = d.dataset.name;
    $('#suggestBox').style.display = 'none';
  });
  document.addEventListener('click', e => { if (!e.target.closest('.rel')) $('#suggestBox').style.display = 'none'; });

  $('#addIdx').addEventListener('click', async () => {
    const inp = $('#idxKey');
    let code = inp.dataset.code || inp.value.trim().split(/\s+/)[0];
    let name = inp.dataset.name || inp.value.trim().replace(/^\S+\s*/, '');
    if (!code) { $('#addMsg').textContent = '请输入指数代码或名称'; return; }
    $('#addMsg').textContent = '添加并抓取中…';
    const j = await api('index_add', {code, name});
    if (!j.ok) { $('#addMsg').textContent = '添加失败：' + j.error; return; }
    $('#addMsg').textContent = `已添加 ${j.name}（${j.code}），抓取 ${j.fetch} ${j.count} 条，最新 ${j.latest || '—'}`;
    inp.value = ''; inp.dataset.code = ''; inp.dataset.name = '';
    await loadIndices();
  });

  $('#loadDefaults').addEventListener('click', async () => {
    $('#addMsg').textContent = '正在载入默认 10 只红利指数…';
    const j = await api('load_defaults', {});
    if (!j.ok) { $('#addMsg').textContent = '载入失败：' + (j.error || '未知错误'); return; }
    if (j.payload) applyPayload(j.payload);
    $('#addMsg').textContent = `已加入 ${(j.added || []).length} 只指数，正在抓取历史K线…`;
    runFetch('kline_fetch', '默认清单历史K线抓取', {force: false});
  });

  // ---------- 抓取 ----------
  function runFetch(action, label, body) {
    $('#fetchStatus').textContent = label + '…';
    $('#fetchProgress').innerHTML = '';
    stream(action, body, f => {
      if (f.type === 'start') $('#fetchProgress').innerHTML = `<div class="hint">共 ${f.total} 只</div>`;
      else if (f.type === 'error') $('#fetchProgress').innerHTML += `<div style="color:#dc2626">错误：${esc(f.error || '未知错误')}</div>`;
      else if (f.type === 'progress') {
        const c = f.status === 'ok' ? '#16a34a' : '#dc2626';
        const extra = f.value != null ? num(f.value) + (f.note ? ' · ' + esc(f.note) : '') : (f.latest ? '最新 ' + esc(f.latest) : '');
        $('#fetchProgress').innerHTML += `<div style="color:${c}">[${f.i}/${f.total}] ${esc(f.code)} · ${f.status} ${f.count != null ? f.count + ' 条' : ''} ${extra} ${esc(f.source || '')}</div>`;
        $('#fetchProgress').scrollTop = $('#fetchProgress').scrollHeight;
        if (f.i % 3 === 0 || f.i === f.total) loadIndicesFast();  // 分批刷新，避免频繁触发实时价请求
      } else if (f.type === 'done') {
        const okN = f.success != null ? f.success : 0, totN = f.total != null ? f.total : 0;
        $('#fetchStatus').textContent = f.ok === false
          ? `${label}失败：${f.error || '后端异常'}`
          : `${label}完成：成功 ${okN}/${totN}`;
        if (f.payload) applyPayload(f.payload);
      }
    }).catch(e => { $('#fetchStatus').textContent = label + '中断：' + e.message; });
  }
  $('#fetchKline').addEventListener('click', () => runFetch('kline_fetch', '历史K线增量抓取', {force: false}));
  $('#forceKline').addEventListener('click', () => runFetch('kline_fetch', '历史K线全量重抓', {force: true}));
  $('#refreshQuotes').addEventListener('click', () => runFetch('refresh_quotes', '现价刷新', {}));

  // ---------- 总览渲染 ----------
  // 首屏秒开：只读本地缓存，不等待外部行情请求
  async function loadIndicesFast() {
    const j = await api('indices_list', {});
    if (j.ok) { state.indices = j.indices || []; state.params = j.params; state.phase = j.phase; }
    renderKpis(); renderOverview(); fillDetailSelect();
  }
  // 异步刷新实时价并更新表格
  async function loadIndices() {
    const j = await api('indices', {});
    if (j.ok) { state.indices = j.indices || []; state.params = j.params; state.phase = j.phase; }
    renderKpis(); renderOverview(); fillDetailSelect();
  }

  function renderKpis() {
    const list = state.indices || [];
    let buy = 0, sell = 0, ready = 0;
    list.forEach(x => {
      if ((x.triggered || []).some(s => s.startsWith('买点'))) buy++;
      if ((x.triggered || []).some(s => s.startsWith('卖点'))) sell++;
      if (x.data_ok) ready++;
    });
    $('#kpis').innerHTML = `
      <div class="kpi"><div class="lb">跟踪指数</div><div class="v">${list.length}</div><div class="s">手动添加，长期保存</div></div>
      <div class="kpi"><div class="lb">当前买点触发</div><div class="v" style="color:${buy?'#16a34a':'#1f2937'}">${buy}</div><div class="s">现价跌破周线均线</div></div>
      <div class="kpi"><div class="lb">当前卖点触发</div><div class="v" style="color:${sell?'#dc2626':'#1f2937'}">${sell}</div><div class="s">现价涨超周线+阈值</div></div>
      <div class="kpi"><div class="lb">数据就绪</div><div class="v">${ready}/${list.length}</div><div class="s">${esc(state.phase || '')}</div></div>`;
    $('#phaseHint').textContent = state.phase || '';
    $('#idxCount').textContent = list.length + ' 只';
  }

  function statusTag(ln) {
    if (!ln || ln.ma == null) return `<span class="tag warn">预热不足</span>`;
    if (ln.buy_trig) return `<span class="tag ok hit">买点达成</span>`;
    if (ln.sell_trig) return `<span class="tag err hit">卖点达成</span>`;
    return `<span class="tag">未触发</span>`;
  }

  function renderOverview() {
    const list = state.indices || [];
    const weeks = (state.params && state.params.ma_weeks) || [144, 175, 350];
    const grp = weeks.map((w, i) => `<th colspan="3" style="text-align:center;color:${COLORS[i % COLORS.length]}">${w} 周线</th>`).join('');
    const sub = weeks.map(() => `<th class="num">买点线</th><th class="num">卖点线</th><th>达成情况</th>`).join('');
    let html = `<thead><tr><th>指数</th><th class="num">现价</th>${grp}<th>行情 / 数据</th><th>操作</th></tr>
      <tr>${'<th></th><th></th>'}${sub}<th></th><th></th></tr></thead><tbody>`;
    if (!list.length) {
      html += `<tr><td colspan="${5 + weeks.length * 3}" style="text-align:center;color:#6b7280;padding:24px">暂无跟踪指数，请在上方输入代码或名称添加，或一键载入默认 10 只红利指数</td></tr>`;
    }
    list.forEach(x => {
      const cls = (x.triggered || []).some(s => s.startsWith('卖点')) ? 'hit-sell'
                : ((x.triggered || []).some(s => s.startsWith('买点')) ? 'hit-buy' : '');
      const pinfo = x.price_info || {};
      const cells = weeks.map((w, i) => {
        const ln = (x.lines || []).find(z => z.win === w);
        const buyTip = ln && ln.buy_trig ? '<span class="tag ok">已达成</span>' : dpct(ln && ln.dist_buy);
        const sellTip = ln && ln.sell_trig ? '<span class="tag err">已达成</span>' : dpct(ln && ln.dist_sell);
        return `<td class="num">${num(ln && ln.ma)} ${buyTip}</td><td class="num">${num(ln && ln.sell)} ${sellTip}</td><td>${statusTag(ln)}</td>`;
      }).join('');
      html += `<tr class="${cls}">
        <td><a href="javascript:void(0)" class="idx-link" data-code="${esc(x.code)}" style="font-weight:600">${esc(x.name)}</a> <span class="src">${esc(x.code)}</span>${!x.data_ok ? ' <span class="tag warn">待抓K线</span>' : ''}</td>
        <td class="num"><b>${num(x.price)}</b><br><span class="hint" style="font-size:10px">${esc(pinfo.note || '')}</span></td>
        ${cells}
        <td><a href="${esc(x.page_url)}" target="_blank" rel="noopener">行情 ↗</a>${x.official_url ? ` · <a href="${esc(x.official_url)}" target="_blank" rel="noopener">官网 ↗</a>` : ''}<br><span class="hint" style="font-size:10px">${esc(x.source || '')} · ${x.week_count || 0}周</span></td>
        <td><button class="btn sm danger del-idx" data-code="${esc(x.code)}">删除</button></td></tr>`;
    });
    html += '</tbody>';
    $('#overviewTable').innerHTML = html;
  }

  $('#overviewTable').addEventListener('click', e => {
    const link = e.target.closest('.idx-link');
    if (link) {
      state.detail = link.dataset.code;
      document.querySelector('nav .tab[data-view="detail"]').click();
      return;
    }
    const del = e.target.closest('.del-idx');
    if (del) {
      const code = del.dataset.code;
      if (!confirm('确认删除跟踪指数 ' + code + ' 及其缓存K线？')) return;
      api('index_delete', {code}).then(() => loadIndices());
    }
  });

  // ---------- 指数详情 ----------
  function fillDetailSelect() {
    const sel = $('#detailSelect');
    const cur = state.detail || sel.value;
    sel.innerHTML = (state.indices || []).map(x =>
      `<option value="${esc(x.code)}">${esc(x.name)} (${esc(x.code)})</option>`).join('');
    if (cur && (state.indices || []).some(x => x.code === cur)) sel.value = cur;
  }
  $('#detailSelect').addEventListener('change', e => loadDetail(e.target.value));
  ['chartWeeks', 'showMa', 'showLines', 'showMarkers'].forEach(id => {
    $('#' + id).addEventListener('change', () => { if (state.detail) drawChart(); });
  });

  function renderDetailEmpty() {
    $('#detailPrice').textContent = '暂无跟踪指数，请先到策略总览添加';
    $('#detailQuote').style.display = 'none'; $('#detailOfficial').style.display = 'none';
    $('#detailTable').innerHTML = ''; $('#detailExplain').textContent = '';
    $('#detailSource').textContent = ''; chartData = null; drawChart();
    renderEtf({bound: false});
  }

  async function loadDetail(code) {
    if (!code) return renderDetailEmpty();
    state.detail = code;
    const j = await api('detail', {code});
    if (!j.ok) { $('#detailPrice').textContent = j.error || '加载失败'; return; }
    state.detail = j;
    const pinfo = j.price_info || {};
    $('#detailPrice').innerHTML = `现价 <b>${num(pinfo.value)}</b> <span class="hint">${esc(pinfo.note || '')} · ${esc(pinfo.source || '')} · ${esc(j.source || '')}</span>`;
    $('#detailQuote').style.display = ''; $('#detailQuote').href = j.page_url || '#';
    $('#detailOfficial').style.display = j.official_url ? '' : 'none';
    if (j.official_url) $('#detailOfficial').href = j.official_url;
    $('#detailSource').textContent = `共 ${j.weekly.length} 周 / ${j.day_count} 个交易日，${j.markers.length} 个历史触发标注`;
    $('#detailTrig').textContent = j.triggered.length ? j.triggered.join(' · ') : '当前无触发';
    const weeks = (j.params && j.params.ma_weeks) || [];
    let html = `<thead><tr><th>均线周期</th><th class="num">均线值</th><th class="num">买点线</th><th class="num">卖点线</th><th class="num">距买点</th><th class="num">距卖点</th><th>达成情况</th></tr></thead><tbody>`;
    (j.lines || []).forEach((ln, i) => {
      html += `<tr class="${ln.sell_trig ? 'hit-sell' : (ln.buy_trig ? 'hit-buy' : '')}">
        <td><span style="color:${COLORS[i % COLORS.length]};font-weight:700">●</span> ${ln.win} 周线 <span class="hint">卖点 +${(ln.sell_up * 100).toFixed(1)}%</span></td>
        <td class="num">${num(ln.ma)}</td>
        <td class="num">${num(ln.ma)} ${ln.buy_trig ? '<span class="tag ok">已达成</span>' : dpct(ln.dist_buy)}</td>
        <td class="num">${num(ln.sell)} ${ln.sell_trig ? '<span class="tag err">已达成</span>' : dpct(ln.dist_sell)}</td>
        <td class="num">${ln.dist_buy == null ? '—' : pct(ln.dist_buy)}</td>
        <td class="num">${ln.dist_sell == null ? '—' : pct(ln.dist_sell)}</td>
        <td>${statusTag(ln)}</td></tr>`;
    });
    html += '</tbody>';
    $('#detailTable').innerHTML = html;
    $('#detailExplain').textContent = j.explain || '';
    renderEtf(j.etf || {bound: false});
    chartData = j;
    drawChart();
  }

  // ---------- 跟踪 ETF 股息率（价格图表上方） ----------
  const ETF_QUICK = [
    ['510880', '红利ETF华泰柏瑞'], ['515080', '中证红利ETF招商'],
    ['512890', '红利低波ETF华泰柏瑞'], ['515180', '红利ETF易方达'],
    ['159905', '红利ETF工银'], ['515450', '红利低波50ETF']
  ];
  const isoDate = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const yearsAgo = n => { const d = new Date(); d.setFullYear(d.getFullYear() - n); return isoDate(d); };

  async function saveEtf(code, name) {
    const idx = $('#detailSelect').value;
    if (!idx) return;
    $('#etfMsg').textContent = '正在抓取分红并计算…';
    const j = await api('etf_set', {index_code: idx, etf_code: code, etf_name: name || ''});
    if (!j.ok) { $('#etfMsg').textContent = '设置失败：' + (j.error || '未知错误'); return; }
    $('#etfMsg').textContent = '';
    $('#etfForm').style.display = 'none';
    renderEtf(j);
  }

  function renderEtf(etf) {
    const body = $('#etfBody');
    const bound = !!(etf && etf.bound);
    $('#etfClearBtn').style.display = bound ? '' : 'none';
    $('#etfRefreshBtn').style.display = bound ? '' : 'none';
    $('#etfBadge').textContent = bound ? `${etf.etf_code} · ${etf.etf_name || ''}` : '未设置';
    if (!bound) {
      $('#etfForm').style.display = 'none';
      body.innerHTML = '<div class="hint">尚未绑定跟踪 ETF。点击右上角「设置跟踪 ETF 代码」，或快捷选择：</div>'
        + '<div class="addrow" style="margin-top:6px">'
        + ETF_QUICK.map(([c, n]) => `<button class="etf-quick" data-etf="${c}" title="${esc(n)}">${c} ${esc(n)}</button>`).join('')
        + '</div>';
      body.querySelectorAll('.etf-quick').forEach(b =>
        b.addEventListener('click', () => saveEtf(b.dataset.etf, '')));
      return;
    }
    const q = etf.quote || {}, y = etf.yield || {};
    if (etf.error || y.error) {
      body.innerHTML = `<div class="hint" style="color:var(--red)">计算失败：${esc(etf.error || y.error)}</div>`;
      return;
    }
    body.innerHTML = `
      <div class="etf-kpis">
        <div class="etf-kpi"><div class="lb">近1年股息率（近12个月）</div>
          <div class="v">${num(y.yield_1y, 2)}%</div>
          <div class="s">近12个月分红 <b>${num(y.sum_1y, 4)}</b> 元/份（${y.count_1y} 次，${esc(y.cutoff_1y)} 起） ÷ 现价 ${num(q.price, 3)}</div></div>
        <div class="etf-kpi"><div class="lb">近N年平均股息率（${esc(y.avg_start)} ~ ${esc(y.avg_end)}）</div>
          <div class="v">${num(y.yield_avg, 2)}%</div>
          <div class="s">区间总分红 ${num(y.sum_avg, 4)} 元 ÷ ${num(y.avg_months, 1)} 月 × 12 = 年均 ${num(y.annual_avg, 4)} 元 ÷ 现价</div></div>
        <div class="etf-kpi"><div class="lb">今年已分红金额（${new Date().getFullYear()} 年）</div>
          <div class="v neutral">${num(y.ytd_amount, 4)} <span style="font-size:12px">元/份</span></div>
          <div class="s">${y.count_ytd} 次 · 对应股息率 <b style="color:var(--red)">${num(y.yield_ytd, 2)}%</b></div></div>
        <div class="etf-kpi"><div class="lb">ETF 现价</div>
          <div class="v neutral">${num(q.price, 3)}</div>
          <div class="s">${esc(etf.etf_name)} (${esc(etf.etf_code)}) · ${esc(q.source || '')} ${esc(q.time || '')}</div></div>
      </div>
      <div class="etf-range">
        <span class="hint">平均股息率时间段：</span>
        <input type="date" id="etfStart" value="${esc(y.avg_start)}">
        <span>~</span>
        <input type="date" id="etfEnd" value="${esc(y.avg_end)}">
        <button class="btn sm" id="etfApplyRange">重新计算</button>
        <span class="hint">快捷：</span>
        <button class="etf-quick" data-y="1">近1年</button>
        <button class="etf-quick" data-y="3">近3年</button>
        <button class="etf-quick" data-y="5">近5年</button>
        <button class="etf-quick" data-y="all">全部</button>
        <span class="hint">${esc(etf.dividend_note || '')} · 共 ${y.dividend_count || 0} 次分红</span>
      </div>
      <details class="etf-detail"><summary>查看历史分红明细（${(y.records || []).length} 次，每10份派现金）</summary>
        <table class="etf-table"><thead><tr><th>年份</th><th>权益登记日</th><th>除息日</th><th class="num">每10份派现金</th><th>分红发放日</th></tr></thead><tbody>
        ${(y.records || []).map(r => `<tr><td>${r.year}年</td><td>${esc(r.record_date || '')}</td><td>${esc(r.ex_date || '')}</td><td class="num">${num(r.per10_cash, 4)} 元</td><td>${esc(r.pay_date || '')}</td></tr>`).join('')}
        </tbody></table>
      </details>`;
    const applyRange = (s, e) => api('etf_range', {index_code: $('#detailSelect').value, start: s, end: e})
      .then(j => { if (j.ok) renderEtf(j); else alert(j.error || '时间段设置失败'); });
    $('#etfApplyRange').addEventListener('click', () =>
      applyRange($('#etfStart').value, $('#etfEnd').value));
    body.querySelectorAll('.etf-quick[data-y]').forEach(b =>
      b.addEventListener('click', () => {
        const v = b.dataset.y;
        const s = v === 'all' ? '2000-01-01' : yearsAgo(Number(v));
        $('#etfStart').value = s; $('#etfEnd').value = isoDate(new Date());
        applyRange(s, isoDate(new Date()));
      }));
  }

  $('#etfSetBtn').addEventListener('click', () => {
    $('#etfForm').style.display = '';
    $('#etfCode').value = ''; $('#etfName').value = ''; $('#etfMsg').textContent = '';
    $('#etfCode').focus();
  });
  $('#etfCancel').addEventListener('click', () => { $('#etfForm').style.display = 'none'; });
  $('#etfSave').addEventListener('click', () => {
    const c = $('#etfCode').value.trim();
    if (!/^\d{6}$/.test(c)) { $('#etfMsg').textContent = '请输入 6 位 ETF 代码'; return; }
    saveEtf(c, $('#etfName').value.trim());
  });
  $('#etfCode').addEventListener('keydown', e => { if (e.key === 'Enter') $('#etfSave').click(); });
  $('#etfClearBtn').addEventListener('click', async () => {
    if (!confirm('确认解除当前指数绑定的跟踪 ETF？')) return;
    const j = await api('etf_clear', {index_code: $('#detailSelect').value});
    if (j.ok) renderEtf({bound: false});
  });
  $('#etfRefreshBtn').addEventListener('click', async () => {
    const btn = $('#etfRefreshBtn'); btn.disabled = true;
    const j = await api('etf_refresh', {index_code: $('#detailSelect').value});
    btn.disabled = false;
    if (j.ok) renderEtf(j); else alert(j.error || '重抓分红失败');
  });

  function drawChart() {
    const canvas = $('#chart');
    if (!canvas || !chartData) return;
    const all = chartData.weekly || [];
    const limit = Number($('#chartWeeks').value) || 120;
    const rows = all.slice(-limit);
    const n = rows.length;
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth || 900, H = canvas.clientHeight || 420;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!n) { ctx.fillStyle = '#6b7280'; ctx.font = '13px sans-serif'; ctx.fillText('暂无K线数据，请先抓取历史K线', 30, 40); return; }
    const weeks = (chartData.params && chartData.params.ma_weeks) || [];
    const showMa = $('#showMa').checked, showLines = $('#showLines').checked, showMarkers = $('#showMarkers').checked;
    const L = 66, R = 78, T = 22, B = 32;
    const pw = W - L - R, ph = H - T - B;
    let vals = rows.map(r => r.close);
    rows.forEach(r => weeks.forEach(w => {
      if (showMa && r['ma_' + w] != null) vals.push(r['ma_' + w]);
      if (showLines && r['sell_' + w] != null) vals.push(r['sell_' + w]);
    }));
    let ymin = Math.min.apply(null, vals), ymax = Math.max.apply(null, vals);
    const pad = (ymax - ymin) * 0.08 || ymax * 0.02 || 1;
    ymin -= pad; ymax += pad;
    const X = i => L + (n === 1 ? pw / 2 : i * pw / (n - 1));
    const Y = v => T + ph - (v - ymin) / (ymax - ymin) * ph;
    // 网格与刻度
    ctx.strokeStyle = '#eef2f7'; ctx.lineWidth = 1; ctx.fillStyle = '#6b7280'; ctx.font = '10px sans-serif';
    for (let k = 0; k <= 5; k++) {
      const v = ymin + (ymax - ymin) * k / 5, y = Y(v);
      ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(W - R, y); ctx.stroke();
      ctx.fillText(v.toFixed(0), 8, y + 3);
    }
    const step = Math.max(1, Math.floor(n / 7));
    for (let i = 0; i < n; i += step) {
      const d = String(rows[i].date);
      ctx.fillText(d.slice(2, 4) + '-' + d.slice(4, 6), X(i) - 14, H - 10);
    }
    // 各档均线划线
    if (showMa) weeks.forEach((w, i) => {
      ctx.strokeStyle = COLORS[i % COLORS.length]; ctx.lineWidth = 1.4; ctx.setLineDash([]);
      ctx.beginPath(); let started = false;
      rows.forEach((r, idx) => {
        const v = r['ma_' + w];
        if (v == null) return;
        if (!started) { ctx.moveTo(X(idx), Y(v)); started = true; } else ctx.lineTo(X(idx), Y(v));
      });
      ctx.stroke();
    });
    // 各档历史卖点线（按每周对应均线×(1+阈值)逐周计算，体现历史价格与历史卖点的距离）
    if (showLines) weeks.forEach((w, i) => {
      const col = COLORS[i % COLORS.length];
      ctx.strokeStyle = col; ctx.globalAlpha = .75; ctx.lineWidth = 1.2; ctx.setLineDash([5, 4]);
      ctx.beginPath(); let started = false, lastV = null;
      rows.forEach((r, idx) => {
        const v = r['sell_' + w];
        if (v == null) return;
        if (!started) { ctx.moveTo(X(idx), Y(v)); started = true; } else ctx.lineTo(X(idx), Y(v));
        lastV = v;
      });
      ctx.stroke();
      ctx.globalAlpha = 1; ctx.setLineDash([]);
      if (lastV != null) {
        ctx.fillStyle = col; ctx.font = '10px sans-serif';
        ctx.fillText(w + 'w卖 ' + lastV.toFixed(0), W - R + 4, Y(lastV) + 3);
      }
    });
    // 收盘走势
    ctx.strokeStyle = '#111827'; ctx.lineWidth = 2; ctx.setLineDash([]);
    ctx.beginPath();
    rows.forEach((r, i) => i ? ctx.lineTo(X(i), Y(r.close)) : ctx.moveTo(X(i), Y(r.close)));
    ctx.stroke();
    // 历史买卖点标注
    if (showMarkers) {
      const byDate = {};
      (chartData.markers || []).forEach(m => { byDate[m.date] = byDate[m.date] || []; byDate[m.date].push(m); });
      rows.forEach((r, i) => {
        const ms = byDate[r.date] || [];
        ms.forEach(m => {
          const x = X(i), y = Y(r.close), up = m.type === 'buy';
          ctx.fillStyle = up ? '#16a34a' : '#dc2626';
          ctx.beginPath();
          if (up) { ctx.moveTo(x, y + 6); ctx.lineTo(x - 4, y + 13); ctx.lineTo(x + 4, y + 13); }
          else { ctx.moveTo(x, y - 6); ctx.lineTo(x - 4, y - 13); ctx.lineTo(x + 4, y - 13); }
          ctx.closePath(); ctx.fill();
        });
      });
    }
    // 图例
    let legend = `<span><i style="background:#111827"></i>指数收盘</span>`;
    weeks.forEach((w, i) => {
      const c = COLORS[i % COLORS.length];
      legend += `<span><i style="background:${c}"></i>${w}周均线（实线＝买点线）</span>`;
      legend += `<span style="color:${c}"><i style="background:repeating-linear-gradient(90deg,${c} 0 4px,transparent 4px 7px)"></i>${w}周历史卖点线</span>`;
    });
    legend += `<span style="color:#16a34a">▲ 买点触发</span><span style="color:#dc2626">▼ 卖点触发</span>`;
    $('#legend').innerHTML = legend;
    // 悬停提示
    canvas.onmousemove = e => {
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      let idx = Math.round((mx - L) / (pw / Math.max(1, n - 1)));
      idx = Math.max(0, Math.min(n - 1, idx));
      const r = rows[idx];
      let html = `${r.date}　收盘 ${num(r.close)}`;
      weeks.forEach(w => {
        if (r['ma_' + w] != null) html += `<br>${w}周均线/买点 ${num(r['ma_' + w])}`;
        if (r['sell_' + w] != null) html += `<br>${w}周历史卖点 ${num(r['sell_' + w])}`;
      });
      const tip = $('#tooltip');
      tip.innerHTML = html; tip.style.display = 'block';
      tip.style.left = Math.min(W - tip.offsetWidth - 8, Math.max(8, X(idx) + 10)) + 'px';
      tip.style.top = Math.max(8, Y(r.close) - tip.offsetHeight - 8) + 'px';
    };
    canvas.onmouseleave = () => { $('#tooltip').style.display = 'none'; };
  }
  window.addEventListener('resize', () => { if (chartData) drawChart(); });

  // ---------- 参数调整 ----------
  async function loadParams() {
    const j = await api('params_get', {});
    if (j.ok && j.params) { state.params = j.params; renderParams(); }
  }
  function renderParams() {
    const p = state.params || {ma_weeks: [144, 175, 350], sell_ups: [0.125, 0.15, 0.30],
                               use_realtime: true, max_dev: 0.15, chart_weeks: 120};
    $('#paramRows').innerHTML = p.ma_weeks.map((w, i) => `
      <div class="paramrow">
        <span class="hint">第 ${i + 1} 档</span>
        <span style="color:${COLORS[i % COLORS.length]};font-weight:700">●</span>
        <span class="hint">均线周期</span><input type="number" class="p-win" min="2" max="1000" value="${w}">
        <span class="hint">周，卖点阈值 +</span><input type="number" class="p-up" min="0" max="200" step="0.1" value="${(p.sell_ups[i] * 100).toFixed(1)}">
        <span class="hint">%</span>
        <button class="btn sm danger p-del" ${p.ma_weeks.length <= 1 ? 'disabled' : ''}>删除</button>
      </div>`).join('');
    $('#optRealtime').checked = !!p.use_realtime;
    $('#optMaxDev').value = (p.max_dev * 100).toFixed(0);
    $('#optChartWeeks').value = p.chart_weeks || 120;
  }
  $('#addTier').addEventListener('click', () => {
    const rows = document.querySelectorAll('#paramRows .paramrow');
    if (rows.length >= 5) { $('#paramMsg').textContent = '最多 5 档'; return; }
    const lastWin = Number(rows[rows.length - 1].querySelector('.p-win').value) || 100;
    const div = document.createElement('div');
    div.className = 'paramrow';
    div.innerHTML = `<span class="hint">第 ${rows.length + 1} 档</span><span style="color:${COLORS[rows.length % COLORS.length]};font-weight:700">●</span>
      <span class="hint">均线周期</span><input type="number" class="p-win" min="2" max="1000" value="${lastWin + 50}">
      <span class="hint">周，卖点阈值 +</span><input type="number" class="p-up" min="0" max="200" step="0.1" value="20">
      <span class="hint">%</span><button class="btn sm danger p-del">删除</button>`;
    $('#paramRows').appendChild(div);
    bindDel();
  });
  function bindDel() {
    document.querySelectorAll('.p-del').forEach(b => b.onclick = () => {
      if (document.querySelectorAll('#paramRows .paramrow').length <= 1) return;
      b.closest('.paramrow').remove();
    });
  }
  bindDel();

  $('#saveParams').addEventListener('click', async () => {
    const ma_weeks = [], sell_ups = [];
    document.querySelectorAll('#paramRows .paramrow').forEach(r => {
      const w = Number(r.querySelector('.p-win').value);
      const u = Number(r.querySelector('.p-up').value);
      if (w > 0) { ma_weeks.push(w); sell_ups.push(u / 100); }
    });
    if (!ma_weeks.length) { $('#paramMsg').textContent = '至少保留一档均线'; return; }
    const params = {
      ma_weeks, sell_ups,
      use_realtime: $('#optRealtime').checked,
      max_dev: (Number($('#optMaxDev').value) || 15) / 100,
      chart_weeks: Number($('#optChartWeeks').value) || 120
    };
    const j = await api('params_update', {params});
    if (j.ok) {
      state.params = j.params;
      applyPayload(j.payload);
      $('#chartWeeks').value = String(params.chart_weeks);
      $('#paramMsg').textContent = '参数已保存并按新参数重算';
    } else $('#paramMsg').textContent = '保存失败：' + (j.error || '未知错误');
  });

  async function loadDb() {
    const j = await api('db_stats', {});
    if (!j.ok) return;
    state.stats = j.stats || {};
    $('#dbStats').innerHTML = Object.keys(state.stats).map(t =>
      `<span class="tag">${esc(t)}：${state.stats[t]} 条</span>`).join('');
  }
  $('#refreshDb').addEventListener('click', loadDb);
  $('#cleanKline').addEventListener('click', async () => {
    if (!confirm('确认清理全部历史K线缓存？跟踪清单与参数将保留，重新抓取即可恢复。')) return;
    const j = await api('db_clean', {tables: ['dts_kline']});
    if (j.ok) { alert(Object.values(j.result).join('；')); await loadDb(); await loadIndices(); }
  });

  async function loadSources() {
    const j = await api('source_info', {});
    if (!j.ok) return;
    $('#sourcePhase').textContent = j.phase || '';
    $('#sourceTable').innerHTML = `<thead><tr><th>用途</th><th>接口</th><th>说明</th></tr></thead><tbody>` +
      (j.sources || []).map(s => `<tr><td>${esc(s[0])}</td><td>${esc(s[1])}</td><td>${esc(s[2])}</td></tr>`).join('') + '</tbody>';
  }

  // ---------- 侧栏策略列表 ----------
  async function loadStrategies() {
    try {
      const j = await (await fetch('/api/strategies')).json();
      const list = j.strategies || [];
      $('#strategyList').innerHTML = list.map(s => {
        const active = s.id === 'dividend_tech_signal';
        const dir = s._dir || s.id;
        const href = s._layout === 'folder' ? '/strategy/' + encodeURIComponent(dir) + '/index.html' : '/';
        return `<div class="strat ${active ? 'active' : ''}" data-href="${href}" title="${esc(s.name || '')}">` +
          `<div class="ic">${esc(s.icon || '策')}</div><div class="txt">` +
          `<div class="nm">${esc(s.name || s.id)}</div><div class="ds">${esc(s.desc || '')}</div></div>` +
          `<span class="tag ${active ? 'on' : ''}">${active ? '当前' : '切换'}</span></div>`;
      }).join('');
    } catch (e) {}
  }
  $('#strategyList').addEventListener('click', e => {
    const d = e.target.closest('[data-href]'); if (!d) return;
    if (d.dataset.href === location.pathname) return;
    location.href = d.dataset.href;
  });
  $('#collapseBtn').addEventListener('click', () => {
    const Aside = $('#sidebar');
    Aside.classList.toggle('collapsed');
    $('#collapseBtn').textContent = Aside.classList.contains('collapsed') ? '»' : '«';
  });

  // ---------- 启动 ----------
  loadStrategies();
  loadParams();
  loadIndicesFast().then(() => loadIndices());  // 先秒出清单，再静默刷新实时价
})();
