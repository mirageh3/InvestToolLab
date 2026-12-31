# -*- coding: utf-8 -*-
"""分红率计算器 - 通用路由插件。

handle(action, body, ctx) -> dict
ctx 提供：db/log_error/now_str/base/data_dir/folder
"""
import datetime
import importlib.util
import json
import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load_local(name):
    path = _HERE / (name + ".py")
    spec = importlib.util.spec_from_file_location("dyf_plugin_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dyf_db = _load_local("dyf_db")
dyf_source = _load_local("dyf_source")
engine = _load_local("dyf_engine")


def _init(ctx):
    if ctx.get("base"):
        dyf_db.set_db_path(str(Path(ctx["base"]) / "data" / "cb_strategy.db"))
    dyf_db.init_tables()
    if dyf_db.get_config("params") is None:
        dyf_db.set_config("params", engine.default_params())


def _now(ctx):
    fn = ctx.get("now_str")
    try:
        if callable(fn):
            return str(fn())
        if fn:
            return str(fn)
    except Exception:
        pass
    return dyf_source.now_bjt().strftime("%Y-%m-%d %H:%M:%S")


def _params(ctx):
    return engine.normalize_params(dyf_db.get_config("params", engine.default_params()))


def _target(conn, code):
    return conn.execute("SELECT * FROM dyf_targets WHERE code=?", (code,)).fetchone()


def _records(db_fn, code):
    with db_fn() as conn:
        rows = conn.execute(
            "SELECT * FROM dyf_dividends WHERE code=? "
            "ORDER BY COALESCE(NULLIF(ex_date,''), ann_date) DESC, ann_date DESC",
            (code,)).fetchall()
    return [dict(r) for r in rows]


def _quote(db_fn, code):
    with db_fn() as conn:
        r = conn.execute("SELECT * FROM dyf_quotes WHERE code=?", (code,)).fetchone()
    return dict(r) if r else None


def _save_quote(code, q, now_s):
    if not q:
        return
    with dyf_db.db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO dyf_quotes(code,price,quote_date,source,currency,captured_at)"
            " VALUES(?,?,?,?,?,?)",
            (code, q["price"], q.get("quote_date", ""), q.get("source", ""),
             q.get("currency", "CNY"), now_s))
        conn.commit()


def _save_dividends(code, rows, now_s):
    with dyf_db.db() as conn:
        old = {(r["ann_date"], r["ex_date"]): int(r["excluded"] or 0)
               for r in conn.execute(
                   "SELECT ann_date,ex_date,excluded FROM dyf_dividends WHERE code=?",
                   (code,)).fetchall()}
        conn.execute("DELETE FROM dyf_dividends WHERE code=?", (code,))
        for r in rows:
            key = (r.get("ann_date", ""), r.get("ex_date", ""))
            conn.execute(
                "INSERT OR REPLACE INTO dyf_dividends"
                "(code,ann_date,ex_date,record_date,year,per10_rmb,per_share_rmb,"
                "per_share_native,native_currency,fx_rate,progress,note,special,"
                "excluded,source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (code, key[0], key[1], r.get("record_date", ""), r.get("year"),
                 r.get("per10_rmb"), r.get("per_share_rmb"), r.get("per_share_native"),
                 r.get("native_currency", "CNY"), r.get("fx_rate"), r.get("progress", ""),
                 r.get("note", ""), int(r.get("special") or 0), old.get(key, 0),
                 r.get("source", ""), now_s))
        conn.commit()


def _sync_special(code, recs):
    with dyf_db.db() as conn:
        conn.executemany(
            "UPDATE dyf_dividends SET special=? WHERE code=? AND ann_date=? AND ex_date=?",
            [(int(r.get("special") or 0), code, r.get("ann_date", ""), r.get("ex_date", ""))
             for r in recs])
        conn.commit()


def _roce_rows(code):
    with dyf_db.db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM dyf_roce WHERE code=? ORDER BY year DESC", (code,)).fetchall()]


