# -*- coding: utf-8 -*-
"""ROCE筛选器 - 通用路由插件。

handle(action, body, ctx) -> dict
ctx 提供：db/log_error/now_str/base/data_dir/folder
"""
import importlib.util
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load(name):
    key = "roce_screener_" + name
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, _HERE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


def _init(ctx):
    base = (ctx or {}).get("base") or str(_HERE.parent.parent)
    path = str(Path(base) / "data" / "cb_strategy.db")
    rs_db = _load("rs_db")
    rs_db.set_db_path(path)
    rs_db.init_tables()
    return rs_db


def _is_stock_code(code):
    return str(code).startswith(("00", "20", "30", "60", "68", "43", "83", "87", "90", "92"))


def handle(action, body, ctx):
    rs_db = _init(ctx)
    rs_worker = _load("rs_worker")
    rs_engine = _load("rs_engine")
    body = body or {}

    if action == "status":
        return rs_worker.status(ctx)

    if action == "start":
        return rs_worker.start(ctx, reset=bool(body.get("reset")),
                               reset_financial=bool(body.get("reset_financial")))

    if action == "resume":
        return rs_worker.resume(ctx)

    if action == "pause":
        return rs_worker.pause()

    if action == "stop":
        return rs_worker.stop()

    if action == "reset":
        rs_db.reset_progress(include_financial=bool(body.get("include_financial")))
        return rs_worker.status(ctx)

    if action == "refresh_universe":
        n = rs_worker.ensure_universe(ctx, force=True)
        return {"ok": True, "count": n, **rs_worker.status(ctx)}

    if action == "overview":
        with rs_db.db() as conn:
            stocks = [dict(r) for r in conn.execute("SELECT * FROM rs_stocks ORDER BY code").fetchall()]
            fin = {}
            for r in conn.execute("SELECT * FROM rs_financial").fetchall():
                fin.setdefault(r["code"], []).append(dict(r))
        pes = rs_db.pe_map()
        p = rs_db.get_params()
        items = []
        excluded_stale = 0
        for s in stocks:
            calc = rs_engine.compute(fin.get(s["code"], []))
            if s["status"] == "delisted" or (fin.get(s["code"])
                                             and not rs_engine.has_recent_annual(calc)):
                excluded_stale += 1
                continue
            row = rs_engine.overview_row(s, calc)
            pe = pes.get(s["code"], {})
            row.update({"pe_static": pe.get("pe_static"), "pe_ttm": pe.get("pe_ttm"),
                        "pe_date": pe.get("trade_date"), "pe_close": pe.get("close_price")})
            items.append(row)
        pe_date = max((x.get("trade_date") for x in pes.values() if x.get("trade_date")), default="")
        return {"ok": True, "items": items, "params": p, "pe_date": pe_date,
                "excluded_stale": excluded_stale,
                "task": rs_db.task_row(), "worker_alive": rs_worker.is_alive()}

    if action == "pe_refresh":
        return rs_worker.refresh_pe(ctx)

    if action == "detail":
        raw = str(body.get("code") or "").strip().upper()
        m = re.search(r"(\d{6})", raw)
        if not m:
            return {"ok": False, "error": "请输入 6 位代码"}
        code = m.group(1)
        rs_source = _load("rs_source")
        with rs_db.db() as conn:
            r = conn.execute("SELECT * FROM rs_stocks WHERE code=?", (code,)).fetchone()
            rows = [dict(x) for x in conn.execute(
                "SELECT * FROM rs_financial WHERE code=? ORDER BY report_date DESC", (code,)).fetchall()]
        in_universe = bool(r)
        s = dict(r) if r else {"code": code, "secucode": rs_source._secucode(code),
                               "name": code, "market": "按需查询", "status": "ondemand",
                               "error": ""}
        sec = s.get("secucode") or rs_source._secucode(code)
        note = ""
        force = bool(body.get("refresh"))
        if (force or not rows) and _is_stock_code(code):
            try:
                if not rows:
                    rs_source.random_delay(0.2, 0.6)
                fresh = rs_source.fetch_financial(sec, rs_db.get_params())
                if fresh:
                    rs_db.save_financial(code, fresh)
                    rows = [dict(x) for x in fresh]
                else:
                    note = "东方财富通用企业报表无数据（银行/保险等金融类无流动负债口径，ROCE 不适用）"
            except Exception as e:
                note = "按需抓取财务数据失败：" + str(e)[:180]
        elif not _is_stock_code(code):
            note = "开放基金/ETF 不适用 ROCE 指标"
        calc = rs_engine.compute(rows)
        pe = rs_db.pe_map().get(code, {})
        return {"ok": True, "stock": s, "in_universe": in_universe, "note": note, **calc,
                "pe_static": pe.get("pe_static"), "pe_ttm": pe.get("pe_ttm"),
                "pe_date": pe.get("trade_date"), "pe_close": pe.get("close_price"),
                "f10_url": "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=" + sec,
                "dyf_url": "/strategy/dividend_yield_calc/index.html?code=" + code}

    if action == "failed_list":
        try:
            limit = max(1, min(500, int(body.get("limit") or 100)))
        except (TypeError, ValueError):
            limit = 100
        with rs_db.db() as conn:
            items = [dict(r) for r in conn.execute(
                "SELECT code,name,market,error,updated_at FROM rs_stocks "
                "WHERE status='failed' ORDER BY updated_at DESC, code LIMIT ?", (limit,)).fetchall()]
            task = dict(conn.execute("SELECT * FROM rs_task WHERE id=1").fetchone() or {})
            cnt = conn.execute("SELECT COUNT(*) FROM rs_stocks WHERE status='failed'").fetchone()[0]
        return {"ok": True, "items": items, "failed": cnt, "task_failed": task.get("failed", 0),
                "worker_alive": _load("rs_worker").is_alive()}

    if action == "retry_failed":
        with rs_db.db() as conn:
            n = conn.execute("UPDATE rs_stocks SET status='pending',error=NULL WHERE status='failed'").rowcount
            conn.commit()
        return {"ok": True, "count": n, **_load("rs_worker").status(ctx)}

    if action == "params_get":
        return {"ok": True, "params": rs_db.get_params()}

    if action == "params_update":
        p = body.get("params") or body
        d = rs_db.default_params()
        for k in d:
            if k in p:
                try:
                    v = float(p[k])
                    if k == "retry":
                        v = int(max(1, min(8, v)))
                    elif k == "timeout":
                        v = int(max(5, min(60, v)))
                    elif k in ("min_delay", "inner_delay_min"):
                        v = max(0.2, min(30.0, v))
                    elif k in ("max_delay", "inner_delay_max"):
                        v = max(0.3, min(60.0, v))
                    elif k == "retry_base":
                        v = max(1.0, min(120.0, v))
                    elif k == "threshold":
                        v = max(0.0, min(100.0, v))
                    d[k] = v
                except (TypeError, ValueError):
                    pass
        if d["max_delay"] < d["min_delay"]:
            d["max_delay"] = d["min_delay"]
        if d["inner_delay_max"] < d["inner_delay_min"]:
            d["inner_delay_max"] = d["inner_delay_min"]
        rs_db.set_config("params", d)
        return {"ok": True, "params": d}

    if action == "db_stats":
        return {"ok": True, "stats": rs_db.db_stats(),
                "whitelist": sorted(rs_db.CLEAN_WHITELIST)}

    if action == "db_clean":
        tables = body.get("tables") or []
        if not isinstance(tables, list):
            return {"ok": False, "error": "tables 必须为数组"}
        return {"ok": True, "result": rs_db.db_clean(tables)}

    return {"ok": False, "error": "未知动作 " + action}
