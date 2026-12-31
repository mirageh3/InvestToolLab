# -*- coding: utf-8 -*-
"""ROCE筛选器 - 后台任务管理器（模块单例，跨请求持续运行）。

主程序每次请求都会重新 exec routes.py，因此本模块通过 sys.modules 缓存为单例，
后台线程持有状态并直接读写 SQLite；刷新或关闭页面不影响后台抓取。
服务进程重启后，进度仍在数据库，点击「继续」即可断点续跑。
"""
import importlib.util
import sys
import threading
import time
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


rs_db = _load("rs_db")
rs_source = _load("rs_source")
rs_engine = _load("rs_engine")

_LOCK = threading.Lock()
_THREAD = None
_STOP = threading.Event()
_PAUSE = threading.Event()
_RUN_START = None
_DB_INIT = False


def _init_db(ctx):
    global _DB_INIT
    base = (ctx or {}).get("base") or str(_HERE.parent.parent)
    rs_db.set_db_path(str(Path(base) / "data" / "cb_strategy.db"))
    rs_db.init_tables()
    _DB_INIT = True


def _sleep(sec):
    """可被暂停/停止打断的随机间隔等待。"""
    end = time.time() + max(0.0, float(sec))
    while time.time() < end:
        if _STOP.is_set() or _PAUSE.is_set():
            return
        time.sleep(min(0.4, max(0.0, end - time.time())))


def _sync_counts(status=None, message=None, **extra):
    with rs_db.db() as conn:
        c = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM rs_stocks GROUP BY status").fetchall()}
    fields = {
        "total": sum(c.values()), "done": c.get("done", 0),
        "ok": c.get("done", 0), "failed": c.get("failed", 0),
        "na": c.get("na", 0), "updated_at": rs_source.now_str(),
    }
    if status:
        fields["status"] = status
    if message is not None:
        fields["message"] = message
    fields.update(extra)
    rs_db.update_task(**fields)


def _next_stock():
    with rs_db.db() as conn:
        r = conn.execute(
            "SELECT code,secucode,name,market,status FROM rs_stocks "
            "WHERE status='pending' ORDER BY code LIMIT 1").fetchone()
    return dict(r) if r else None


def _refresh_pe():
    try:
        rows, trade_date = rs_source.fetch_pe_snapshot(rs_db.get_params())
        if rows:
            rs_db.save_pe(rows, rs_source.now_str())
            _sync_counts(message="后台抓取中 · PE快照 %s（%d 只）" % (trade_date, len(rows)))
            return len(rows), trade_date
        return 0, "接口未返回估值数据"
    except Exception as e:
        return 0, str(e)[:120]


def refresh_pe(ctx):
    _init_db(ctx)
    n, info = _refresh_pe()
    return {"ok": bool(n), "count": n, "trade_date": info, **status()}


def _run():
    global _RUN_START
    _RUN_START = time.time()
    p = rs_db.get_params()
    retry_round = 0
    _sync_counts(status="running", message="后台抓取中，刷新或关闭页面不影响运行",
                 started_at=rs_source.now_str(), finished_at=None)
    _refresh_pe()
    while not _STOP.is_set():
        if _PAUSE.is_set():
            _sync_counts(status="paused", message="已暂停，可点击「继续」断点续跑",
                         current_code=None, current_name=None, finished_at=rs_source.now_str())
            return
        stock = _next_stock()
        if not stock:
            with rs_db.db() as conn:
                nf = conn.execute("SELECT COUNT(*) FROM rs_stocks WHERE status='failed'").fetchone()[0]
            if nf and retry_round < 2 and not _STOP.is_set() and not _PAUSE.is_set():
                retry_round += 1
                with rs_db.db() as conn:
                    conn.execute("UPDATE rs_stocks SET status='pending',error=NULL WHERE status='failed'")
                    conn.commit()
                _sync_counts(message="第 %d 轮自动重跑 %d 只失败标的" % (retry_round, nf))
                continue
            _sync_counts(status="finished", message="全量抓取完成",
                         current_code=None, current_name=None, finished_at=rs_source.now_str())
            return
        try:
            rs_db.update_task(current_code=stock["code"], current_name=stock["name"],
                              updated_at=rs_source.now_str())
        except Exception:
            pass
        rs_source.random_delay(p.get("min_delay", 2.0), p.get("max_delay", 4.5), _sleep)
        if _STOP.is_set() or _PAUSE.is_set():
            continue
        try:
            rows = rs_source.fetch_financial(stock["secucode"], p, _sleep)
            if rows:
                rs_db.save_financial(stock["code"], rows)
                usable = any(r.get("operate_profit") is not None
                             and r.get("total_assets") is not None
                             and r.get("current_liab") is not None for r in rows)
                if usable and rs_engine.has_recent_annual(rs_engine.compute(rows)):
                    rs_db.mark_stock(stock["code"], "done", rs_source.now_str())
                elif usable:
                    rs_db.mark_stock(stock["code"], "delisted", rs_source.now_str(),
                                     "近2年无年报（疑似退市/长期停牌）")
                else:
                    rs_db.mark_stock(stock["code"], "na", rs_source.now_str(), "无通用企业完整报表")
            else:
                rs_db.mark_stock(stock["code"], "na", rs_source.now_str(), "无财务数据")
        except Exception as e:
            rs_db.mark_stock(stock["code"], "failed", rs_source.now_str(), str(e)[:180])
        _sync_counts()
    if _STOP.is_set():
        _sync_counts(status="stopped", message="已停止，可点击「继续」断点续跑",
                     current_code=None, current_name=None, finished_at=rs_source.now_str())