def _save_roce(code, rows, now_s):
    with dyf_db.db() as conn:
        conn.execute("DELETE FROM dyf_roce WHERE code=?", (code,))
        for r in rows:
            conn.execute(
                "INSERT OR REPLACE INTO dyf_roce(code,year,operate_profit,total_assets,"
                "current_liab,capital_employed,roce,source,fetched_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (code, r["year"], r.get("operate_profit"), r.get("total_assets"),
                 r.get("current_liab"), r.get("capital_employed"), r.get("roce"),
                 r.get("source", ""), now_s))
        conn.commit()


def _roce_unavailable():
    return set(dyf_db.get_config("roce_unavailable", []) or [])


def _mark_roce_unavailable(code, flag):
    s = _roce_unavailable()
    if flag:
        s.add(code)
    else:
        s.discard(code)
    dyf_db.set_config("roce_unavailable", sorted(s))


def _roce_payload(code, kind, now_s, force=False, with_fetch=True):
    """个股 ROCE 汇总；基金/ETF 不适用，金融类无流动负债口径时记录不可用原因。"""
    if kind not in ("ashare", "bshare"):
        return {"applicable": False, "reason": "开放基金/ETF 不适用 ROCE 指标",
                "latest_year": None, "latest_roce": None, "avg3": None, "avg5": None,
                "count": 0, "rows": []}
    rows = _roce_rows(code)
    if force:
        _mark_roce_unavailable(code, False)
    if (force or not rows) and with_fetch and not (not force and code in _roce_unavailable()):
        fresh, note = dyf_source.fetch_roce(code)
        if fresh:
            _save_roce(code, fresh, now_s)
            rows = _roce_rows(code)
        elif not rows:
            if with_fetch:
                _mark_roce_unavailable(code, True)
            return {"applicable": True, "reason": note,
                    "latest_year": None, "latest_roce": None, "avg3": None, "avg5": None,
                    "count": 0, "rows": []}
    return {"applicable": True, "reason": "", **engine.roce_summary(rows)}


def _fetch_all(target, now_s):
    code, kind = target["code"], target["kind"]
    if kind in ("oef", "etf"):
        name, rows = dyf_source.fetch_fund_dividends(code)
    else:
        name, rows = dyf_source.fetch_stock_dividends(code, kind)
    if name and (not target["name"] or target["name"] == code):
        with dyf_db.db() as conn:
            conn.execute("UPDATE dyf_targets SET name=? WHERE code=?", (name, code))
            conn.commit()
    if rows:
        _save_dividends(code, rows, now_s)
    q = dyf_source.fetch_quote(code, kind)
    _save_quote(code, q, now_s)
    return rows, q


def _compute_for(ctx, target, force=False):
    code, now_s = target["code"], _now(ctx)
    recs = _records(dyf_db.db, code)
    q = _quote(dyf_db.db, code)
    if force or not recs or not q:
        _, fresh_q = _fetch_all(target, now_s)
        recs = _records(dyf_db.db, code)
        q = _quote(dyf_db.db, code) or fresh_q
    price = q["price"] if q else None
    res = engine.compute(dict(target), recs, price, _params(ctx))
    _sync_special(code, recs)
    return {
        "code": code, "name": target["name"] or code,
        "kind": target["kind"], "kind_label": dyf_source.KIND_LABEL.get(target["kind"], ""),
        "currency": target["currency"] or dyf_source.currency_for(code, target["kind"]),
        "quote": q, "page_url": dyf_source.page_url(code, target["kind"]),
        "updated_at": target["updated_at"],
        "roce_url": "/strategy/roce_screener/index.html?code=" + code,
        "in_watchlist": True,
        "roce": _roce_payload(code, target["kind"], now_s, force=force),
        **res,
    }


