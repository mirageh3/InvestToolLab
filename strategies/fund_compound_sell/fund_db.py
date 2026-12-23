# -*- coding: utf-8 -*-
"""基金复式卖出策略 - 数据层。

本模块只依赖标准库，由 engine.py 与 routes.py 通过相对路径导入，
不 import app.py。所有建表在首次调用时惰性完成。
"""
import json
import sqlite3
from pathlib import Path

_DB_PATH = None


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
    """建表（幂等）。表名统一 fs_ 前缀，避免与主程序表冲突。"""
    with db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS fs_funds (
            code TEXT PRIMARY KEY,
            name TEXT,
            source TEXT,
            base_date TEXT,
            base_nav REAL,
            tier INTEGER DEFAULT 0,
            r0 REAL DEFAULT 0.10,
            step REAL DEFAULT 0.02,
            nmax INTEGER DEFAULT 5,
            sell_ratio TEXT DEFAULT '1/3',
            cleared INTEGER DEFAULT 0,
            note TEXT,
            added_at TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS fs_nav (
            code TEXT, trade_date TEXT, nav REAL, source TEXT, captured_at TEXT,
            PRIMARY KEY(code, trade_date)
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS fs_estimate (
            code TEXT, val REAL, growth REAL, est_date TEXT, est_time TEXT,
            source TEXT, captured_at TEXT,
            PRIMARY KEY(code, captured_at)
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS fs_sells (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, sell_date TEXT, tier INTEGER, ratio TEXT,
            nav REAL, mode TEXT, note TEXT, updated_at TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS fs_config (
            k TEXT PRIMARY KEY, v TEXT
        )""")
        conn.commit()


def db_stats():
    init_tables()
    with db() as conn:
        out = {}
        for t in ("fs_funds", "fs_nav", "fs_estimate", "fs_sells"):
            out[t] = conn.execute("SELECT COUNT(*) c FROM %s" % t).fetchone()["c"]
    return out


CLEAN_WHITELIST = {"fs_nav", "fs_estimate"}


def db_clean(tables):
    """仅清理白名单表，fs_funds / fs_sells 禁止清理。"""
    init_tables()
    done = {}
    with db() as conn:
        for t in tables:
            if t not in CLEAN_WHITELIST:
                done[t] = "拒绝：不在白名单"
                continue
            before = conn.execute("SELECT COUNT(*) c FROM %s" % t).fetchone()["c"]
            conn.execute("DELETE FROM %s" % t)
            conn.commit()
            done[t] = "已清理 %d 条" % before
    return done
