# -*- coding: utf-8 -*-
"""分红率计算器 - 数据层（与主程序共用 data/cb_strategy.db）。"""
import contextlib
import json
import sqlite3
from pathlib import Path

DB_PATH = None
CLEAN_WHITELIST = {"dyf_dividends", "dyf_quotes", "dyf_roce"}


def set_db_path(path):
    global DB_PATH
    DB_PATH = str(path)


@contextlib.contextmanager
def db():
    if not DB_PATH:
        raise RuntimeError("数据库路径未初始化")
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_tables():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dyf_targets (
                code TEXT PRIMARY KEY,
                name TEXT,
                kind TEXT,
                currency TEXT DEFAULT 'CNY',
                exclude_special INTEGER DEFAULT 1,
                include_plan INTEGER DEFAULT 0,
                normal_years INTEGER DEFAULT 3,
                avg_start TEXT,
                avg_end TEXT,
                added_at TEXT,
                updated_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dyf_dividends (
                code TEXT,
                ann_date TEXT,
                ex_date TEXT,
                record_date TEXT,
                year INTEGER,
                per10_rmb REAL,
                per_share_rmb REAL,
                per_share_native REAL,
                native_currency TEXT DEFAULT 'CNY',
                fx_rate REAL,
                progress TEXT,
                note TEXT,
                special INTEGER DEFAULT 0,
                excluded INTEGER DEFAULT 0,
                source TEXT,
                fetched_at TEXT,
                PRIMARY KEY(code, ann_date, ex_date)
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dyf_quotes (
                code TEXT PRIMARY KEY,
                price REAL,
                quote_date TEXT,
                source TEXT,
                currency TEXT,
                captured_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dyf_config (
                key TEXT PRIMARY KEY,
                value TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dyf_roce (
                code TEXT,
                year INTEGER,
                operate_profit REAL,
                total_assets REAL,
                current_liab REAL,
                capital_employed REAL,
                roce REAL,
                source TEXT,
                fetched_at TEXT,
                PRIMARY KEY(code, year)
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dyf_ondemand (
                code TEXT PRIMARY KEY,
                name TEXT,
                kind TEXT,
                currency TEXT,
                fetched_at TEXT
            )""")
        conn.commit()


def get_config(key, default=None):
    with db() as conn:
        r = conn.execute("SELECT value FROM dyf_config WHERE key=?", (key,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except Exception:
        return r["value"]


def set_config(key, value):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO dyf_config(key,value) VALUES(?,?)",
                     (key, json.dumps(value, ensure_ascii=False)))
        conn.commit()


def db_stats():
    out = {}
    with db() as conn:
        for t in ("dyf_targets", "dyf_dividends", "dyf_quotes", "dyf_config", "dyf_roce", "dyf_ondemand"):
            try:
                out[t] = conn.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
            except Exception:
                out[t] = 0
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