def _payload(ctx, with_quotes=False):
    """总览数据。with_quotes=False 时只读本地缓存（首屏秒开）。"""
    p = _params(ctx)
    now_s = _now(ctx)
    with dyf_db.db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM dyf_targets ORDER BY code").fetchall()]
        all_divs = {}
        for r in conn.execute("SELECT * FROM dyf_dividends ORDER BY code").fetchall():
            all_divs.setdefault(r["code"], []).append(dict(r))
        quotes = {r["code"]: dict(r) for r in conn.execute("SELECT * FROM dyf_quotes").fetchall()}
        all_roce = {}
        for r in conn.execute("SELECT * FROM dyf_roce ORDER BY code, year DESC").fetchall():
            all_roce.setdefault(r["code"], []).append(dict(r))
    if with_quotes:
        unavailable = _roce_unavailable()
        for t in rows:
            if t["kind"] in ("ashare", "bshare") and t["code"] not in all_roce \
                    and t["code"] not in unavailable:
                _roce_payload(t["code"], t["kind"], now_s, with_fetch=True)
        with dyf_db.db() as conn:
            all_roce = {}
            for r in conn.execute("SELECT * FROM dyf_roce ORDER BY code, year DESC").fetchall():
                all_roce.setdefault(r["code"], []).append(dict(r))
    items = []
    for t in rows:
        code = t["code"]
        recs = all_divs.get(code, [])
        q = quotes.get(code)
        if with_quotes and (not recs or not q):
            _compute_for(ctx, t)
            recs = _records(dyf_db.db, code)
            q = _quote(dyf_db.db, code)
        res = engine.compute(dict(t), recs, q["price"] if q else None, p)
        rs = engine.roce_summary(all_roce.get(code, [])) if t["kind"] in ("ashare", "bshare") else None
        items.append({
            "code": code, "name": t["name"] or code, "kind": t["kind"],
            "kind_label": dyf_source.KIND_LABEL.get(t["kind"], ""),
            "currency": t["currency"], "price": q["price"] if q else None,
            "quote_date": q["quote_date"] if q else "",
            "quote_source": q["source"] if q else "",
            "yield_normal": res["yield_normal"], "yield_normal_median": res["yield_normal_median"],
            "yield_1y": res["yield_1y"], "yield_avg": res["yield_avg"],
            "ytd_amount": res["ytd_amount"], "yield_ytd": res["yield_ytd"],
            "yield_static": res["yield_static"], "static_year": res["static_year"],
            "roce_latest": rs["latest_roce"] if rs else None,
            "roce_year": rs["latest_year"] if rs else None,
            "roce_avg3": rs["avg3"] if rs else None,
            "roce_avg5": rs["avg5"] if rs else None,
            "count_special": res["count_special"], "count_plan": res["count_plan"],
            "include_plan": res["include_plan"], "exclude_special": res["exclude_special"],
            "normal_years": res["normal_years"], "data_ok": len(recs) > 0,
            "dividend_count": len(recs),
        })
    return {"targets": items, "params": p,
            "updated_at": dyf_source.now_bjt().strftime("%Y-%m-%d %H:%M:%S")}


