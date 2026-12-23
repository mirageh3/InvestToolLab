# -*- coding: utf-8 -*-
"""基金复式卖出策略 - 通用路由插件。

handle(action, body, ctx) -> dict        普通动作
stream(action, body, ctx) -> generator   SSE 流式动作

ctx 提供：db（函数）、log_error、now_str、base、data_dir、folder
"""
import sys
import json
import time
import random
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import fund_db
import fund_source
import engine


def _init(ctx):
    if ctx.get("base"):
        import sqlite3
        db_path = Path(ctx["base"]) / "data" / "cb_strategy.db"
        fund_db.set_db_path(str(db_path))
    fund_db.init_tables()


def _now(ctx):
    return ctx.get("now_str", lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))()


def _fund_row(conn, code):
    return conn.execute("SELECT * FROM fs_funds WHERE code=?", (code,)).fetchone()


def _sse(obj):
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


# ---------------- handle 动作 ----------------
def handle(action, body, ctx):
    _init(ctx)
    with ctx["db"]() as conn:
        if action == "suggest":
            return {"ok": True, "rows": fund_source.suggest(body.get("key", ""), int(body.get("limit", 10)))}

        if action == "funds":
            return {"ok": True, "rows": _funds_payload(ctx, conn)}

        if action == "fund_add":
            code = str(body.get("code") or "").strip().zfill(6)
            name = str(body.get("name") or "").strip()
            if not code or len(code) != 6:
                return {"ok": False, "error": "基金代码需为 6 位"}
            if _fund_row(conn, code):
                return {"ok": False, "error": "该基金已存在"}
            conn.execute(
                "INSERT INTO fs_funds(code,name,source,base_date,base_nav,tier,r0,step,nmax,sell_ratio,cleared,note,added_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (code, name, body.get("source") or "manual", None, None, 0,
                 float(body.get("r0", 0.10)), float(body.get("step", 0.02)),
                 int(body.get("nmax", 5)), str(body.get("sell_ratio") or "1/3"),
                 0, str(body.get("note") or ""), _now(ctx)))
            conn.commit()
            return {"ok": True, "code": code}

        if action == "fund_update":
            code = str(body.get("code") or "").strip()
            row = _fund_row(conn, code)
            if not row:
                return {"ok": False, "error": "基金不存在"}
            fields = ("name", "r0", "step", "nmax", "sell_ratio", "note", "base_date", "base_nav")
            sets, args = [], []
            for f in fields:
                if f in body:
                    sets.append(f + "=?")
                    args.append(body[f])
            if sets:
                args.append(code)
                conn.execute("UPDATE fs_funds SET " + ",".join(sets) + " WHERE code=?", args)
                conn.commit()
            return {"ok": True}

        if action == "fund_delete":
            code = str(body.get("code") or "").strip()
            conn.execute("DELETE FROM fs_funds WHERE code=?", (code,))
            conn.execute("DELETE FROM fs_nav WHERE code=?", (code,))
            conn.execute("DELETE FROM fs_estimate WHERE code=?", (code,))
            conn.execute("DELETE FROM fs_sells WHERE code=?", (code,))
            conn.commit()
            return {"ok": True}

        if action == "sell_add":
            code = str(body.get("code") or "").strip()
            row = _fund_row(conn, code)
            if not row:
                return {"ok": False, "error": "基金不存在"}
            sell_date = str(body.get("sell_date") or _now(ctx)[:10])
            ratio = str(body.get("ratio") or "1/3")
            nav = body.get("nav")
            mode = str(body.get("mode") or "after")
            tier = conn.execute("SELECT COUNT(*) c FROM fs_sells WHERE code=?", (code,)).fetchone()["c"]
            # 当日净值未公布时允许先记录卖出，nav 留空，等净值公布后按卖出日净值回填
            conn.execute(
                "INSERT INTO fs_sells(code,sell_date,tier,ratio,nav,mode,note,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (code, sell_date, tier, ratio, nav, mode, str(body.get("note") or ""), _now(ctx)))
            conn.execute("UPDATE fs_funds SET base_date=?, base_nav=?, tier=tier+1 WHERE code=?",
                         (sell_date, nav, code))
            conn.commit()
            return {"ok": True, "nav_pending": nav is None}

        if action == "sell_update":
            sid = int(body.get("id") or 0)
            conn.execute(
                "UPDATE fs_sells SET sell_date=?,ratio=?,nav=?,mode=?,note=?,updated_at=? WHERE id=?",
                (body.get("sell_date"), body.get("ratio"), body.get("nav"),
                 body.get("mode"), body.get("note"), _now(ctx), sid))
            conn.commit()
            return {"ok": True}

        if action == "sell_delete":
            sid = int(body.get("id") or 0)
            old = conn.execute("SELECT code FROM fs_sells WHERE id=?", (sid,)).fetchone()
            code = old["code"] if old else None
            conn.execute("DELETE FROM fs_sells WHERE id=?", (sid,))
            # 按剩余卖出记录重算档位与基准日/净值，保证删除后计数与计算同步回退
            if code:
                rest = conn.execute(
                    "SELECT sell_date,nav FROM fs_sells WHERE code=? ORDER BY sell_date ASC, id ASC",
                    (code,)).fetchall()
                if rest:
                    last = rest[-1]
                    conn.execute("UPDATE fs_funds SET tier=?, base_date=?, base_nav=? WHERE code=?",
                                 (len(rest), last["sell_date"], last["nav"], code))
                else:
                    conn.execute("UPDATE fs_funds SET tier=0, base_date=NULL, base_nav=NULL WHERE code=?",
                                 (code,))
            conn.commit()
            return {"ok": True}

        if action == "global_get":
            row = conn.execute("SELECT v FROM fs_config WHERE k='global'").fetchone()
            cfg = {"r0": 0.10, "step": 0.02, "nmax": 5, "sell_ratio": "1/3"}
            if row and row["v"]:
                cfg.update(json.loads(row["v"]))
            return {"ok": True, "global": cfg}

        if action == "global_update":
            """全局参数持久化并批量应用到所有基金，保存后即按新参数计算。"""
            fields = ("r0", "step", "nmax", "sell_ratio")
            sets, args = [], []
            for f in fields:
                if f in body:
                    sets.append(f + "=?")
                    args.append(body[f])
            if sets:
                conn.execute("UPDATE fs_funds SET " + ",".join(sets), args)
            row = conn.execute("SELECT v FROM fs_config WHERE k='global'").fetchone()
            cfg = {"r0": 0.10, "step": 0.02, "nmax": 5, "sell_ratio": "1/3"}
            if row and row["v"]:
                cfg.update(json.loads(row["v"]))
            for f in fields:
                if f in body:
                    cfg[f] = body[f]
            conn.execute("INSERT OR REPLACE INTO fs_config(k,v) VALUES('global',?)",
                         (json.dumps(cfg, ensure_ascii=False),))
            conn.commit()
            return {"ok": True, "updated": len(sets), "global": cfg}

        if action == "sell_list":
            code = str(body.get("code") or "")
            sql = "SELECT * FROM fs_sells" + (" WHERE code=?" if code else "") + " ORDER BY sell_date DESC, id DESC"
            rows = conn.execute(sql, (code,) if code else ()).fetchall()
            return {"ok": True, "rows": [dict(r) for r in rows]}

        if action == "toggle_clear":
            code = str(body.get("code") or "").strip()
            val = 1 if body.get("cleared") else 0
            conn.execute("UPDATE fs_funds SET cleared=? WHERE code=?", (val, code))
            conn.commit()
            return {"ok": True, "cleared": val}

        if action == "db_stats":
            return {"ok": True, "stats": fund_db.db_stats()}

        if action == "db_clean":
            tables = body.get("tables") or []
            if not isinstance(tables, list):
                return {"ok": False, "error": "tables 必须为数组"}
            return {"ok": True, "result": fund_db.db_clean(tables)}

        if action == "nav_series":
            code = str(body.get("code") or "")
            rows = conn.execute(
                "SELECT trade_date,nav,source,captured_at FROM fs_nav WHERE code=? ORDER BY trade_date DESC LIMIT 180",
                (code,)).fetchall()
            return {"ok": True, "rows": [dict(r) for r in rows]}

        if action == "explain_proxy":
            code = str(body.get("code") or "")
            row = _fund_row(conn, code)
            if not row:
                return {"ok": False, "error": "基金不存在"}
            payload = _funds_payload(ctx, conn)
            target = next((x for x in payload if x["code"] == code), None)
            return {"ok": True, "explain": engine.explain(target or dict(row), {})}

    return {"ok": False, "error": "未知动作 " + action}


def _parse_growth_pct(g):
    """接口涨跌幅统一换算为小数：'-0.9' / -0.9 / '-0.9%' -> -0.009；异常值返回 None。"""
    if g is None or g == "":
        return None
    try:
        v = float(str(g).strip().rstrip("%"))
    except (ValueError, TypeError):
        return None
    if abs(v) > 30:  # 明显异常，不采用
        return None
    return v / 100.0


def _funds_payload(ctx, conn):
    """返回全部基金 + 计算后的信号 + 最近一次估值/净值来源。"""
    today = datetime.now().strftime("%Y-%m-%d")
    # 卖出日净值公布后回填 fs_sells / fs_funds 的待定净值
    pending = conn.execute("SELECT id,code,sell_date FROM fs_sells WHERE nav IS NULL").fetchall()
    for s in pending:
        nv = conn.execute("SELECT nav FROM fs_nav WHERE code=? AND trade_date=?",
                          (s["code"], s["sell_date"])).fetchone()
        if nv and nv["nav"] is not None:
            conn.execute("UPDATE fs_sells SET nav=? WHERE id=?", (nv["nav"], s["id"]))
            conn.execute("UPDATE fs_funds SET base_nav=? WHERE code=? AND base_date=?",
                         (nv["nav"], s["code"], s["sell_date"]))
    if pending:
        conn.commit()
    funds = conn.execute("SELECT * FROM fs_funds ORDER BY code").fetchall()
    params = {}
    rows = []
    for f in funds:
        code = f["code"]
        navs = conn.execute(
            "SELECT trade_date,nav,source FROM fs_nav WHERE code=? ORDER BY trade_date DESC", (code,)).fetchall()
        series = [(r["trade_date"], r["nav"]) for r in navs]
        last_nav_date = navs[0]["trade_date"] if navs else None
        nav_source = navs[0]["source"] if navs else ""
        est = conn.execute(
            "SELECT * FROM fs_estimate WHERE code=? ORDER BY captured_at DESC LIMIT 1", (code,)).fetchone()
        # 最新净值相对前一交易日的涨跌幅（series 为日期倒序，0=最新，1=前一交易日）
        nav_change = None
        if len(series) >= 2 and series[0][1] is not None and series[1][1] not in (None, 0):
            nav_change = (series[0][1] - series[1][1]) / series[1][1]
        # 估值涨跌幅：优先用数据源返回的增长率（与基金页面一致，基准为估值日前一交易日净值）；
        # 源未返回时按"估值日前一交易日已公布净值"本地自算兜底，
        # 避免当日净值入库后误把当日净值当基准导致幅度变小。
        est_change = _parse_growth_pct(est["growth"]) if est else None
        if est_change is None and est and est["val"] is not None and navs:
            edate = (est["est_date"] or "")[:10]
            base_nav = None
            for r in navs:  # navs 已按 trade_date DESC
                if (not edate or r["trade_date"] < edate) and r["nav"] not in (None, 0):
                    base_nav = float(r["nav"])
                    break
            if base_nav:
                est_change = (float(est["val"]) - base_nav) / base_nav
        base = dict(f)
        base.update({
            "today": today,
            "nav_series": series,
            "last_nav_date": last_nav_date,
            "nav_change": nav_change,
            "estimate": est["val"] if est else None,
            "estimate_change": est_change,
            "estimate_date": est["est_date"] if est else None,
            "estimate_time": est["est_time"] if est else None,
            "estimate_captured_at": est["captured_at"] if est else None,
            "estimate_source": est["source"] if est else "",
            "nav_source": nav_source,
            "nav_page": fund_source.source_page(code, nav_source),
            "estimate_page": fund_source.estimate_page(code, est["source"] if est else ""),
            "sell_count": conn.execute("SELECT COUNT(*) c FROM fs_sells WHERE code=?", (code,)).fetchone()["c"],
        })
        rows.append(base)
    computed = engine.compute(rows, params)
    return computed


# ---------------- stream 动作 ----------------
def stream(action, body, ctx):
    _init(ctx)

    if action == "nav_fetch":
        codes = body.get("codes") or []
        days = int(body.get("days", 180))
        if not codes:
            with ctx["db"]() as conn:
                codes = [r["code"] for r in conn.execute("SELECT code FROM fs_funds")]
        total = len(codes)
        yield _sse({"type": "start", "total": total, "days": days})
        success = 0
        for i, code in enumerate(codes):
            # 缓存：只在当日已抓过且库内条数充足时跳过；
            # 但需确认接口最新净值日期未超过库内最新日期，否则净值刚更新会被旧缓存挡住
            with ctx["db"]() as conn:
                cnt = conn.execute("SELECT COUNT(*) c FROM fs_nav WHERE code=?", (code,)).fetchone()["c"]
                cached = conn.execute(
                    "SELECT MAX(captured_at) t FROM fs_nav WHERE code=?", (code,)).fetchone()["t"]
                local_latest = conn.execute(
                    "SELECT MAX(trade_date) d FROM fs_nav WHERE code=?", (code,)).fetchone()["d"]
            if cnt >= days and cached and str(cached)[:10] == datetime.now().strftime("%Y-%m-%d"):
                # 快速探测接口最新日期，若已更新则不跳过（兼容旧版 fund_source）
                probe = []
                probe_fn = getattr(fund_source, "fetch_nav_lsjz", None)
                if probe_fn:
                    try:
                        probe, _, _ = probe_fn(code, 3)
                    except Exception:
                        probe = None
                if probe is not None and (not probe or (local_latest and probe[0][0] <= str(local_latest)[:10])):
                    yield _sse({"type": "progress", "i": i + 1, "total": total, "code": code,
                                "status": "cached", "count": cnt, "latest": local_latest})
                    success += 1
                    continue
            rows, name, source = fund_source.fetch_nav(code, days)
            if rows:
                with ctx["db"]() as conn:
                    conn.executemany(
                        "INSERT OR REPLACE INTO fs_nav(code,trade_date,nav,source,captured_at) VALUES(?,?,?,?,?)",
                        [(code, d, v, source, _now(ctx)) for d, v in rows])
                    # 只保留最近 days 条，避免历史冗余累积
                    conn.execute(
                        "DELETE FROM fs_nav WHERE code=? AND trade_date NOT IN "
                        "(SELECT trade_date FROM fs_nav WHERE code=? ORDER BY trade_date DESC LIMIT ?)",
                        (code, code, days))
                    if name:
                        conn.execute("UPDATE fs_funds SET name=?,source=? WHERE code=?", (name, source, code))
                    conn.commit()
                st = "ok"
                success += 1
            else:
                st = "fail"
            yield _sse({"type": "progress", "i": i + 1, "total": total, "code": code,
                        "status": st, "count": len(rows), "source": source,
                        "latest": rows[0][0] if rows else None})
            if i < total - 1:
                time.sleep(0.3 + random.random() * 0.4)
        try:
            with ctx["db"]() as conn:
                payload = _funds_payload(ctx, conn)
            yield _sse({"type": "done", "ok": True, "success": success, "total": total,
                        "funds": payload})
        except Exception as e:
            yield _sse({"type": "error", "error": f"汇总结果失败：{type(e).__name__}: {e}"})
            yield _sse({"type": "done", "ok": False, "success": success, "total": total,
                        "error": f"汇总结果失败：{type(e).__name__}: {e}"})

    elif action == "estimate_fetch":
        with ctx["db"]() as conn:
            codes = [r["code"] for r in conn.execute("SELECT code FROM fs_funds")]
        total = len(codes)
        yield _sse({"type": "start", "total": total})
        success = 0
        for i, code in enumerate(codes):
            val, growth, edate, etime, source, ok = fund_source.fetch_estimate(code)
            if ok:
                with ctx["db"]() as conn:
                    conn.execute(
                        "INSERT INTO fs_estimate(code,val,growth,est_date,est_time,source,captured_at) VALUES(?,?,?,?,?,?,?)",
                        (code, val, growth, edate, etime, source, _now(ctx)))
                    conn.commit()
                st = "ok"
                success += 1
            else:
                st = "empty"
            yield _sse({"type": "progress", "i": i + 1, "total": total, "code": code,
                        "status": st, "value": val, "source": source})
            if i < total - 1:
                time.sleep(0.2 + random.random() * 0.3)
        # done 帧直接带上最新数据，前端可立即渲染，不依赖二次 GET
        try:
            with ctx["db"]() as conn:
                payload = _funds_payload(ctx, conn)
            yield _sse({"type": "done", "ok": True, "success": success, "total": total,
                        "funds": payload})
        except Exception as e:
            yield _sse({"type": "error", "error": f"汇总结果失败：{type(e).__name__}: {e}"})
            yield _sse({"type": "done", "ok": False, "success": success, "total": total,
                        "error": f"汇总结果失败：{type(e).__name__}: {e}"})

    else:
        yield _sse({"type": "error", "error": "未知流式动作 " + action})
        yield _sse({"type": "done", "ok": False, "success": 0, "total": 0,
                    "error": "未知流式动作 " + action})
