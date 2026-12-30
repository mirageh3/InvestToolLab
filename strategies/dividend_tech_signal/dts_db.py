# -*- coding: utf-8 -*-
"""红利类指数技术买卖点 - 数据层。

只依赖标准库，由 engine.py 与 routes.py 通过相对路径导入，
不 import app.py。所有建表在首次调用时惰性完成。
"""
import json
import sqlite3

_DB_PATH = None
CLEAN_WHITELIST = {"dts_kline", "dts_quote", "dts_etf_dividend"}


def set_db_path(path):
    global _DB_PATH
    _DB_PATH = str(path)


def db():
    if _DB_PATH is None:
        raise RuntimeError("数据库路径未初始化：请先调用 set_db_path()")
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_tables():
    """建表（幂等）。表名统一 dts_ 前缀，避免与主程序表冲突。"""
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dts_indices (
                code TEXT PRIMARY KEY,
                name TEXT,
                added_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dts_kline (
                code TEXT,
                trade_date TEXT,
                close REAL,
                PRIMARY KEY(code, trade_date)
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dts_config (
                k TEXT PRIMARY KEY,
                v TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dts_quote (
                code TEXT PRIMARY KEY,
                trade_date TEXT,
                price REAL,
                source TEXT,
                captured_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dts_etf_map (
                index_code TEXT PRIMARY KEY,
                etf_code TEXT,
                etf_name TEXT,
                avg_start TEXT,
                avg_end TEXT,
                last_price REAL,
                price_at TEXT,
                updated_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dts_etf_dividend (
                etf_code TEXT,
                ex_date TEXT,
                record_date TEXT,
                pay_date TEXT,
                yr INTEGER,
                per10_cash REAL,
                per_cash REAL,
                fetched_at TEXT,
                PRIMARY KEY(etf_code, ex_date)
            )""")
        conn.commit()


def get_config(key, default=None):
    with db() as conn:
        r = conn.execute("SELECT v FROM dts_config WHERE k=?", (key,)).fetchone()
    if not r or not r["v"]:
        return default
    try:
        return json.loads(r["v"])
    except Exception:
        return default


def set_config(key, val):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO dts_config(k,v) VALUES(?,?)",
                     (key, json.dumps(val, ensure_ascii=False)))
        conn.commit()


def db_stats():
    with db() as conn:
        out = {}
        for t in ("dts_indices", "dts_kline", "dts_config", "dts_quote",
                  "dts_etf_map", "dts_etf_dividend"):
            out[t] = conn.execute("SELECT COUNT(*) c FROM " + t).fetchone()["c"]
    return out


def db_clean(tables):
    """只清理白名单内的可再生表，返回每张表的清理结果。"""
    out = {}
    with db() as conn:
        for t in tables:
            if t not in CLEAN_WHITELIST:
                out[t] = "禁止清理"
                continue
            cur = conn.execute("DELETE FROM " + t)
            out[t] = "已清理 %d 条" % cur.rowcount
        conn.commit()
    return out