def handle(action, body, ctx):
    _init(ctx)
    body = body or {}

    if action == "suggest":
        return {"ok": True, "rows": dyf_source.search_candidates(body.get("key", ""))}

    if action == "detect":
        code = dyf_source.normalize_code(body.get("code"))
        kind, name, cur = dyf_source.detect_kind(code)
        return {"ok": True, "code": code, "kind": kind,
                "kind_label": dyf_source.KIND_LABEL.get(kind, ""),
                "name": name, "currency": cur,
                "candidates": [x for x in dyf_source.search_candidates(code)
                               if x["code"] == code]}

    if action == "targets_list":
        return {"ok": True, **_payload(ctx, with_quotes=False)}

    if action == "targets_refresh":
        with dyf_db.db() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM dyf_targets ORDER BY code").fetchall()]
        for t in rows:
            _compute_for(ctx, t, force=True)
        return {"ok": True, "count": len(rows), **_payload(ctx)}

    if action == "target_add":
        code = dyf_source.normalize_code(body.get("code"))
        if not re.fullmatch(r"\d{6}", code):
            return {"ok": False, "error": "请输入 6 位代码"}
        kind = str(body.get("kind") or "").strip().lower()
        auto_kind, auto_name, cur = dyf_source.detect_kind(code)
        if kind not in dyf_source.KIND_LABEL:
            kind = auto_kind or "oef"
        cur = dyf_source.currency_for(code, kind)
        name = str(body.get("name") or "").strip() or auto_name or code
        p = _params(ctx)
        include_plan = int(bool(body.get("include_plan", p["include_plan"])))
        exclude_special = int(bool(body.get("exclude_special", p["exclude_special"])))
        now_s = _now(ctx)
        with dyf_db.db() as conn:
            if _target(conn, code):
                return {"ok": False, "error": "该标的已在跟踪清单中"}
            conn.execute(
                "INSERT INTO dyf_targets(code,name,kind,currency,exclude_special,include_plan,"
                "normal_years,added_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (code, name, kind, cur, exclude_special, include_plan,
                 p["normal_years"], now_s, now_s))
            conn.execute("DELETE FROM dyf_ondemand WHERE code=?", (code,))
            conn.commit()
            t = dict(_target(conn, code))
        res = _compute_for(ctx, t, force=True)
        return {"ok": True, "auto_kind": auto_kind, "auto_name": auto_name, **res}

    if action == "target_delete":
        code = dyf_source.normalize_code(body.get("code"))
        with dyf_db.db() as conn:
            conn.execute("DELETE FROM dyf_targets WHERE code=?", (code,))
            conn.execute("DELETE FROM dyf_dividends WHERE code=?", (code,))
            conn.execute("DELETE FROM dyf_quotes WHERE code=?", (code,))
            conn.execute("DELETE FROM dyf_roce WHERE code=?", (code,))
            conn.commit()
        return {"ok": True}

    if action == "target_update":
        code = dyf_source.normalize_code(body.get("code"))
        with dyf_db.db() as conn:
            t = _target(conn, code)
            if not t:
                return {"ok": False, "error": "标的不存在"}
            t = dict(t)
            for key in ("name", "kind"):
                if key in body and body[key]:
                    t[key] = body[key].strip()
            if t["kind"] not in dyf_source.KIND_LABEL:
                return {"ok": False, "error": "标的类型无效"}
            t["currency"] = dyf_source.currency_for(code, t["kind"])
            for key in ("include_plan", "exclude_special"):
                if key in body:
                    t[key] = int(bool(body[key]))
            if "normal_years" in body:
                try:
                    t["normal_years"] = max(1, min(10, int(body["normal_years"])))
                except (TypeError, ValueError):
                    pass
            for key in ("avg_start", "avg_end"):
                if key in body:
                    v = str(body[key] or "").strip()
                    try:
                        if v:
                            datetime.date.fromisoformat(v[:10])
                        t[key] = v[:10] or None
                    except ValueError:
                        return {"ok": False, "error": "日期格式应为 YYYY-MM-DD"}
            if t.get("avg_start") and t.get("avg_end") and t["avg_start"] >= t["avg_end"]:
                return {"ok": False, "error": "开始日期必须早于结束日期"}
            t["updated_at"] = _now(ctx)
            conn.execute(
                "UPDATE dyf_targets SET name=?,kind=?,currency=?,include_plan=?,"
                "exclude_special=?,normal_years=?,avg_start=?,avg_end=?,updated_at=? "
                "WHERE code=?",
                (t["name"], t["kind"], t["currency"], t["include_plan"],
                 t["exclude_special"], t["normal_years"], t["avg_start"],
                 t["avg_end"], t["updated_at"], code))
            conn.commit()
        res = _compute_for(ctx, t, force=bool(body.get("refresh")))
        return {"ok": True, **res}

    if action == "detail":
        code = dyf_source.normalize_code(body.get("code"))
        with dyf_db.db() as conn:
            t = _target(conn, code)
            if not t:
                return {"ok": False, "error": "标的不存在"}
            t = dict(t)
        return {"ok": True, **_compute_for(ctx, t, force=bool(body.get("refresh")))}

    if action == "detail_auto":
        code = dyf_source.normalize_code(body.get("code"))
        if not re.fullmatch(r"\d{6}", code):
            return {"ok": False, "error": "请输入 6 位代码"}
        with dyf_db.db() as conn:
            t = _target(conn, code)
        if t:
            return {"ok": True, **_compute_for(ctx, dict(t), force=bool(body.get("refresh")))}
        auto_kind, auto_name, cur = dyf_source.detect_kind(code)
        name = str(body.get("name") or "").strip() or auto_name or code
        kind = auto_kind or "oef"
        cur = dyf_source.currency_for(code, kind)
        with dyf_db.db() as conn:
            od = conn.execute("SELECT * FROM dyf_ondemand WHERE code=?", (code,)).fetchone()
        if od:
            od = dict(od)
            kind, name, cur = od["kind"], od["name"] or name, od["currency"] or cur
        now_s = _now(ctx)
        virtual = {"code": code, "name": name, "kind": kind, "currency": cur,
                   "exclude_special": 1, "include_plan": 0, "normal_years": 3,
                   "avg_start": None, "avg_end": None, "updated_at": now_s}
        recs, q = _records(dyf_db.db, code), _quote(dyf_db.db, code)
        if bool(body.get("refresh")) or not recs or not q:
            _fetch_all(virtual, now_s)
        res = _compute_for(ctx, virtual, force=False)
        res["in_watchlist"] = False
        res["ondemand"] = True
        with dyf_db.db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO dyf_ondemand(code,name,kind,currency,fetched_at)"
                " VALUES(?,?,?,?,?)", (code, name, kind, cur, now_s))
            conn.commit()
        return {"ok": True, **res}

    if action == "record_toggle":
        code = dyf_source.normalize_code(body.get("code"))
        ann = str(body.get("ann_date") or "")
        ex = str(body.get("ex_date") or "")
        val = int(bool(body.get("excluded")))
        with dyf_db.db() as conn:
            cur = conn.execute(
                "UPDATE dyf_dividends SET excluded=? WHERE code=? AND ann_date=? AND ex_date=?",
                (val, code, ann, ex))
            conn.commit()
            if not cur.rowcount:
                return {"ok": False, "error": "未找到该笔分红"}
            t = _target(conn, code)
        return {"ok": True, **_compute_for(ctx, dict(t))}

    if action == "roce_refresh":
        code = dyf_source.normalize_code(body.get("code"))
        with dyf_db.db() as conn:
            t = _target(conn, code)
        if not t:
            return {"ok": False, "error": "标的不存在"}
        t = dict(t)
        r = _roce_payload(code, t["kind"], _now(ctx), force=True)
        return {"ok": True, "code": code, "reason": r.get("reason", ""), "roce": r}

    if action == "params_get":
        return {"ok": True, "params": _params(ctx)}

    if action == "params_update":
        p = engine.normalize_params(body.get("params") or body)
        dyf_db.set_config("params", p)
        with dyf_db.db() as conn:
            targets = [dict(r) for r in conn.execute("SELECT * FROM dyf_targets").fetchall()]
        for t in targets:
            _compute_for(ctx, t)
        return {"ok": True, "params": p, **_payload(ctx)}

    if action == "db_stats":
        return {"ok": True, "stats": dyf_db.db_stats(),
                "whitelist": sorted(dyf_db.CLEAN_WHITELIST)}

    if action == "db_clean":
        tables = body.get("tables") or []
        if not isinstance(tables, list):
            return {"ok": False, "error": "tables 必须为数组"}
        return {"ok": True, "result": dyf_db.db_clean(tables)}

    if action in ("jsl_status", "jsl_preview", "jsl_import"):
        if action == "jsl_status":
            return _jsl_status(ctx)
        ok, items, msg, groups = _jsl_targets(ctx, body)
        if not ok:
            return {"ok": False, "error": msg}
        if action == "jsl_preview":
            return {"ok": True, "items": items, "msg": msg, "groups": groups,
                    "new_count": sum(1 for x in items if not x["exists"]),
                    "exists_count": sum(1 for x in items if x["exists"])}
        added, skipped, failed = [], [], []
        p = _params(ctx)
        now_s = _now(ctx)
        for x in items:
            code = x["code"]
            with dyf_db.db() as conn:
                if _target(conn, code):
                    skipped.append({"code": code, "name": x["name"], "reason": "已在清单中"})
                    continue
                conn.execute(
                    "INSERT INTO dyf_targets(code,name,kind,currency,exclude_special,"
                    "include_plan,normal_years,added_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (code, x["name"], x["kind"], x["currency"],
                     int(p["exclude_special"]), int(p["include_plan"]),
                     p["normal_years"], now_s, now_s))
                conn.commit()
                t = dict(_target(conn, code))
            try:
                res = _compute_for(ctx, t, force=True)
                added.append({"code": code, "name": x["name"],
                              "kind_label": res["kind_label"], "currency": res["currency"],
                              "yield_normal": res["yield_normal"], "yield_1y": res["yield_1y"],
                              "dividend_count": len(res.get("records") or [])})
            except Exception as e:
                failed.append({"code": code, "name": x["name"], "reason": str(e)[:80]})
        return {"ok": True, "added": added, "skipped": skipped, "failed": failed,
                "msg": msg, **_payload(ctx)}

    if action == "source_info":
        return {"ok": True, "sources": [
            ["代码分类与名称", "东财搜索 suggest", "Classify 区分 OTCFUND/Fund/AStock/BStock，可手动修正"],
            ["开放基金/ETF 分红", "东财天天基金 F10 fhsp_{code}.html", "每10份派现金，缓存到 dyf_dividends"],
            ["A股分红", "新浪分红送配列表", "每10股派息税前 RMB、进度与除息日"],
            ["B股分红", "新浪分红送配列表 + 明细页", "直接取公告披露的 USD/HKD 税前红利，附官方外币折算汇率"],
            ["基金净值", "东财 f10/lsjz 最新单位净值", "开放基金分母（T-1）"],
            ["场内现价", "腾讯 qt.gtimg.cn（新浪兜底）", "ETF/A股/B股分母，B股按 USD/HKD 本币计价"],
            ["个股 ROCE 利润表", "东财 F10 RPT_F10_FINANCE_GINCOME", "年报营业利润（OPERATE_PROFIT），A股/B股通用"],
            ["个股 ROCE 资产负债表", "东财 F10 RPT_F10_FINANCE_GBALANCE", "年末总资产 TOTAL_ASSETS 与流动负债合计 TOTAL_CURRENT_LIAB；ROCE=营业利润÷(总资产−流动负债)，缓存到 dyf_roce"],
            ["集思录持仓", "POST /webapi/positions/position_data/（JSON）",
             "复用主程序 Cookie，按 F/S/C/H 分组解析，增量导入计算标的"],
        ]}

    return {"ok": False, "error": "未知动作 " + action}


