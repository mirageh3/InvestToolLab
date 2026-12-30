# -*- coding: utf-8 -*-
"""红利类指数技术买卖点 - 通用路由插件。

handle(action, body, ctx) -> dict
stream(action, body, ctx) -> generator
ctx 提供：db/log_error/now_str/base/data_dir/folder
"""
import datetime
import importlib.util
import json
import re
import random
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load_local(name):
    """以唯一模块名加载同目录模块，避免与其他插件的 engine.py 在 sys.modules 中撞名。"""
    path = _HERE / (name + ".py")
    spec = importlib.util.spec_from_file_location("dts_plugin_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dts_db = _load_local("dts_db")
dts_source = _load_local("dts_source")
engine = _load_local("dts_engine")
dts_etf = _load_local("dts_etf")


def _init(ctx):
    if ctx.get("base"):
        db_path = Path(ctx["base"]) / "data" / "cb_strategy.db"
        dts_db.set_db_path(str(db_path))
    dts_db.init_tables()
    # 校正历史错名（000151 为「上国红利」，不覆盖用户自定义名称）
    with dts_db.db() as conn:
        conn.execute("UPDATE dts_indices SET name='上国红利' WHERE code='000151' AND name='上证红利'")
        conn.commit()


def _sse(obj):
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


def _now(ctx):
    fn = ctx.get("now_str")
    try:
        if callable(fn):
            return str(fn())
        if fn:
            return str(fn)
    except Exception:
        pass
    return dts_source.now_bjt().strftime("%Y-%m-%d %H:%M:%S")


def _params(ctx):
    return engine.normalize_params(dts_db.get_config("params", engine.default_params()))


def _fund_row(conn, code):
    return conn.execute("SELECT * FROM dts_indices WHERE code=?", (code,)).fetchone()


def _save_quote(ctx, code, price, source):
    """成功取到的当日现价写入轻量缓存，供限频时兜底。"""
    today = dts_source.now_bjt().strftime("%Y%m%d")
    with dts_db.db() as conn:
        conn.execute("INSERT OR REPLACE INTO dts_quote VALUES(?,?,?,?,?)",
                     (code, today, float(price), source,
                      dts_source.now_bjt().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()


def _cached_quote(ctx, code, last_close):
    """取当日已成功获取的现价；与最新收盘相同则不作为额外时点。"""
    today = dts_source.now_bjt().strftime("%Y%m%d")
    with dts_db.db() as conn:
        r = conn.execute("SELECT * FROM dts_quote WHERE code=? AND trade_date=?",
                         (code, today)).fetchone()
    if r and r["price"] is not None:
        px = float(r["price"])
        if last_close is None or abs(px / float(last_close) - 1) > 1e-6:
            return px, "当日现价缓存", (str(r["captured_at"]))[11:16]
    return None, "", ""


def _is_csi(code):
    c = str(code or "").upper()
    return not (c.startswith(("000", "001", "002", "399", "HSH"))
                or c in ("HSI", "HSCEI", "HSTECH"))


def _load_series(ctx, code, params=None, batch_quote=None):
    """读取缓存日线，按参数叠加实时价（日内价不落盘）。batch_quote 为批量接口结果。"""
    p = params or _params(ctx)
    with dts_db.db() as conn:
        rows = conn.execute(
            "SELECT trade_date,close FROM dts_kline WHERE code=? ORDER BY trade_date",
            (code,)).fetchall()
    cached = {r["trade_date"]: float(r["close"]) for r in rows if r["close"] is not None}
    dates = sorted(cached)
    closes = [cached[d] for d in dates]
    if not dates:
        return [], [], None, "未抓取K线"
    today = dts_source.now_bjt().strftime("%Y%m%d")
    price_info = None
    note = "本地缓存"
    use_rt = bool(p["use_realtime"]) and dts_source.trading_phase()[0]
    if use_rt:
        if batch_quote and batch_quote[0] is not None:
            px, src, tm = batch_quote
        else:
            px, src, tm = dts_source.fetch_realtime(code, closes[-1] if closes else None,
                                                    p["max_dev"])
        if px is None:
            px, src, tm = _cached_quote(ctx, code, closes[-1] if closes else None)
        if px is not None:
            dates = [d for d in dates if d < today]
            closes = [cached[d] for d in dates]
            dates.append(today)
            closes.append(px)
            phase = dts_source.trading_phase()[1]
            pnote = (src + " " + tm) if src == "当日现价缓存" else (
                ("日内实时价 " + tm) if dts_source.now_bjt().hour < 15 else ("当日收盘 " + tm))
            price_info = {"value": px, "date": today, "source": src,
                          "note": pnote, "phase": phase}
            note = pnote if src == "当日现价缓存" else "%s · %s" % (src, pnote)
            if src != "当日现价缓存":
                _save_quote(ctx, code, px, src)
        else:
            price_info = {"value": closes[-1] if closes else None,
                          "date": dates[-1] if dates else None,
                          "source": "最新收盘", "note": src or "实时源不可达",
                          "phase": dts_source.trading_phase()[1]}
            note = "实时源不可达，用最新收盘" + ("（%s）" % src if src else "")
    elif dates:
        price_info = {"value": closes[-1], "date": dates[-1], "source": "最新收盘",
                      "note": "收盘 %s-%s" % (dates[-1][4:6], dates[-1][6:8]),
                      "phase": dts_source.trading_phase()[1]}
        note = "最新收盘"
    return dates, closes, price_info, note


def _load_series_cached(ctx, code, params=None):
    """只读本地缓存（日K + 当日现价缓存），不发任何外部请求，用于首屏秒开。"""
    p = params or _params(ctx)
    today = dts_source.now_bjt().strftime("%Y%m%d")
    with dts_db.db() as conn:
        rows = conn.execute(
            "SELECT trade_date,close FROM dts_kline WHERE code=? ORDER BY trade_date",
            (code,)).fetchall()
        q = conn.execute("SELECT * FROM dts_quote WHERE code=? AND trade_date=?",
                         (code, today)).fetchone()
    cached = {r["trade_date"]: float(r["close"]) for r in rows if r["close"] is not None}
    dates = sorted(cached)
    closes = [cached[d] for d in dates]
    if not dates:
        return [], [], None, "未抓取K线"
    phase = dts_source.trading_phase()[1]
    if q and q["price"] is not None:
        px = float(q["price"])
        if abs(px - closes[-1]) > 1e-6:
            dates = [d for d in dates if d < today]
            closes = [cached[d] for d in dates]
            dates.append(today)
            closes.append(px)
            note = "当日现价缓存 " + str(q["captured_at"])[11:16]
            return dates, closes, {"value": px, "date": today, "source": "当日现价缓存",
                                   "note": note, "phase": phase}, note
    note = "收盘 %s-%s" % (dates[-1][4:6], dates[-1][6:8])
    return dates, closes, {"value": closes[-1], "date": dates[-1], "source": "最新收盘",
                           "note": note, "phase": phase}, note


def _payload(ctx, with_quotes=True):
    """总览数据：全部跟踪指数 + 各档线位/距离/达成情况。
    with_quotes=False 时只读本地缓存，不触发任何外部请求（首屏秒开）。
    """
    p = _params(ctx)
    use_rt, phase = dts_source.trading_phase()
    with dts_db.db() as conn:
        rows = conn.execute("SELECT * FROM dts_indices ORDER BY code").fetchall()
        last = conn.execute(
            "SELECT k.code, k.close FROM dts_kline k JOIN "
            "(SELECT code, MAX(trade_date) d FROM dts_kline GROUP BY code) m "
            "ON k.code=m.code AND k.trade_date=m.d").fetchall()
    last_closes = {r["code"]: float(r["close"]) for r in last if r["close"] is not None}
    # 中证系批量一次请求取全，避免逐只请求触发东财限频
    batch = {}
    if with_quotes and use_rt and p["use_realtime"]:
        csi_codes = [f["code"] for f in rows if _is_csi(f["code"])]
        batch = dts_source.fetch_quotes_batch(csi_codes, last_closes, p["max_dev"])
    indices = []
    for f in rows:
        code = f["code"]
        if with_quotes:
            dates, closes, price_info, note = _load_series(ctx, code, p, batch.get(code))
        else:
            dates, closes, price_info, note = _load_series_cached(ctx, code, p)
        res = engine.compute(dates, closes, p, price_info)
        cnt = len(dates)
        indices.append({
            "code": code, "name": f["name"], "added_at": f["added_at"],
            "price": res["price"]["value"] if res["price"] else None,
            "price_info": res["price"],
            "price_date": res["price"]["date"] if res["price"] else None,
            "lines": res["lines"], "triggered": res["triggered"],
            "week_count": len(engine.weekly_series(dates, closes)[0]) if dates else 0,
            "day_count": cnt, "source": note,
            "data_ok": cnt >= 250,
            "page_url": dts_source.page_url(code),
            "official_url": dts_source.official_url(code),
        })
    return {"indices": indices, "params": p, "phase": phase,
            "use_realtime": use_rt and p["use_realtime"],
            "updated_at": _now(ctx)}


def _fetch_one(ctx, code, force=False):
    """抓单只指数历史日K，增量 + 官网补早年历史。返回(状态, 条数, 最新日期, 来源说明)。"""
    p = _params(ctx)
    with dts_db.db() as conn:
        rows = conn.execute("SELECT trade_date,close FROM dts_kline WHERE code=? ORDER BY trade_date",
                            (code,)).fetchall()
    cached = {r["trade_date"]: float(r["close"]) for r in rows if r["close"] is not None}
    today = dts_source.now_bjt().strftime("%Y%m%d")
    min_year = 2007
    # 国证 980 系缓存不足 1800 天时直接拉全区间，东财一通即可补齐 350 周预热
    full_range = code.startswith("980") and len(cached) < 1800
    if cached and not force and not full_range:
        oldest = min(cached)
        try:
            d = datetime.datetime.strptime(oldest, "%Y%m%d") - datetime.timedelta(days=90)
            em_start = d.strftime("%Y%m%d")
        except Exception:
            em_start = "20150101"
    else:
        em_start = "20150101"

    em_rows, name = dts_source.fetch_kline_em(code, em_start, today)
    srcs = []
    if em_rows:
        clean = dts_source.clean_rows(em_rows)
        cached.update(clean)
        srcs.append("东财日K(+%d)" % len(clean))
    if not cached:
        tx = dts_source.fetch_kline_tencent(code)
        if tx:
            cached.update(dts_source.clean_rows(tx))
            srcs.append("腾讯日K(%d)" % len(tx))
    # 国证 980/399 系：国证官网日K（权威全历史，实测 980092 共 3394 条，350 周预热充足）
    if code.startswith(("980", "399")) and len(cached) < 1800:
        cn = dts_source.fetch_kline_cnindex(code)
        if cn:
            before = len(cached)
            cached.update(dts_source.clean_rows(cn))
            if len(cached) > before:
                srcs.append("国证官网(+%d)" % (len(cached) - before))
    # 国证 980 系：东财与官网均不可达时用新浪日K兜底
    if (not cached or len(cached) < 200) and code.startswith("980"):
        sn = dts_source.fetch_kline_sina(code)
        if sn:
            before = len(cached)
            cached.update(dts_source.clean_rows(sn))
            if len(cached) > before:
                srcs.append("新浪日K(%d)" % (len(cached) - before))
    # 350 周线需要约 7 年历史；缓存为空、偏短或明显滞后时用中证官网补历史
    # 国证 980 系与恒生系无中证官网数据，跳过
    latest_cached = max(cached) if cached else ""
    cutoff = (datetime.date.today() - datetime.timedelta(days=15)).strftime("%Y%m%d")
    stale = (not latest_cached) or latest_cached < cutoff
    need_official = (not code.upper().startswith("HSH")
                     and not code.startswith(("980", "399"))
                     and (force or len(cached) < 1800 or stale)
                     and (not cached or min(cached) > "20150101"))
    if need_official:
        end_y = int(today[:4])
        cur_y = int(min(cached)[:4]) if cached else 2016
        start_y = max(2005, cur_y - 1)
        y = start_y
        while y <= end_y:
            y2 = min(y + 2, end_y)
            # 该区间缓存已覆盖足够交易日则跳过，避免重复请求官网
            have = sum(1 for d in cached if ("%d0101" % y) <= d <= ("%d1231" % y2))
            if have < (y2 - y + 1) * 180:
                off = dts_source.fetch_kline_csindex(code, "%d0101" % y, "%d1231" % y2)
                if off:
                    clean_off = dts_source.clean_rows(off)
                    before = len(cached)
                    cached.update(clean_off)
                    if len(cached) > before:
                        srcs.append("中证官网(+%d)" % (len(cached) - before))
                time.sleep(0.3)
            y = y2 + 1
    if not cached:
        return "fail", 0, None, "接口无数据"
    # 15:00 前当日为盘中运行值，不落盘，避免污染收盘缓存
    intraday = dts_source.now_bjt().hour < 15
    dates = sorted(d for d in cached if not (intraday and d == today))
    if not dates:  # 仅取到当日运行值时保底写入，避免库内 0 条
        dates = sorted(cached)
    with dts_db.db() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO dts_kline(code,trade_date,close) VALUES(?,?,?)",
            [(code, d, cached[d]) for d in dates])
        if name:
            conn.execute("UPDATE dts_indices SET name=? WHERE code=? AND (name='' OR name IS NULL)",
                         (name, code))
        conn.commit()
    latest = max(cached)
    return "ok", len(dates), latest, "+".join(srcs) or "本地缓存"


def _etf_map_row(conn, index_code):
    return conn.execute("SELECT * FROM dts_etf_map WHERE index_code=?",
                        (index_code,)).fetchone()


def _etf_payload(ctx, row, force=False):
    """读取/计算指定指数绑定的 ETF 股息率；row 为 dts_etf_map 记录。"""
    if not row or not row["etf_code"]:
        return {"ok": True, "bound": False}
    code = row["etf_code"]
    divs = dts_etf.load_dividends(dts_db.db, code)
    note = "东财 F10 分红送配（缓存）"
    if force or not divs:
        ok, auto_name, fresh, note = dts_etf.fetch_dividends(code)
        if not ok:
            return {"ok": False, "bound": True, "etf_code": code, "error": note}
        divs = fresh
        dts_etf.save_dividends(dts_db.db, code, fresh)
        if auto_name and not row["etf_name"]:
            with dts_db.db() as conn:
                conn.execute("UPDATE dts_etf_map SET etf_name=? WHERE index_code=?",
                             (auto_name, row["index_code"]))
                conn.commit()
            row = dict(row)
            row["etf_name"] = auto_name
    q = dts_etf.fetch_quote(code)
    now = dts_source.now_bjt()
    today = now.strftime("%Y-%m-%d")
    if q:
        with dts_db.db() as conn:
            conn.execute("UPDATE dts_etf_map SET last_price=?, price_at=? WHERE index_code=?",
                         (q["price"], now.strftime("%Y-%m-%d %H:%M"), row["index_code"]))
            conn.commit()
    else:
        cached_px = row["last_price"] if (row["price_at"] or "").startswith(today) else None
        q = ({"price": cached_px, "name": row["etf_name"] or "",
              "source": "当日现价缓存", "time": row["price_at"] or ""} if cached_px else None)
    calc = dts_etf.compute_yield(divs, q["price"] if q else None,
                                 avg_start=row["avg_start"], avg_end=row["avg_end"])
    return {"ok": True, "bound": True, "index_code": row["index_code"],
            "etf_code": code,
            "etf_name": row["etf_name"] or (q or {}).get("name") or code,
            "quote": q, "dividend_note": note,
            "avg_start": row["avg_start"], "avg_end": row["avg_end"],
            "yield": calc}


def handle(action, body, ctx):
    _init(ctx)
    if action == "suggest":
        return {"ok": True, "rows": dts_source.suggest(body.get("key", ""))}

    if action == "catalog":
        return {"ok": True, "rows": [{"code": c, "name": n}
                                     for c, n in dts_source.INDEX_CATALOG[:10]]}

    with dts_db.db() as conn:
        if action == "indices_list":
            # 首屏秒开：只读本地缓存，不请求外部行情；前端随后异步刷新实时价
            return {"ok": True, **_payload(ctx, with_quotes=False)}

        if action == "indices":
            return {"ok": True, **_payload(ctx)}

        if action == "index_add":
            code = dts_source.normalize_code(body.get("code"))
            name = str(body.get("name") or "").strip()
            valid = bool(re.fullmatch(r"\d{6}|[A-Z]{1,4}\d{4,6}", code)
                         or code.startswith("HSH")
                         or code in ("HSI", "HSCEI", "HSTECH"))
            if not code or not valid:
                return {"ok": False, "error": "指数代码格式不正确（支持 000922 / H30270 / 980092 / HSHYLV 等）"}
            if _fund_row(conn, code):
                return {"ok": False, "error": "该指数已在跟踪列表中"}
            # 先校验接口能否取到数据
            rows, disp = dts_source.fetch_kline_em(
                code, (dts_source.now_bjt() - datetime.timedelta(days=90)).strftime("%Y%m%d"))
            if not rows:
                rows = dts_source.fetch_kline_tencent(code, 60)
            known = any(c == code for c, _ in dts_source.INDEX_CATALOG)
            if not rows and not known and not body.get("force"):
                return {"ok": False, "error": "接口未查到该指数数据，请核对代码"}
            if not name:
                name = disp or next((n for c, n in dts_source.INDEX_CATALOG if c == code), code)
            conn.execute("INSERT INTO dts_indices(code,name,added_at) VALUES(?,?,?)",
                         (code, name, _now(ctx)))
            conn.commit()
            st, cnt, latest, src = _fetch_one(ctx, code)
            return {"ok": True, "code": code, "name": name,
                    "fetch": st, "count": cnt, "latest": latest, "source": src}

        if action == "load_defaults":
            # 只入库、不在这里抓历史K线，保证清单即刻可见；
            # 前端入库后立即刷新清单，再触发 kline_fetch 批量抓取
            added = []
            for c, n in dts_source.INDEX_CATALOG[:10]:
                if _fund_row(conn, c):
                    continue
                conn.execute("INSERT INTO dts_indices(code,name,added_at) VALUES(?,?,?)",
                             (c, n, _now(ctx)))
                added.append(c)
            conn.commit()
            return {"ok": True, "added": added, "payload": _payload(ctx)}

        if action == "index_delete":
            code = dts_source.normalize_code(body.get("code"))
            conn.execute("DELETE FROM dts_indices WHERE code=?", (code,))
            conn.execute("DELETE FROM dts_kline WHERE code=?", (code,))
            conn.execute("DELETE FROM dts_etf_map WHERE index_code=?", (code,))
            conn.commit()
            return {"ok": True}

        if action == "index_update":
            code = dts_source.normalize_code(body.get("code"))
            conn.execute("UPDATE dts_indices SET name=? WHERE code=?", (body.get("name"), code))
            conn.commit()
            return {"ok": True}

        if action == "params_get":
            return {"ok": True, "params": _params(ctx),
                    "phase": dts_source.trading_phase()[1]}

        if action == "params_update":
            p = engine.normalize_params(body.get("params") or body)
            dts_db.set_config("params", p)
            return {"ok": True, "params": p, "payload": _payload(ctx)}

        if action == "detail":
            code = dts_source.normalize_code(body.get("code"))
            row = _fund_row(conn, code)
            if not row:
                return {"ok": False, "error": "指数不存在"}
            p = _params(ctx)
            dates, closes, price_info, note = _load_series(ctx, code, p)
            res = engine.compute(dates, closes, p, price_info)
            return {"ok": True, "code": code, "name": row["name"],
                    "price_info": res["price"], "source": note,
                    "lines": res["lines"], "weekly": res["weekly"],
                    "markers": res["markers"], "triggered": res["triggered"],
                    "params": p, "explain": engine.explain(dates, closes, p),
                    "day_count": len(dates),
                    "page_url": dts_source.page_url(code),
                    "official_url": dts_source.official_url(code),
                    "etf": _etf_payload(ctx, _etf_map_row(conn, code))}

        if action in ("etf_get", "etf_refresh", "etf_set", "etf_clear", "etf_range"):
            idx = dts_source.normalize_code(body.get("index_code") or body.get("code"))
            if not idx or not _fund_row(conn, idx):
                return {"ok": False, "error": "请先选择已跟踪的指数"}
            if action == "etf_clear":
                conn.execute("DELETE FROM dts_etf_map WHERE index_code=?", (idx,))
                conn.commit()
                return {"ok": True, "bound": False, "index_code": idx}
            if action == "etf_set":
                etf_code = dts_source.normalize_code(body.get("etf_code"))
                if not re.fullmatch(r"\d{6}", etf_code):
                    return {"ok": False, "error": "ETF 代码应为 6 位数字，如 510880"}
                ok, auto_name, rows, note = dts_etf.fetch_dividends(etf_code)
                if not ok:
                    return {"ok": False, "error": note}
                etf_name = str(body.get("etf_name") or "").strip() or auto_name or etf_code
                today = dts_source.now_bjt().date()
                def_start = dts_etf.minus_years(today, 3).isoformat()
                def_end = today.isoformat()
                q = dts_etf.fetch_quote(etf_code)
                conn.execute(
                    "INSERT OR REPLACE INTO dts_etf_map"
                    "(index_code,etf_code,etf_name,avg_start,avg_end,last_price,price_at,updated_at)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (idx, etf_code, etf_name, def_start, def_end,
                     q["price"] if q else None,
                     dts_source.now_bjt().strftime("%Y-%m-%d %H:%M") if q else None,
                     _now(ctx)))
                conn.commit()
                dts_etf.save_dividends(dts_db.db, etf_code, rows)
                return _etf_payload(ctx, _etf_map_row(conn, idx))
            row = _etf_map_row(conn, idx)
            if not row or not row["etf_code"]:
                return {"ok": True, "bound": False, "index_code": idx}
            if action == "etf_range":
                s = str(body.get("start") or "").strip()
                e = str(body.get("end") or "").strip()
                try:
                    datetime.date.fromisoformat(s[:10])
                    datetime.date.fromisoformat(e[:10])
                except Exception:
                    return {"ok": False, "error": "日期格式应为 YYYY-MM-DD"}
                if s[:10] >= e[:10]:
                    return {"ok": False, "error": "开始日期必须早于结束日期"}
                conn.execute("UPDATE dts_etf_map SET avg_start=?, avg_end=?, updated_at=? "
                             "WHERE index_code=?", (s[:10], e[:10], _now(ctx), idx))
                conn.commit()
                row = _etf_map_row(conn, idx)
            return _etf_payload(ctx, row, force=(action == "etf_refresh"))

        if action == "db_stats":
            return {"ok": True, "stats": dts_db.db_stats(),
                    "whitelist": sorted(dts_db.CLEAN_WHITELIST)}

        if action == "db_clean":
            tables = body.get("tables") or []
            if not isinstance(tables, list):
                return {"ok": False, "error": "tables 必须为数组"}
            return {"ok": True, "result": dts_db.db_clean(tables)}

        if action == "source_info":
            return {"ok": True, "phase": dts_source.trading_phase()[1],
                    "sources": [
                        ["历史日K（主）", "东财 push2his kline/get", "全市场指数，beg/end 精确区间"],
                        ["历史日K（补早年）", "中证指数官网 index-perf", "中证/上证系全历史，补 350 周预热"],
                        ["历史日K（备份）", "腾讯日K kline/kline", "仅沪市 000 系与深市 399 系"],
                        ["实时价（沪市）", "腾讯 qt.gtimg.cn", "s_sh / s_sz 前缀"],
                        ["实时价（中证系）", "东财 push2 stock/get", "带偏离校验，防串线脏数据"],
                        ["实时价（恒生系）", "新浪 hq.sinajs.cn", "rt_hk 前缀"],
                        ["ETF 分红明细", "东财天天基金 F10 fhsp_{code}.html",
                         "静态直出，每10份派现金，按除息日归集"],
                        ["ETF 现价", "腾讯 qt.gtimg.cn（新浪/东财兜底）",
                         "sh/sz 前缀，股息率分母"],
                    ]}

    return {"ok": False, "error": "未知动作 " + action}


def stream(action, body, ctx):
    _init(ctx)
    if action == "kline_fetch":
        codes = body.get("codes") or []
        force = bool(body.get("force"))
        if not codes:
            with dts_db.db() as conn:
                codes = [r["code"] for r in conn.execute("SELECT code FROM dts_indices ORDER BY code")]
        total = len(codes)
        yield _sse({"type": "start", "total": total, "force": force})
        success = 0
        for i, code in enumerate(codes):
            try:
                st, cnt, latest, src = _fetch_one(ctx, code, force)
                if st == "ok":
                    success += 1
            except Exception as e:
                st, cnt, latest, src = "fail", 0, None, "%s: %s" % (type(e).__name__, e)
            yield _sse({"type": "progress", "i": i + 1, "total": total, "code": code,
                        "status": st, "count": cnt, "latest": latest, "source": src})
            if i < total - 1:
                time.sleep(0.4 + random.random() * 0.3)
        try:
            yield _sse({"type": "done", "ok": True, "success": success, "total": total,
                        "payload": _payload(ctx)})
        except Exception as e:
            yield _sse({"type": "error", "error": "汇总失败：%s" % e})
            yield _sse({"type": "done", "ok": False, "success": success, "total": total,
                        "error": "汇总失败：%s" % e})

    elif action == "refresh_quotes":
        # 一次批量取全，避免逐只请求被东财限频
        try:
            payload = _payload(ctx)
        except Exception as e:
            yield _sse({"type": "error", "error": "汇总失败：%s" % e})
            yield _sse({"type": "done", "ok": False, "success": 0, "total": 0,
                        "error": "汇总失败：%s" % e})
            return
        rows = payload["indices"]
        total = len(rows)
        yield _sse({"type": "start", "total": total})
        success = sum(1 for x in rows if x.get("price") is not None)
        for i, x in enumerate(rows):
            info = x.get("price_info") or {}
            yield _sse({"type": "progress", "i": i + 1, "total": total, "code": x["code"],
                        "status": "ok" if x.get("price") is not None else "fail",
                        "value": x.get("price"), "source": info.get("source", ""),
                        "note": x.get("source", "")})
        yield _sse({"type": "done", "ok": True, "success": success, "total": total,
                    "payload": payload})
    else:
        yield _sse({"type": "error", "error": "未知流式动作 " + action})
        yield _sse({"type": "done", "ok": False, "success": 0, "total": 0,
                    "error": "未知流式动作 " + action})
