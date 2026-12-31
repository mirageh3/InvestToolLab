# -*- coding: utf-8 -*-
"""ROCE筛选器 - 数据层（与主程序共用 data/cb_strategy.db）。"""
import contextlib
import json
import sqlite3
from pathlib import Path

DB_PATH = None
CLEAN_WHITELIST = {"rs_financial", "rs_pe"}


def set_db_path(path):
    global DB_PATH
    DB_PATH = str(path)


@contextlib.contextmanager
def db():
    if not DB_PATH:
        raise RuntimeError("数据库路径未初始化")
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_tables():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rs_config (
                key TEXT PRIMARY KEY,
                value TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rs_stocks (
                code TEXT PRIMARY KEY,
                secucode TEXT,
                name TEXT,
                market TEXT,
                status TEXT DEFAULT 'pending',
                error TEXT,
                updated_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rs_financial (
                code TEXT,
                report_date TEXT,
                operate_profit REAL,
                total_assets REAL,
                current_liab REAL,
                PRIMARY KEY(code, report_date)
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rs_task (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                status TEXT DEFAULT 'idle',
                total INTEGER DEFAULT 0,
                done INTEGER DEFAULT 0,
                ok INTEGER DEFAULT 0,
                failed INTEGER DEFAULT 0,
                na INTEGER DEFAULT 0,
                current_code TEXT,
                current_name TEXT,
                message TEXT,
                started_at TEXT,
                updated_at TEXT,
                finished_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rs_pe (
                code TEXT PRIMARY KEY,
                trade_date TEXT,
                close_price REAL,
                pe_static REAL,
                pe_ttm REAL,
                fetched_at TEXT
            )""")
        conn.execute("INSERT OR IGNORE INTO rs_task(id, status, message) VALUES(1, 'idle', '尚未启动')")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(rs_stocks)").fetchall()}
        if "industry" not in cols:
            conn.execute("ALTER TABLE rs_stocks ADD COLUMN industry TEXT")
        conn.commit()


def default_params():
    return {
        "min_delay": 2.0,
        "max_delay": 4.5,
        "inner_delay_min": 0.6,
        "inner_delay_max": 1.5,
        "retry": 3,
        "retry_base": 8.0,
        "timeout": 20,
        "threshold": 20.0,
    }


def get_config(key, default=None):
    with db() as conn:
        r = conn.execute("SELECT value FROM rs_config WHERE key=?", (key,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except Exception:
        return r["value"]


def get_params():
    d = default_params()
    p = get_config("params", {}) or {}
    if isinstance(p, dict):
        d.update({k: v for k, v in p.items() if k in d})
    return d


def set_config(key, value):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO rs_config(key,value) VALUES(?,?)",
                     (key, json.dumps(value, ensure_ascii=False)))
        conn.commit()


def save_universe(rows, now_s):
    with db() as conn:
        existing = {r["code"]: r["status"] for r in
                    conn.execute("SELECT code,status FROM rs_stocks").fetchall()}
        conn.execute("DELETE FROM rs_stocks")
        for x in rows:
            conn.execute(
                "INSERT INTO rs_stocks(code,secucode,name,market,industry,status,updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (x["code"], x["secucode"], x["name"], x["market"],
                 x.get("industry", ""), existing.get(x["code"], "pending"), now_s))
        conn.commit()


def save_financial(code, rows):
    """rows: [{report_date, operate_profit, total_assets, current_liab}]"""
    with db() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO rs_financial"
            "(code,report_date,operate_profit,total_assets,current_liab)"
            " VALUES(?,?,?,?,?)",
            [(code, r["report_date"], r.get("operate_profit"),
              r.get("total_assets"), r.get("current_liab")) for r in rows])
        conn.commit()


def mark_stock(code, status, now_s, error=""):
    with db() as conn:
        conn.execute("UPDATE rs_stocks SET status=?,error=?,updated_at=? WHERE code=?",
                     (status, str(error or "")[:500], now_s, code))
        conn.commit()


def mark_delisted(codes, now_s, reason="近2年无年报（疑似退市/长期停牌）"):
    with db() as conn:
        conn.executemany(
            "UPDATE rs_stocks SET status='delisted',error=?,updated_at=? WHERE code=?",
            [(reason, now_s, c) for c in codes])
        conn.commit()
        return conn.total_changes


def failed_list(limit=100):
    with db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT code,name,market,error,updated_at FROM rs_stocks "
            "WHERE status='failed' ORDER BY updated_at DESC, code LIMIT ?",
            (max(1, min(500, int(limit))),)).fetchall()]


def retry_failed():
    with db() as conn:
        cur = conn.execute("UPDATE rs_stocks SET status='pending',error=NULL WHERE status='failed'")
        conn.commit()
        return cur.rowcount


def reset_progress(include_financial=False):
    with db() as conn:
        conn.execute("UPDATE rs_stocks SET status='pending',error=NULL")
        if include_financial:
            conn.execute("DELETE FROM rs_financial")
        conn.execute(
            "UPDATE rs_task SET status='idle',done=0,ok=0,failed=0,na=0,"
            "current_code=NULL,current_name=NULL,message='进度已重置',finished_at=NULL")
        conn.commit()


def task_row():
    with db() as conn:
        return dict(conn.execute("SELECT * FROM rs_task WHERE id=1").fetchone() or {})


def update_task(**fields):
    if not fields:
        return
    cols = ", ".join(k + "=?" for k in fields)
    with db() as conn:
        conn.execute("UPDATE rs_task SET " + cols + " WHERE id=1", list(fields.values()))
        conn.commit()


def save_pe(rows, now_s):
    """rows: [{code, trade_date, close_price, pe_static, pe_ttm}]"""
    with db() as conn:
        conn.execute("DELETE FROM rs_pe")
        conn.executemany(
            "INSERT OR REPLACE INTO rs_pe(code,trade_date,close_price,pe_static,pe_ttm,fetched_at)"
            " VALUES(?,?,?,?,?,?)",
            [(r["code"], r.get("trade_date", ""), r.get("close_price"),
              r.get("pe_static"), r.get("pe_ttm"), now_s) for r in rows])
        conn.commit()


def pe_map():
    with db() as conn:
        return {r["code"]: dict(r) for r in conn.execute("SELECT * FROM rs_pe").fetchall()}


def db_stats():
    out = {}
    with db() as conn:
        for t in ("rs_stocks", "rs_financial", "rs_task", "rs_config", "rs_pe"):
            try:
                out[t] = conn.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
            except Exception:
                out[t] = 0
        try:
            out["rs_stock_done"] = conn.execute(
                "SELECT COUNT(*) FROM rs_stocks WHERE status='done'").fetchone()[0]
        except Exception:
            out["rs_stock_done"] = 0
    return out


def db_clean(tables):
    out = {}
    with db() as conn:
        for t in (tables or []):
            if t not in CLEAN_WHITELIST:
                out[t] = "禁止清理"
                continue
            cur = conn.execute("DELETE FROM " + t)
            out[t] = "已清理 %d 条" % cur.rowcount
        conn.commit()
    return out