def _jsl_status(ctx):
    cookie, masked = dyf_source.load_jsl_cookie(ctx.get("base") or _HERE.parent.parent)
    login = {"status": "idle", "message": "尚未启动自动登录"}
    try:
        login = json.loads((Path(ctx.get("base") or _HERE.parent.parent) / "data"
                            / "login_status.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"ok": True, "cookie_configured": bool(cookie), "cookie_masked": masked,
            "login_status": login, "position_id": "117365",
            "position_url": "https://www.jisilu.cn/web/positions/117365"}


def _jsl_targets(ctx, body):
    """读取并筛选集思录持仓标的，返回 (ok, items, msg, groups)。"""
    cookie, _ = dyf_source.load_jsl_cookie(ctx.get("base") or _HERE.parent.parent)
    pos = body.get("position_url") or body.get("position_id") or "117365"
    pid = dyf_source.parse_position_id(pos)
    groups = body.get("groups") or ["F", "S"]
    if isinstance(groups, str):
        groups = [x.strip().upper() for x in groups.split(",") if x.strip()]
    groups = [g for g in groups if g in ("C", "F", "H", "S")]
    ok, items, msg = dyf_source.fetch_jsl_positions(cookie, pid)
    if not ok:
        return False, [], msg, groups
    selected = [x for x in items if x["group"] in groups]
    skipped_h = sum(1 for x in items if x["group"] == "H")
    notes = [msg]
    if skipped_h and "H" not in groups:
        notes.append("港股 %d 只暂不支持分红率计算，已跳过" % skipped_h)
    if any(x["group"] == "C" for x in selected):
        notes.append("可转债为付息而非现金分红，导入后股息率通常为 0")
    with dyf_db.db() as conn:
        exists = {r["code"] for r in conn.execute("SELECT code FROM dyf_targets").fetchall()}
    out = []
    for x in selected:
        g = x["group"]
        if g == "S":
            kind = "ashare"
        elif g == "F":
            k, _, _ = dyf_source.detect_kind(x["code"])
            kind = k if k in ("oef", "etf") else "oef"
        elif g == "C":
            kind = "ashare"
        else:
            continue
        out.append({**x, "kind": kind, "kind_label": dyf_source.KIND_LABEL[kind],
                    "currency": dyf_source.currency_for(x["code"], kind),
                    "exists": x["code"] in exists})
    return True, out, "；".join(notes), groups
