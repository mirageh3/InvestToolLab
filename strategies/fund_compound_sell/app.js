/* 基金复式卖出策略 - 前端逻辑 */
(function () {
  const BASE = '/api/strategy/fund_compound_sell';
  const STREAM = BASE + '/stream/';
  let state = { funds: [], sells: [], stats: {}, global: {r0:0.10,step:0.02,nmax:5,sell_ratio:'1/3'} };

  const $ = s => document.querySelector(s);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const pct = v => v == null ? '—' : (v * 100).toFixed(2) + '%';
  const num = v => v == null ? '—' : Number(v).toFixed(4);
  // 涨跌幅：涨红跌绿（A股习惯）
  const chg = v => v == null ? '' :
    `<span style="color:${v>0?'#dc2626':(v<0?'#16a34a':'#6b7280')}">(${v>0?'+':''}${(v*100).toFixed(2)}%)</span>`;

  async function api(action, body, method) {
    const isGet = (method || 'POST') === 'GET';
    // 加时间戳 + no-store，避免浏览器缓存 GET 导致抓取后仍显示旧数据
    const url = BASE + '/' + action + (isGet ? (action.includes('?') ? '&' : '?') + '_t=' + Date.now() : '');
    const r = await fetch(url, {
      method: method || 'POST',
      cache: 'no-store',
      headers: {'Content-Type':'application/json', 'Cache-Control':'no-cache'},
      body: isGet ? undefined : JSON.stringify(body || {})
    });
    return r.json();
  }

  async function stream(action, body, onFrame) {
    const r = await fetch(STREAM + action, {
      method:'POST', cache:'no-store', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body||{})
    });
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '';
    let doneSeen = false;
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream:true});
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 2);
        if (line.startsWith('data: ')) {
          try {
            const obj = JSON.parse(line.slice(6));
            onFrame(obj);
            // 收到 done 帧即刻返回，不等待 SSE 连接关闭（弱网下连接可能挂住）
            if (obj.type === 'done') { doneSeen = true; break; }
          } catch (e) {}
        }
      }
      if (doneSeen) break;
    }
  }

  // ---------- 页签 ----------
  document.querySelectorAll('nav .tab').forEach(t => t.addEventListener('click', () => {
    document.querySelectorAll('nav .tab').forEach(x => x.classList.toggle('active', x === t));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + t.dataset.view));
    if (t.dataset.view === 'funds') { loadFunds(); loadSells(); loadDb(); }
    if (t.dataset.view === 'params') loadParams();
  }));

  // ---------- 候选框 ----------
  let suggestTimer = null;
  $('#fundKey').addEventListener('input', e => {
    clearTimeout(suggestTimer);
    const key = e.target.value.trim();
    if (!key) { $('#suggestBox').style.display = 'none'; return; }
    suggestTimer = setTimeout(async () => {
      const j = await api('suggest', {key});
      const box = $('#suggestBox');
      if (!j.ok || !j.rows.length) { box.style.display = 'none'; return; }
      box.innerHTML = j.rows.map(x =>
        `<div data-code="${esc(x.code)}" data-name="${esc(x.name)}">${esc(x.code)} · ${esc(x.name)} <span class="tag">${esc(x.type)}</span></div>`).join('');
      box.style.display = 'block';
    }, 280);
  });
  $('#suggestBox').addEventListener('click', e => {
    const d = e.target.closest('[data-code]'); if (!d) return;
    $('#fundKey').value = d.dataset.code + ' ' + d.dataset.name;
    $('#fundKey').dataset.code = d.dataset.code;
    $('#fundKey').dataset.name = d.dataset.name;
    $('#suggestBox').style.display = 'none';
  });
  document.addEventListener('click', e => { if (!e.target.closest('.rel')) $('#suggestBox').style.display = 'none'; });

  $('#addFund').addEventListener('click', async () => {
    const inp = $('#fundKey');
    let code = inp.dataset.code || inp.value.trim().split(/\s+/)[0];
    let name = inp.dataset.name || inp.value.trim().replace(/^\S+\s*/, '');
    if (!code) { alert('请先输入并选择基金'); return; }
    const j = await api('fund_add', {code, name});
    if (!j.ok) { alert('添加失败：' + j.error); return; }
    inp.value = ''; inp.dataset.code = ''; inp.dataset.name = '';
    await refreshAll();
  });

  // ---------- 数据抓取 ----------
  $('#fetchNav').addEventListener('click', async () => {
    $('#fetchStatus').textContent = '抓取历史净值中…'; $('#fetchProgress').innerHTML = '';
    try {
      await stream('nav_fetch', {}, o => {
        if (o.type === 'start') $('#fetchProgress').innerHTML = `<div class="hint">共 ${o.total} 只，${o.days} 日</div>`;
        else if (o.type === 'error') {
          $('#fetchProgress').innerHTML += `<div style="color:#dc2626">错误：${esc(o.error || '未知错误')}</div>`;
          $('#fetchProgress').scrollTop = $('#fetchProgress').scrollHeight;
        }
        else if (o.type === 'progress') {
          const c = o.status === 'ok' ? '#16a34a' : (o.status === 'cached' ? '#6b7280' : '#dc2626');
          $('#fetchProgress').innerHTML += `<div style="color:${c}">[${o.i}/${o.total}] ${esc(o.code)} · ${o.status} ${o.count||''} 条 ${o.source||''}${o.latest ? ' · 最新净值 '+esc(o.latest) : ''}</div>`;
          $('#fetchProgress').scrollTop = $('#fetchProgress').scrollHeight;
        } else if (o.type === 'done') {
          const okN = o.success != null ? o.success : 0, totN = o.total != null ? o.total : 0;
          $('#fetchStatus').textContent = o.ok === false
            ? `净值抓取失败：${o.error || '后端异常，请查看主程序错误日志'}`
            : `净值完成：成功 ${okN}/${totN}`;
          if (o.funds) { state.funds = o.funds; renderKpis(); renderFundTable(); }
          refreshAll();  // 同时兜底刷新
        }
      });
    } catch (e) {
      $('#fetchStatus').textContent = '抓取中断：' + e.message;
      await refreshAll();
    }
  });
  $('#fetchEst').addEventListener('click', async () => {
    $('#fetchStatus').textContent = '抓取日内估值中…'; $('#fetchProgress').innerHTML = '';
    try {
      await stream('estimate_fetch', {}, o => {
        if (o.type === 'start') $('#fetchProgress').innerHTML = `<div class="hint">共 ${o.total} 只</div>`;
        else if (o.type === 'error') {
          $('#fetchProgress').innerHTML += `<div style="color:#dc2626">错误：${esc(o.error || '未知错误')}</div>`;
          $('#fetchProgress').scrollTop = $('#fetchProgress').scrollHeight;
        }
        else if (o.type === 'progress') {
          const c = o.status === 'ok' ? '#16a34a' : '#d97706';
          $('#fetchProgress').innerHTML += `<div style="color:${c}">[${o.i}/${o.total}] ${esc(o.code)} · ${o.status} ${o.value!=null?num(o.value):''} ${o.source||''}</div>`;
          $('#fetchProgress').scrollTop = $('#fetchProgress').scrollHeight;
        } else if (o.type === 'done') {
          const okN = o.success != null ? o.success : 0, totN = o.total != null ? o.total : 0;
          $('#fetchStatus').textContent = o.ok === false
            ? `估值抓取失败：${o.error || '后端异常，请查看主程序错误日志'}`
            : `估值完成：成功 ${okN}/${totN}`;
          if (o.funds) { state.funds = o.funds; renderKpis(); renderFundTable(); }
          refreshAll();  // 同时兜底刷新
        }
      });
    } catch (e) {
      $('#fetchStatus').textContent = '抓取中断：' + e.message;
      await refreshAll();
    }
  });

  // ---------- 主表 ----------
  async function loadFunds() {
    const j = await api('funds', {}, 'GET');
    state.funds = j.ok ? j.rows : [];
    renderKpis(); renderFundTable();
  }
  function renderKpis() {
    const f = state.funds;
    const sig = f.filter(x => x.signal_intraday || x.signal_after).length;
    const cleared = f.filter(x => x.cleared).length;
    const estOk = f.filter(x => x.estimate_updated).length;
    const navOk = f.filter(x => x.nav_updated).length;
    const k = [
      ['基金总数', f.length, '只'], ['卖出信号', sig, '只 · 需手动卖出'],
      ['已清仓', cleared, '只 · 停止计算'], ['日内估值可用', estOk, '只'], ['当日净值已更新', navOk, '只']
    ];
    $('#kpis').innerHTML = k.map(x => `<div class="kpi"><div class="lb">${x[0]}</div><div class="v">${x[1]}</div><div class="s">${x[2]}</div></div>`).join('');
    $('#signalCount').textContent = sig + ' 只触发';
    $('#fundCount').textContent = '共 ' + f.length + ' 只';
  }
  function renderFundTable() {
    const q = ($('#fundSearch').value || '').trim().toLowerCase();
    const rows = state.funds.filter(r => !q || (r.code + r.name).toLowerCase().includes(q));
    let h = '<thead><tr><th>代码</th><th>名称</th><th>档位</th><th class="num">本档阈值</th>' +
      '<th class="num">最新净值</th><th class="num">日内估值</th><th class="num">盘后回撤</th><th class="num">日内回撤</th>' +
      '<th>来源</th><th>信号</th><th>状态</th><th>操作</th></tr></thead><tbody>';
    rows.forEach(r => {
      const hit = r.signal_intraday || r.signal_after;
      // 盘后回撤：用最近交易日净值算，非当日则蓝字备注实际日期
      const ddA = r.dd_after == null ? '<span class="tag warn">无净值数据</span>' :
        pct(r.dd_after) + (r.nav_fallback ? `<br><span style="color:#2563eb;font-size:11px">(${esc(r.used_nav_date||'')} 净值)</span>` : '');
      const ddI = r.dd_intraday == null ? '<span class="tag warn">估值未更新</span>' :
        pct(r.dd_intraday) + (r.est_fallback ? `<br><span style="color:#2563eb;font-size:11px">(${esc(r.used_est_date||'')} 估值)</span>` : '');
      const navVal = r.nav_series && r.nav_series[0] ? r.nav_series[0][1] : null;
      const navCell = num(navVal) + ' ' + chg(r.nav_change);
      const estCell = num(r.estimate) + ' ' + chg(r.estimate_change);
      const sig = [r.signal_intraday ? '<span class="tag err">日内触发</span>' : '', r.signal_after ? '<span class="tag err">盘后触发</span>' : ''].filter(Boolean).join(' ') || '—';
      const src = `${r.nav_source?`<span class="src">${esc(r.nav_source)}</span>`:''}${r.estimate_source?`<span class="src">${esc(r.estimate_source)}</span>`:''}`;
      const links = [
        r.nav_page ? `<a href="${esc(r.nav_page)}" target="_blank" rel="noopener">净值页</a>` : '',
        r.estimate_page ? `<a href="${esc(r.estimate_page)}" target="_blank" rel="noopener">估值页</a>` : ''
      ].filter(Boolean).join(' · ');
      const ops = `<button class="btn sm primary" data-act="sell" data-code="${r.code}">卖出</button> ` +
        `<button class="btn sm" data-act="clear" data-code="${r.code}">${r.cleared?'取消清仓':'已清仓'}</button> ` +
        `<button class="btn sm" data-act="trace" data-code="${r.code}">溯源</button> ` +
        `<button class="btn sm danger" data-act="del" data-code="${r.code}">删除持仓</button>`;
      h += `<tr class="${hit?'hit':''}"><td><b>${esc(r.code)}</b></td><td>${esc(r.name)}</td>` +
        `<td>${r.tier}/${r.nmax}</td><td class="num">${pct(r.threshold)}</td>` +
        `<td class="num">${navCell}</td>` +
        `<td class="num">${estCell}</td><td class="num">${ddA}</td><td class="num">${ddI}</td>` +
        `<td>${src}<br>${links}</td><td>${sig}</td><td>${r.cleared?'<span class="tag">已清仓</span>':''}</td><td>${ops}</td></tr>`;
    });
    if (!rows.length) h += '<tr><td colspan="12" class="hint" style="padding:18px">暂无基金，请在上方添加。</td></tr>';
    $('#fundTable').innerHTML = h + '</tbody>';
  }
  $('#fundSearch').addEventListener('input', renderFundTable);

  // ---------- 卖出记录 ----------
  async function loadSells() {
    const j = await api('sell_list', {}, 'GET');
    state.sells = j.ok ? j.rows : [];
    $('#sellCount').textContent = '共 ' + state.sells.length + ' 条';
    let h = '<thead><tr><th>日期</th><th>代码</th><th>档位</th><th class="num">比例</th><th class="num">净值</th><th>触发</th><th>备注</th><th>操作</th></tr></thead><tbody>';
    state.sells.forEach(s => {
      h += `<tr><td>${esc(s.sell_date)}</td><td>${esc(s.code)}</td><td>${s.tier}</td>` +
        `<td class="num">${esc(s.ratio)}</td><td class="num">${s.nav==null?'<span class="tag warn">待净值回填</span>':num(s.nav)}</td>` +
        `<td>${esc(s.mode)}</td><td>${esc(s.note||'')}</td>` +
        `<td><button class="btn sm" data-act="editsell" data-id="${s.id}">改</button> ` +
        `<button class="btn sm danger" data-act="delsell" data-id="${s.id}">删</button></td></tr>`;
    });
    if (!state.sells.length) h += '<tr><td colspan="8" class="hint" style="padding:16px">暂无卖出记录。</td></tr>';
    $('#sellTable').innerHTML = h + '</tbody>';
  }

  // ---------- 参数表 ----------
  async function loadParams() {
    const j = await api('funds', {}, 'GET');
    const funds = j.ok ? j.rows : [];
    let h = '<thead><tr><th>代码</th><th>名称</th><th class="num">首档回撤%</th><th class="num">递减%</th>' +
      '<th class="num">档位上限</th><th>默认卖出比例</th><th>基准日</th><th class="num">基准净值</th><th>备注</th></tr></thead><tbody>';
    funds.forEach(f => {
      h += `<tr data-code="${f.code}"><td><b>${esc(f.code)}</b></td><td>${esc(f.name)}</td>` +
        `<td><input type="number" step="0.1" class="p-r0" value="${(f.r0*100).toFixed(1)}"></td>` +
        `<td><input type="number" step="0.1" class="p-step" value="${(f.step*100).toFixed(1)}"></td>` +
        `<td><input type="number" step="1" class="p-nmax" value="${f.nmax}"></td>` +
        `<td><input class="p-ratio" value="${esc(f.sell_ratio)}" style="width:80px"></td>` +
        `<td>${esc(f.base_date||'—')}</td><td class="num">${num(f.base_nav)}</td>` +
        `<td><input class="p-note" value="${esc(f.note||'')}" style="width:140px"></td></tr>`;
    });
    if (!funds.length) h += '<tr><td colspan="9" class="hint" style="padding:16px">暂无基金。</td></tr>';
    $('#paramTable').innerHTML = h + '</tbody>';
  }

  // ---------- 操作 ----------
  function openModal(html) { $('#modal').innerHTML = html; $('#mask').classList.add('open'); }
  function closeModal() { $('#mask').classList.remove('open'); }
  $('#mask').addEventListener('click', e => { if (e.target === $('#mask')) closeModal(); });

  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-act]'); if (!b) return;
    const act = b.dataset.act, code = b.dataset.code;
    if (act === 'sell') {
      const f = state.funds.find(x => x.code === code); if (!f) return;
      openModal(`<h3>记录卖出 · ${esc(f.code)} ${esc(f.name)}</h3>` +
        `<div class="fr"><label>卖出日期</label><input type="date" id="mDate" value="${new Date().toISOString().slice(0,10)}"></div>` +
        `<div class="fr"><label>卖出档位</label><div class="ro">第 ${f.tier + 1} 档 · 阈值 ${pct(f.threshold)}</div></div>` +
        `<div class="fr"><label>卖出比例（分数，如 1/3）</label><input id="mRatio" value="${esc(f.sell_ratio)}"></div>` +
        `<div class="fr"><label>卖出净值（自动取当日净值）</label><div class="ro" id="mNav">${f.nav_updated?num(f.nav_series&&f.nav_series[0]&&f.nav_series[0][1]):'当日净值未更新 · 提交后待净值公布自动回填'}</div></div>` +
        `<div class="fr"><label>触发方式</label><div class="ro">${f.signal_intraday&&f.signal_after?'日内+盘后':(f.signal_intraday?'日内':'盘后')}</div></div>` +
        `<div class="fr"><label>备注</label><input id="mNote"></div>` +
        `<div class="mact"><button class="btn" id="mCancel">取消</button><button class="btn primary" id="mOk">确认卖出</button></div>`);
      $('#mCancel').onclick = closeModal;
      $('#mOk').onclick = async () => {
        const ratio = $('#mRatio').value.trim(); if (!ratio) { alert('请填写卖出比例'); return; }
        const nav = f.nav_updated && f.nav_series && f.nav_series[0] ? f.nav_series[0][1] : null;
        const j = await api('sell_add', {code, sell_date:$('#mDate').value, ratio,
          nav, mode:(f.signal_intraday&&f.signal_after?'both':(f.signal_intraday?'intraday':'after')), note:$('#mNote').value});
        if (!j.ok) { alert('卖出失败：' + j.error); return; }
        closeModal(); await refreshAll();
      };
    } else if (act === 'clear') {
      const f = state.funds.find(x => x.code === code); if (!f) return;
      const j = await api('toggle_clear', {code, cleared: !f.cleared});
      if (j.ok) await refreshAll();
    } else if (act === 'del') {
      if (!confirm('确认删除该基金及其全部卖出记录？不可恢复。')) return;
      const j = await api('fund_delete', {code});
      if (j.ok) await refreshAll();
    } else if (act === 'trace') {
      const f = state.funds.find(x => x.code === code); if (!f) return;
      const ex = await api('explain_proxy', {code});
      openModal(`<h3>溯源 · ${esc(f.code)} ${esc(f.name)}</h3>` +
        `<div class="fr"><label>当前档位</label><div class="ro">第 ${f.tier} 档 / 上限 ${f.nmax}</div></div>` +
        `<div class="fr"><label>基准日 / 基准净值</label><div class="ro">${esc(f.base_date||'—')} / ${num(f.base_nav)}</div></div>` +
        `<div class="fr"><label>盘后回撤</label><div class="ro">${f.dd_after==null?'净值未更新':pct(f.dd_after)}</div></div>` +
        `<div class="fr"><label>日内回撤</label><div class="ro">${f.dd_intraday==null?'估值未更新':pct(f.dd_intraday)}</div></div>` +
        `<div class="fr"><label>最近净值来源</label><div class="ro">${esc(f.nav_source||'—')} · 日期 ${esc(f.last_nav_date||'—')} <a href="${esc(f.nav_page||'#')}" target="_blank" rel="noopener">打开页面 ↗</a></div></div>` +
        `<div class="fr"><label>日内估值来源</label><div class="ro">${f.estimate!=null?(esc(f.estimate_source||'—')+' · '+num(f.estimate)+' · '+esc(f.estimate_date||'')+' '+esc(f.estimate_time||'')+' <a href="'+esc(f.estimate_page||'#')+'" target="_blank" rel="noopener">打开页面 ↗</a>'):'未获取估值'}</div></div>` +
        `<div class="mact"><button class="btn" id="mClose">关闭</button></div>`);
      $('#mClose').onclick = closeModal;
    } else if (act === 'editsell') {
      const s = state.sells.find(x => x.id == b.dataset.id); if (!s) return;
      openModal(`<h3>修改卖出记录</h3>` +
        `<div class="fr"><label>日期</label><input type="date" id="eDate" value="${esc(s.sell_date)}"></div>` +
        `<div class="fr"><label>比例</label><input id="eRatio" value="${esc(s.ratio)}"></div>` +
        `<div class="fr"><label>净值</label><input type="number" step="0.0001" id="eNav" value="${s.nav||''}"></div>` +
        `<div class="fr"><label>备注</label><input id="eNote" value="${esc(s.note||'')}"></div>` +
        `<div class="mact"><button class="btn" id="eCancel">取消</button><button class="btn primary" id="eOk">保存</button></div>`);
      $('#eCancel').onclick = closeModal;
      $('#eOk').onclick = async () => {
        const j = await api('sell_update', {id:s.id, sell_date:$('#eDate').value, ratio:$('#eRatio').value,
          nav:$('#eNav').value, mode:s.mode, note:$('#eNote').value});
        if (j.ok) { closeModal(); await refreshAll(); }
      };
    } else if (act === 'delsell') {
      if (!confirm('确认删除这条卖出记录？')) return;
      const j = await api('sell_delete', {id: Number(b.dataset.id)});
      if (j.ok) await refreshAll();
    }
  });

  // ---------- 参数保存 ----------
  $('#saveParams').addEventListener('click', async () => {
    const rows = [...document.querySelectorAll('#paramTable tr[data-code]')].map(tr => ({
      code: tr.dataset.code,
      r0: Number(tr.querySelector('.p-r0').value)/100,
      step: Number(tr.querySelector('.p-step').value)/100,
      nmax: Number(tr.querySelector('.p-nmax').value),
      sell_ratio: tr.querySelector('.p-ratio').value.trim(),
      note: tr.querySelector('.p-note').value.trim(),
    }));
    for (const r of rows) {
      const j = await api('fund_update', r);
      if (!j.ok) { alert(r.code + ' 保存失败：' + j.error); return; }
    }
    alert('参数已保存，后续按新参数计算');
    await refreshAll();
  });

  // 全局参数：一次应用到全部基金并保存，后续按新参数计算
  function renderGlobal() {
    $('#globalParams').innerHTML =
      `<label>首档回撤% <input type="number" step="0.1" id="gR0" value="${(state.global.r0*100).toFixed(1)}"></label>` +
      `<label>递减% <input type="number" step="0.1" id="gStep" value="${(state.global.step*100).toFixed(1)}"></label>` +
      `<label>档位上限 <input type="number" step="1" id="gNmax" value="${state.global.nmax}"></label>` +
      `<label>默认卖出比例 <input id="gRatio" value="${esc(state.global.sell_ratio)}" style="width:80px"></label>`;
  }
  $('#saveGlobal').addEventListener('click', async () => {
    state.global = {r0:Number($('#gR0').value)/100, step:Number($('#gStep').value)/100,
      nmax:Number($('#gNmax').value), sell_ratio:$('#gRatio').value.trim()};
    const j = await api('global_update', state.global);
    if (!j.ok) { alert('保存失败：' + j.error); return; }
    alert('全局参数已应用到全部基金，后续按新参数计算');
    await refreshAll();
    loadParams();
  });

  // ---------- 数据库 ----------
  async function loadDb() {
    const j = await api('db_stats', {}, 'GET');
    state.stats = j.ok ? j.stats : {};
    const s = state.stats;
    $('#dbStats').textContent = `基金 ${s.fs_funds||0} 只 · 历史净值 ${s.fs_nav||0} 条 · 日内估值 ${s.fs_estimate||0} 条 · 卖出记录 ${s.fs_sells||0} 条`;
  }
  $('#refreshDb').addEventListener('click', loadDb);
  $('#cleanDb').addEventListener('click', async () => {
    const t = [];
    if ($('#clrNav').checked) t.push('fs_nav');
    if ($('#clrEst').checked) t.push('fs_estimate');
    if (!t.length) { alert('请至少选择一项'); return; }
    if (!confirm('确认清理选中的临时数据？不可恢复。')) return;
    const j = await api('db_clean', {tables:t});
    if (j.ok) { alert(Object.values(j.result).join('；')); await loadDb(); await refreshAll(); }
  });

  async function refreshAll() { await loadFunds(); await loadSells(); await loadDb(); }

  // ---------- 侧栏策略列表 ----------
  async function loadStrategies() {
    try {
      const j = await (await fetch('/api/strategies')).json();
      const list = j.strategies || [];
      $('#strategyList').innerHTML = list.map(s => {
        const active = s.id === 'fund_compound_sell';
        const dir = s._dir || s.id;
        const href = s._layout === 'folder' ? '/strategy/' + encodeURIComponent(dir) + '/index.html' : '/';
        return `<div class="strat ${active?'active':''}" data-href="${href}" title="${esc(s.name||'')}">` +
          `<div class="ic">${esc(s.icon||'策')}</div><div class="txt">` +
          `<div class="nm">${esc(s.name||s.id)}</div><div class="ds">${esc(s.desc||'')}</div></div>` +
          `<span class="tag ${active?'on':''}">${active?'当前':'切换'}</span></div>`;
      }).join('');
    } catch (e) {}
  }
  $('#strategyList').addEventListener('click', e => {
    const d = e.target.closest('[data-href]'); if (!d) return;
    const href = d.dataset.href;
    if (href === location.pathname) return;
    location.href = href;
  });
  $('#collapseBtn').addEventListener('click', () => {
    const Aside = $('#sidebar');
    Aside.classList.toggle('collapsed');
    $('#collapseBtn').textContent = Aside.classList.contains('collapsed') ? '»' : '«';
  });

  // ---------- 启动 ----------
  api('global_get', {}, 'GET').then(j => {
    if (j.ok && j.global) state.global = j.global;
    renderGlobal();
  });
  loadStrategies();
  refreshAll();
})();