def _purge_stale():
    """扫描已有财务缓存，把近2年无年报的标的标记为 delisted 并清理其失败日志。"""
    with rs_db.db() as conn:
        fin = {}
        for r in conn.execute("SELECT * FROM rs_financial").fetchall():
            fin.setdefault(r["code"], []).append(dict(r))
        known = {r["code"] for r in conn.execute(
            "SELECT code FROM rs_stocks WHERE status!='delisted'").fetchall()}
    stale = [c for c in fin if c in known
             and not rs_engine.has_recent_annual(rs_engine.compute(fin[c]))]
    if stale:
        rs_db.mark_delisted(stale, rs_source.now_str())
    return len(stale)


def is_alive():
    return _THREAD is not None and _THREAD.is_alive()


def status(ctx=None):
    if ctx:
        _init_db(ctx)
    t = rs_db.task_row()
    with rs_db.db() as conn:
        counts = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM rs_stocks GROUP BY status").fetchall()}
    total = sum(counts.values())
    done = counts.get("done", 0) + counts.get("na", 0) + counts.get("failed", 0)
    elapsed = (time.time() - _RUN_START) if is_alive() and _RUN_START else None
    eta = None
    if elapsed and done > 0 and total > done:
        eta = elapsed / done * (total - done)
    return {
        "ok": True, "task": t, "counts": counts,
        "total": total, "done": done, "pending": counts.get("pending", 0),
        "ok_count": counts.get("done", 0), "failed": counts.get("failed", 0),
        "na": counts.get("na", 0), "delisted": counts.get("delisted", 0),
        "active_total": total - counts.get("delisted", 0),
        "worker_alive": is_alive(),
        "elapsed_sec": round(elapsed, 1) if elapsed is not None else None,
        "eta_sec": round(eta, 1) if eta is not None else None,
        "params": rs_db.get_params(),
    }


def ensure_universe(ctx, force=False):
    _init_db(ctx)
    with rs_db.db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM rs_stocks").fetchone()[0]
        legacy = conn.execute(
            "SELECT COUNT(*) FROM rs_stocks WHERE industry IS NULL OR industry=''").fetchone()[0]
    if n and not force and not legacy:
        return n
    rows = rs_source.fetch_stock_universe(rs_db.get_params())
    rs_db.save_universe(rows, rs_source.now_str())
    return len(rows)


def start(ctx, reset=False, reset_financial=False):
    with _LOCK:
        _init_db(ctx)
        if is_alive():
            return status()
        if reset:
            rs_db.reset_progress(include_financial=reset_financial)
        try:
            n = ensure_universe(ctx, force=False)
        except Exception as e:
            _sync_counts(status="idle", message="获取全量A股名单失败：" + str(e)[:120])
            return {"ok": False, "error": "获取全量A股名单失败：" + str(e)[:120]}
        if not n:
            return {"ok": False, "error": "未能获取全量A股名单"}
        _purge_stale()
        _STOP.clear()
        _PAUSE.clear()
        _sync_counts(status="running", message="正在启动后台抓取…",
                     started_at=rs_source.now_str(), finished_at=None)
        global _THREAD
        _THREAD = threading.Thread(target=_run, name="roce_screener_worker", daemon=True)
        _THREAD.start()
        return status()


def resume(ctx):
    with _LOCK:
        _init_db(ctx)
        if is_alive():
            return status()
        _purge_stale()
        _STOP.clear()
        _PAUSE.clear()
        _sync_counts(status="running", message="继续断点续跑…", finished_at=None)
        global _THREAD
        _THREAD = threading.Thread(target=_run, name="roce_screener_worker", daemon=True)
        _THREAD.start()
        return status()


def pause():
    with _LOCK:
        if not is_alive():
            t = rs_db.task_row()
            if t.get("status") == "running":
                _sync_counts(status="paused", message="已暂停（进程重启），可点击继续",
                             finished_at=rs_source.now_str())
            return status()
        _PAUSE.set()
        _sync_counts(status="paused", message="正在暂停，可点击「继续」断点续跑")
        return status()


def stop():
    with _LOCK:
        if not is_alive():
            t = rs_db.task_row()
            if t.get("status") in ("running", "paused"):
                _sync_counts(status="stopped", message="已停止，可点击继续断点续跑",
                             current_code=None, current_name=None, finished_at=rs_source.now_str())
            return status()
        _PAUSE.clear()
        _STOP.set()
        return status()
