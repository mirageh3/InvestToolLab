#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可转债策略本地服务：集思录数据采集 -> 标准化 -> SQLite 入库 -> 供前端调用。

启动: python app.py    默认 http://127.0.0.1:8765
数据: data/cb_strategy.db（快照 + 标准化表）
配置: data/config.json（仅本地保存 cookie，不写入前端）
"""
import importlib.util
import csv
import io
import json
import math
import os
import random
import statistics
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests
from flask import Flask, Response, request, send_from_directory, stream_with_context

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE / "data"
WEB_DIR = BASE / "web"
STRATEGIES_DIR = BASE / "strategies"
DB_PATH = DATA_DIR / "cb_strategy.db"
CONFIG_PATH = DATA_DIR / "config.json"
DATA_DIR.mkdir(exist_ok=True)
WEB_DIR.mkdir(exist_ok=True)
STRATEGIES_DIR.mkdir(exist_ok=True)

JSL_CLASSIC = "https://www.jisilu.cn/data/cbnew/cb_list_new/"
JSL_WEB = "https://www.jisilu.cn/webapi/cb/list/"
JSL_PAGE = "https://www.jisilu.cn/web/data/cb/list"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Referer": JSL_PAGE,
    "X-Requested-With": "XMLHttpRequest",
}

RATING_SCORE = {"AAA": 10, "AA+": 9, "AA": 8, "AA-": 7, "A+": 6, "A": 4, "A-": 2}
MEMBER_FIELDS = ["bond_value", "option_value", "fund_rt", "volatility_rate", "put_ytm_rt"]

app = Flask(__name__, static_folder=None)
try:
    app.json.ensure_ascii = False
except Exception:
    pass


def jresp(obj, status=200):
    return Response(json.dumps(obj, ensure_ascii=False), status=status, mimetype="application/json; charset=utf-8")


def sse_event(obj):
    """把一个字典编码为 SSE 事件帧（data: {...}\n\n）。"""
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


def sse_response(generator):
    """包装生成器为流式 SSE 响应，禁用缓冲以确保逐条即时推送。"""
    return Response(
        stream_with_context(generator),
        content_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------- 配置 ----------
def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def masked_cookie(cookie):
    if not cookie:
        return ""
    if len(cookie) <= 12:
        return cookie[:4] + "****"
    return cookie[:8] + "****" + cookie[-4:]


# ---------- 数据库 ----------
FIELDS = [
    "id", "code", "name", "price", "change", "stock_code", "stock_name", "stock_price",
    "stock_change", "pb", "convert_price", "convert_value", "premium", "dual_low",
    "bond_value", "rating", "option_value", "cb_vol", "amplitude", "put_trigger",
    "redeem_trigger", "convert_ratio", "fund_holding", "maturity", "remain_year",
    "scale", "volume", "turnover", "ytm", "put_ytm", "last_time", "rating_score",
    "vol_score", "member_fields", "source", "captured_at", "raw_cell",
    "ytm_after_tax", "ytm_tax_at",
]


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS bonds (
            id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, price REAL, change REAL,
            stock_code TEXT, stock_name TEXT, stock_price REAL, stock_change REAL, pb REAL,
            convert_price TEXT, convert_value REAL, premium REAL, dual_low REAL,
            bond_value REAL, rating TEXT, option_value REAL, cb_vol REAL, amplitude REAL,
            put_trigger REAL, redeem_trigger REAL, convert_ratio REAL, fund_holding REAL,
            maturity TEXT, remain_year REAL, scale REAL, volume REAL, turnover REAL,
            ytm REAL, put_ytm REAL, last_time TEXT, rating_score INTEGER, vol_score INTEGER,
            member_fields TEXT, source TEXT, captured_at TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT, captured_at TEXT, source TEXT,
            record_count INTEGER, cookie_on INTEGER, raw_classic TEXT, raw_web TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS price_series (
            code TEXT, trade_date TEXT, close REAL, captured_at TEXT,
            PRIMARY KEY(code, trade_date)
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS amplitude_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, captured_at TEXT, start_date TEXT,
            end_date TEXT, code_count INTEGER, success_count INTEGER, raw_note TEXT
        )""")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS fetch_errors (
            id INTEGER PRIMARY KEY AUTOINCREMENT, captured_at TEXT, task TEXT,
            code TEXT, name TEXT, error TEXT, detail TEXT
        )""")
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(bonds)")]
        if "raw_cell" not in cols:
            conn.execute("ALTER TABLE bonds ADD COLUMN raw_cell TEXT")
        if "ytm_after_tax" not in cols:
            conn.execute("ALTER TABLE bonds ADD COLUMN ytm_after_tax REAL")
        if "ytm_tax_at" not in cols:
            conn.execute("ALTER TABLE bonds ADD COLUMN ytm_tax_at TEXT")
        empty = conn.execute("SELECT COUNT(*) c FROM bonds WHERE raw_cell IS NULL OR raw_cell=''").fetchone()["c"]
        if empty:
            snap = conn.execute("SELECT raw_classic FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
            if snap and snap["raw_classic"]:
                try:
                    for r in json.loads(snap["raw_classic"]).get("rows", []):
                        cell = r.get("cell", {})
                        conn.execute("UPDATE bonds SET raw_cell=? WHERE code=?",
                                     (json.dumps(cell, ensure_ascii=False), str(cell.get("bond_id"))))
                except Exception:
                    pass
        # 旧版本 price_series 用转债代码作 key，迁移为正股代码（展示的是正股收盘价）
        legacy = [r["code"] for r in conn.execute("SELECT DISTINCT code FROM price_series")]
        for old in legacy:
            b = conn.execute("SELECT stock_code FROM bonds WHERE code=?", (old,)).fetchone()
            if not b or not b["stock_code"] or b["stock_code"] == old:
                continue
            new = b["stock_code"]
            conn.execute("DELETE FROM price_series WHERE code=?", (new,))
            conn.execute("UPDATE price_series SET code=? WHERE code=?", (new, old))
        # 持仓/买卖标记：需长期保存，单独建表（与临时行情数据分离）
        conn.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payload TEXT NOT NULL,
            updated_at TEXT
        )""")


# ---------- 数据库体积控制 ----------
# 需要长期保留：positions（买卖/持仓）、bonds（当前快照）
# 可定期清理：snapshots（原始响应）、price_series（历史行情）、fetch_errors、amplitude_runs
KEEP = {"snapshots": 20, "fetch_errors": 500, "amplitude_runs": 100}


def prune_tables():
    """清理可再生的历史表，防止数据库无限增大。持仓表从不清理。"""
    with db() as conn:
        for table, keep in KEEP.items():
            n = conn.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
            if n > keep:
                conn.execute(
                    f"DELETE FROM {table} WHERE id NOT IN (SELECT id FROM {table} ORDER BY id DESC LIMIT ?)",
                    (keep,))
        conn.commit()


# ---------- 标准化 ----------
def num(v):
    if v is None or v == "" or v == "buy" or v == "--":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def pct(v):
    """集思录百分数 -> xlsm 小数口径（0.0249 = 2.49%）"""
    n = num(v)
    return None if n is None else round(n / 100.0, 6)


def rating_score(r):
    return RATING_SCORE.get(str(r or "").upper().strip(), 0)


DEFAULT_VOL_PARAMS = {
    "volAlgo": "amplitude",
    "ampThresholds": [0.6, 1.0, 2.0, 3.0, 5.0],  # 对应 2 / 4 / 6 / 8 / 10 分
    "volBandPct": 10.0,   # 新算法每档占比（%）
    "volScoreMax": 10,    # 新算法最高分
    "volScoreMin": 1,     # 新算法最低分
}


def vol_params():
    """读取并校验价格分算法参数（缺省回退默认值）。"""
    p = dict(DEFAULT_VOL_PARAMS)
    cfg = (load_config().get("params") or {})
    alg = cfg.get("volAlgo", "amplitude")
    p["volAlgo"] = alg if alg in ("amplitude", "ann_vol") else "amplitude"
    ts = cfg.get("ampThresholds")
    if isinstance(ts, list) and len(ts) == 5:
        try:
            vals = sorted(float(x) for x in ts)
            if all(v > 0 for v in vals):
                p["ampThresholds"] = vals
        except (TypeError, ValueError):
            pass
    try:
        p["volBandPct"] = max(1.0, min(50.0, float(cfg.get("volBandPct", 10.0))))
    except (TypeError, ValueError):
        pass
    try:
        vmax = int(round(float(cfg.get("volScoreMax", 10))))
        vmin = int(round(float(cfg.get("volScoreMin", 1))))
        p["volScoreMax"] = max(1, min(10, vmax))
        p["volScoreMin"] = max(0, min(p["volScoreMax"], vmin))
    except (TypeError, ValueError):
        pass
    return p


def vol_score(amp, thresholds=None):
    """原算法：极差按阈值分档，依次给 2 / 4 / 6 / 8 / 10 分。"""
    if amp is None:
        return 0
    ts = thresholds or DEFAULT_VOL_PARAMS["ampThresholds"]
    for i in range(len(ts) - 1, -1, -1):
        if amp > float(ts[i]):
            return (i + 1) * 2
    return 0


def normalize(cell, idx, captured):
    rating = cell.get("rating_cd")
    # 原算法用集思录会员字段 volatility_rate（极差口径）作初值；
    # 新算法基于正股近3年年化波动率全量排名，需由 score_refresh 统一计算，此处留空
    amp = num(cell.get("volatility_rate")) if vol_algorithm() == "amplitude" else None
    return {
        "id": idx,
        "code": str(cell.get("bond_id") or ""),
        "name": cell.get("bond_nm"),
        "price": num(cell.get("price")),
        "change": pct(cell.get("increase_rt")),
        "stock_code": str(cell.get("stock_id") or ""),
        "stock_name": cell.get("stock_nm"),
        "stock_price": num(cell.get("sprice")),
        "stock_change": pct(cell.get("sincrease_rt")),
        "pb": num(cell.get("pb")),
        "convert_price": str(cell.get("convert_price") or ""),
        "convert_value": num(cell.get("convert_value")),
        "premium": pct(cell.get("premium_rt")),
        "dual_low": num(cell.get("dblow")),
        "bond_value": num(cell.get("bond_value")),
        "rating": rating,
        "option_value": num(cell.get("option_value")),
        "cb_vol": amp,
        "amplitude": amp,
        "put_trigger": num(cell.get("put_convert_price")),
        "redeem_trigger": num(cell.get("force_redeem_price")),
        "convert_ratio": pct(cell.get("convert_amt_ratio")),
        "fund_holding": num(cell.get("fund_rt")),
        "maturity": cell.get("maturity_dt"),
        "remain_year": num(cell.get("year_left")),
        "scale": num(cell.get("curr_iss_amt")),
        "volume": num(cell.get("volume")),
        "turnover": pct(cell.get("turnover_rt")),
        "ytm": pct(cell.get("ytm_rt")),
        "put_ytm": pct(cell.get("put_ytm_rt")),
        "last_time": cell.get("last_time"),
        "rating_score": rating_score(rating),
        "vol_score": vol_score(amp),
        "member_fields": ",".join(k for k in MEMBER_FIELDS if cell.get(k) == "buy"),
        "source": "jisilu",
        "captured_at": captured,
        "raw_cell": json.dumps(cell, ensure_ascii=False),
        "ytm_after_tax": None,
        "ytm_tax_at": None,
    }


def fetch_jsl(cookie=""):
    headers = dict(HEADERS)
    if cookie:
        headers["Cookie"] = cookie
    classic = requests.get(JSL_CLASSIC, headers=headers, timeout=25)
    classic.raise_for_status()
    jc = classic.json()
    all_rows = jc.get("rows", [])
    # 经典版接口会一并返回待上市转债：price 为面值 100、volume=0、last_time 与 list_dt 均为空。
    # 集思录网页版只展示已上市标的，策略池同样不应纳入，这里按上市日期 list_dt 过滤。
    rows = [r for r in all_rows if str((r.get("cell") or {}).get("list_dt") or "").strip()]
    skipped_unlisted = len(all_rows) - len(rows)
    web_raw = ""
    try:
        web_raw = requests.get(JSL_WEB, headers=headers, timeout=25).text
    except Exception:
        pass
    return rows, classic.text, web_raw, skipped_unlisted


def save_snapshot(captured, rows, raw_classic, raw_web, cookie_on):
    with db() as conn:
        conn.execute(
            "INSERT INTO snapshots(captured_at,source,record_count,cookie_on,raw_classic,raw_web) VALUES(?,?,?,?,?,?)",
            (captured, "jisilu/cb_list + webapi", len(rows), 1 if cookie_on else 0, raw_classic, raw_web),
        )
        conn.commit()
    prune_tables()  # 采集后清理可再生的历史数据，控制体积


def replace_bonds(rows, captured):
    normalized = [normalize(r.get("cell", {}), i + 1, captured) for i, r in enumerate(rows)]
    # 重新采集只更新行情与基础字段；已算出的振幅分、已抓到的税后收益按代码保留，
    # 避免刷新现价或强制抓取税后收益时把评分清空。
    keep_cols = ("amplitude", "vol_score", "ytm_after_tax", "ytm_tax_at")
    with db() as conn:
        old = {r["code"]: r for r in conn.execute(
            "SELECT code, " + ",".join(keep_cols) + " FROM bonds").fetchall()}
        for x in normalized:
            prev = old.get(x["code"])
            if prev:
                for k in keep_cols:
                    if prev[k] is not None:
                        x[k] = prev[k]
        conn.execute("DELETE FROM bonds")
        cols = ",".join(FIELDS)
        marks = ",".join("?" for _ in FIELDS)
        conn.executemany(
            f"INSERT INTO bonds({cols}) VALUES({marks})",
            [tuple(x[k] for k in FIELDS) for x in normalized],
        )
    return normalized


# 刷新现价时只更新行情与基础字段，不触碰评分与税后收益
PRICE_COLS = tuple(k for k in FIELDS
                   if k not in ("id", "amplitude", "vol_score", "ytm_after_tax", "ytm_tax_at"))


def refresh_prices(cookie=""):
    """按现有 bonds 清单刷新现价与行情字段，不增删行、不改动评分与税后收益。"""
    with db() as conn:
        existing = {r["code"] for r in conn.execute("SELECT code FROM bonds").fetchall()}
    if not existing:
        return {"ok": False, "updated": 0, "total": 0,
                "message": "库内暂无转债清单，请先手动拉取全量清单"}
    rows, _, _, _ = fetch_jsl(cookie)
    hits = []
    for r in rows:
        cell = r.get("cell", {})
        if str(cell.get("bond_id") or "") in existing:
            hits.append(normalize(cell, 0, now_str()))
    if not hits:
        return {"ok": False, "updated": 0, "total": len(existing), "protected": True,
                "message": "接口未返回库内已有标的（Cookie 可能未生效），原清单与评分已保留"}
    with db() as conn:
        sets = ",".join(k + "=?" for k in PRICE_COLS)
        conn.executemany(
            "UPDATE bonds SET " + sets + " WHERE code=?",
            [tuple(x[k] for k in PRICE_COLS) + (x["code"],) for x in hits])
        conn.commit()
    return {"ok": True, "updated": len(hits), "total": len(existing),
            "message": "已按现有清单刷新 %d/%d 只现价，清单与评分保持不变" % (len(hits), len(existing))}


SOHU_HIS = "https://q.stock.sohu.com/hisHq"
SOHU_REFERER = "https://q.stock.sohu.com/"
SOHU_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "*/*",
    "Referer": SOHU_REFERER,
}


def three_year_range():
    today = datetime.now().date()
    try:
        start = today.replace(year=today.year - 3)
    except ValueError:
        start = today.replace(year=today.year - 3, day=28)
    return start.strftime("%Y%m%d"), today.strftime("%Y%m%d")


def fetch_sohu_closes(stock_code, start, end):
    """解析搜狐 JSONP：hq 数组每项第 3 个字段为收盘价（与原 VBA fields(2) 一致）。"""
    url = f"{SOHU_HIS}?code=cn_{stock_code}&start={start}&end={end}&stat=1&order=D&period=d&rt=jsonp"
    last_err = None
    for attempt, delay in enumerate((0, 1, 2)):
        if delay:
            time.sleep(delay)
        try:
            r = requests.get(url, headers=SOHU_HEADERS, timeout=25)
            r.raise_for_status()
            text = r.content.decode("gbk", errors="ignore")
            body = text[text.index("(") + 1:text.rindex(")")]
            data = json.loads(body)
            hq = data[0].get("hq", []) if isinstance(data, list) and data else []
            out = []
            for row in hq:
                if len(row) > 2 and row[2] not in (None, "", "-"):
                    out.append((row[0], float(row[2])))
            if out:
                return out
            last_err = "接口返回空数据"
        except Exception as e:
            last_err = e
    raise RuntimeError(f"抓取失败（重试 2 次）: {last_err}")


def log_fetch_error(task, code, name, error, detail=""):
    with db() as conn:
        conn.execute(
            "INSERT INTO fetch_errors(captured_at,task,code,name,error,detail) VALUES(?,?,?,?,?,?)",
            (now_str(), task, code or "", name or "", str(error)[:500], str(detail)[:2000]),
        )


JSL_DETAIL = "https://www.jisilu.cn/data/convert_bond_detail/"


class NoYtmData(Exception):
    """详情页存在该字段但无数值（显示 -），属正常无数据，如已强赎/临近到期。"""


def fetch_ytm_after_tax(code, cookie):
    """从集思录详情页抓取到期税后收益（百分比字符串），必须登录 cookie，失败抛错。"""
    if not cookie:
        raise RuntimeError("未配置登录 Cookie，无法抓取详情页的到期税后收益")
    headers = dict(HEADERS)
    headers["Cookie"] = cookie
    url = JSL_DETAIL + code
    r = requests.get(url, headers=headers, timeout=25, allow_redirects=False)
    if r.status_code in (301, 302, 303):
        raise RuntimeError(f"Cookie 失效（HTTP {r.status_code} 跳转登录页，Location={r.headers.get('Location', '')[:120]}）")
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}（非 200）")
    # 详情页为 UTF-8 编码，按 UTF-8 解码
    raw = r.content
    html = raw.decode("utf-8", errors="ignore")
    if "到期税后收益" not in html:
        # 诊断：抓取页面标题与是否登录页，便于分析
        title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = re.sub(r"\s+", " ", title_m.group(1)).strip()[:80] if title_m else ""
        is_login = ("登录" in html and "用户名" in html) or "account/login" in html
        raise RuntimeError(
            f"页面未找到「到期税后收益」（HTML {len(raw)} 字节，标题={title or '无'}，"
            f"疑似登录页={is_login}，Cookie 可能失效或该标的无此字段）"
        )
    # 提取「到期税后收益」与「换手率」标记之间的第一个百分比数字（与原 VBA 一致）
    s = html.find("到期税后收益")
    e = html.find("换手率", s)
    segment = html[s:e if e > s else s + 500]
    segment_text = re.sub(r"<[^>]+>", " ", segment)
    segment_text = re.sub(r"\s+", " ", segment_text).strip()[:120]
    m = re.search(r"(-?\d+(?:\.\d+)?%)", segment)
    if not m:
        # 字段后为 "-"（如已强赎/临近到期），属正常无数据，不算抓取失败
        if re.search(r"到期税后收益\s*[-—–－]", segment_text) or segment_text.strip().endswith("-"):
            raise NoYtmData("该标的详情页「到期税后收益」为空（显示 -），无税后收益数据")
        raise RuntimeError(f"已定位字段但未解析到百分比，字段片段={segment_text}")
    return m.group(1)


def parse_pct(s):
    if s is None or s == "" or s == "buy":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace("%", "")
    try:
        return float(t) / 100.0
    except ValueError:
        return None


def amplitude_of(closes):
    vals = [c for _, c in closes if c and c > 0]
    if len(vals) < 2:
        return None
    lo, hi = min(vals), max(vals)
    return (hi - lo) / lo


def vol_algorithm():
    """价格分算法：amplitude（原极差分档）或 ann_vol（近3年年化波动率分位数排名）。"""
    return vol_params()["volAlgo"]


def annualized_vol(closes, min_obs=120, trading_days=242):
    """正股近3年年化波动率：全样本对数收益率样本标准差 × √242。"""
    vals = sorted([(d, c) for d, c in closes if c and c > 0])
    if len(vals) < min_obs + 1:
        return None
    lr = []
    for i in range(1, len(vals)):
        d0, p0 = vals[i - 1]
        d1, p1 = vals[i]
        try:
            gap = (datetime.strptime(str(d1)[:10], "%Y-%m-%d")
                   - datetime.strptime(str(d0)[:10], "%Y-%m-%d")).days
        except ValueError:
            gap = 1
        if gap > 7:  # 停牌缺口不当作单日收益
            continue
        lr.append(math.log(p1 / p0))
    if len(lr) < min_obs:
        return None
    return statistics.stdev(lr) * math.sqrt(trading_days)


def quantile_vol_scores(items, band_pct=10.0, score_max=10, score_min=1):
    """分位数打分：按年化波动率降序，每 band_pct% 为一档，从 score_max 每档递减 1 分至 score_min。

    默认 band_pct=10 / score_max=10 / score_min=1 即：前10%→10分、前20%→9分……前100%→1分。
    items: [(code, ann_vol), ...]，返回 {code: score}。
    """
    ordered = sorted([(c, v) for c, v in items if v is not None],
                     key=lambda x: (-x[1], x[0]))
    n = len(ordered)
    if not n:
        return {}
    step = max(1.0, n * float(band_pct) / 100.0)
    out = {}
    for rank, (code, _) in enumerate(ordered, 1):
        tier = int((rank - 1) / step)
        out[code] = max(score_min, score_max - tier)
    return out


def three_lines(price, ytm_tax, score_value, years):
    """三线目标价（复利公式B）：现价 × ((1+J)/(1+r))^n。返回 (建仓,加仓,观察,目标收益率三档,说明)。"""
    j = ytm_tax
    if j is None or price is None or price <= 0:
        return None, None, None, None, "缺少到期税后收益或现价，无法计算三线"
    if j <= 0:
        return None, None, None, None, "到期税后收益≤0，不生成三线"
    if score_value >= 8.5:
        rates = (0.01, 0.03, 0.05)
    elif score_value >= 8:
        rates = (0.02, 0.04, 0.06)
    elif score_value >= 7.5:
        rates = (0.025, 0.045, 0.065)
    elif score_value >= 7:
        rates = (0.04, 0.06, 0.08)
    else:
        return None, None, None, None, "综合分未达到 7 分档"
    n = years if (years is not None and years > 0) else 1.0
    base = (1 + j)
    vals = tuple(price * ((base / (1 + r)) ** n) for r in rates)
    return vals[0], vals[1], vals[2], rates, f"复利：现价×((1+{j:.4f})/(1+r))^{n:.2f}年"


FRONT_MAP = {
    "stock_code": "stockCode", "stock_name": "stockName", "stock_price": "stockPrice",
    "stock_change": "stockChange", "convert_price": "convertPrice", "convert_value": "convertValue",
    "dual_low": "dualLow", "bond_value": "bondValue", "option_value": "optionValue",
    "cb_vol": "cbVol", "put_trigger": "putTrigger", "redeem_trigger": "redeemTrigger",
    "convert_ratio": "convertRatio", "fund_holding": "fundHolding", "remain_year": "remainYear",
    "put_ytm": "putYtm", "rating_score": "ratingScore", "vol_score": "volScore",
    "ytm_after_tax": "ytmAfterTax", "ytm_tax_at": "ytmTaxAt",
}


def bonds_payload():
    captured = ""
    with db() as conn:
        rs = conn.execute("SELECT * FROM bonds ORDER BY rating_score DESC, vol_score DESC, id").fetchall()
        if rs:
            captured = rs[0]["captured_at"]
    rows = []
    for r in rs:
        d = dict(r)
        for old, new in FRONT_MAP.items():
            d[new] = d.get(old)
        try:
            d.update(json.loads(d.get("raw_cell") or "{}"))
        except Exception:
            pass
        d["capturedAt"] = captured
        d["member_fields"] = [x for x in (d.get("member_fields") or "").split(",") if x]
        rows.append(d)
    return {
        "meta": {
            "datasetName": "集思录可转债（标准化）",
            "capturedAt": captured,
            "sourceFile": JSL_PAGE,
            "sources": [
                {"name": "集思录经典版 cb_list_new", "covers": "名称/评级/到期/规模等 63 字段", "sheet": "data/cbnew/cb_list_new"},
                {"name": "集思录新版 webapi/cb/list", "covers": "实时行情交叉校验", "sheet": "webapi/cb/list"},
                {"name": "集思录详情页 convert_bond_detail", "covers": "到期税后收益（登录 Cookie，必须税后）", "sheet": "ytm_after_tax"},
            ],
            "formula": "综合分 = 评级分 × 0.7 + 振幅分 × 0.3；三线目标价 = 现价 × ((1+到期税后收益)/(1+目标收益率))^剩余年限",
            "note": "百分数已统一折算为小数口径；会员字段未登录时为 null",
        },
        "rows": rows,
    }


# ---------- 路由 ----------
def discover_strategy_folders():
    """扫描 strategies/ 下每个子文件夹为一个独立策略目录。

    识别规则：子文件夹内存在 strategy.json 即视为一个策略；下划线开头的
    文件夹视为模板跳过。返回 [(策略id, 目录路径, 定义dict)]。
    """
    out = []
    for d in sorted(STRATEGIES_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        manifest = d / "strategy.json"
        if not manifest.exists():
            continue
        try:
            obj = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(obj, dict):
                continue
            out.append((d.name, d, obj))
        except Exception as e:
            log_fetch_error("strategy_load", d.name, "", e, str(manifest))
    return out


@app.route("/api/strategies")
def api_strategies():
    """扫描策略：内置主策略 + strategies/<id>/strategy.json（子文件夹插件）
    + 兼容旧式 strategies/*.json。返回全部策略定义，前端据此渲染侧栏。"""
    # 内置主策略（三线-复式），home 为主程序页
    items = [{
        "id": "three-line", "name": "三线-复式", "icon": "三",
        "desc": "评级70% + 振幅30%，三线挂单",
        "enabled": True, "builtin": True, "_layout": "builtin", "home": "/",
    }]
    seen = set()
    # 新式：每个策略一个子文件夹
    for sid, folder, obj in discover_strategy_folders():
        if not obj.get("enabled"):
            continue
        obj.setdefault("id", sid)
        obj["_dir"] = folder.name
        obj["_layout"] = "folder"
        obj["_file"] = "strategy.json"
        items.append(obj)
        seen.add(sid)
    # 旧式：strategies/*.json（兼容既有 dual-low 等）
    for p in sorted(STRATEGIES_DIR.glob("*.json")):
        if p.name.startswith("_"):
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(obj, dict) or not obj.get("enabled"):
                continue
            obj.setdefault("id", p.stem)
            if obj["id"] in seen:
                continue
            obj["_layout"] = "legacy"
            obj["_file"] = p.name
            items.append(obj)
        except Exception as e:
            log_fetch_error("strategy_load", p.name, "", e, str(p))
    return jresp({"strategies": items})


# ---------- 扩展策略通用计算层 ----------
ENGINE_DIR = STRATEGIES_DIR / "engines"
ENGINE_DIR.mkdir(exist_ok=True)


def strategy_folder(sid):
    """返回策略子文件夹路径；id 非法或不存在返回 None。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", sid or ""):
        return None
    d = STRATEGIES_DIR / sid
    return d if d.is_dir() else None


def load_engine(engine_id):
    """按 id 动态加载引擎模块，返回模块。查找顺序：
    1) strategies/<id>/engine.py（子文件夹插件）
    2) strategies/<id>/<id>.py（子文件夹内以 id 命名的模块）
    3) strategies/engines/<id>.py（旧式兼容）
    非法 id 抛错。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", engine_id or ""):
        raise ValueError("引擎名只能包含字母、数字、下划线")
    candidates = []
    folder = strategy_folder(engine_id)
    if folder:
        candidates.append(folder / "engine.py")
        candidates.append(folder / (engine_id + ".py"))
    candidates.append(ENGINE_DIR / (engine_id + ".py"))
    path = next((p for p in candidates if p.exists()), None)
    if path is None:
        raise FileNotFoundError(f"引擎模块不存在：{engine_id}（已查找 {len(candidates)} 处）")
    spec = importlib.util.spec_from_file_location("strategy_engine_" + engine_id, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------- 子文件夹插件：自定义路由与页面 ----------
def load_plugin_module(sid, filename):
    """从 strategies/<sid>/<filename> 加载 Python 模块，id 与文件名均做白名单校验。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", filename or ""):
        raise ValueError("插件文件名只能包含字母、数字、下划线")
    folder = strategy_folder(sid)
    if not folder:
        raise FileNotFoundError(f"策略目录不存在：{sid}")
    path = folder / (filename + ".py")
    if not path.exists():
        raise FileNotFoundError(f"插件模块不存在：{path}")
    spec = importlib.util.spec_from_file_location(f"strategy_{sid}_{filename}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@app.route("/api/strategy/<sid>/<action>", methods=["GET", "POST"])
def api_strategy_action(sid, action):
    """通用插件动作路由：把请求分发到 strategies/<sid>/routes.py 的 handle(action, body)。

    插件模块需实现 handle(action, body, ctx) -> dict，ctx 提供 db/log_fetch_error/now_str
    等能力，插件无需 import app.py。这样新增策略只需放子文件夹，永不改动 app.py。
    """
    if not re.fullmatch(r"[A-Za-z0-9_]+", action or ""):
        return jresp({"ok": False, "error": "动作名只能包含字母、数字、下划线"}, 400)
    try:
        mod = load_plugin_module(sid, "routes")
    except Exception as e:
        return jresp({"ok": False, "error": f"插件加载失败：{type(e).__name__}: {e}"}, 404)
    if not hasattr(mod, "handle"):
        return jresp({"ok": False, "error": "插件 routes.py 缺少 handle(action, body, ctx)"}, 500)
    body = request.get_json(silent=True) or {}
    ctx = {"db": db, "log_error": log_fetch_error, "now_str": now_str,
           "base": BASE, "data_dir": DATA_DIR, "folder": strategy_folder(sid)}
    try:
        result = mod.handle(action, body, ctx)
        if not isinstance(result, dict):
            result = {"ok": True, "data": result}
        return jresp(result)
    except Exception as e:
        log_fetch_error("strategy_action", sid, action, e, str(body)[:300])
        return jresp({"ok": False, "error": f"动作执行失败：{type(e).__name__}: {e}"}, 500)


@app.route("/api/strategy/<sid>/stream/<action>", methods=["POST"])
def api_strategy_stream(sid, action):
    """通用插件流式路由：调用 strategies/<sid>/routes.py 的 stream(action, body, ctx)，
    返回 SSE。插件生成器自行 yield sse_event 格式帧。"""
    if not re.fullmatch(r"[A-Za-z0-9_]+", action or ""):
        return jresp({"ok": False, "error": "动作名只能包含字母、数字、下划线"}, 400)
    try:
        mod = load_plugin_module(sid, "routes")
    except Exception as e:
        return jresp({"ok": False, "error": f"插件加载失败：{type(e).__name__}: {e}"}, 404)
    if not hasattr(mod, "stream"):
        return jresp({"ok": False, "error": "插件 routes.py 缺少 stream(action, body, ctx)"}, 500)
    body = request.get_json(silent=True) or {}
    ctx = {"db": db, "log_error": log_fetch_error, "now_str": now_str,
           "base": BASE, "data_dir": DATA_DIR, "folder": strategy_folder(sid)}
    def gen():
        try:
            for frame in mod.stream(action, body, ctx):
                yield frame
        except Exception as e:
            log_fetch_error("strategy_stream", sid, action, e, str(body)[:300])
            yield sse_event({"type": "error", "error": f"{type(e).__name__}: {e}"})
            yield sse_event({"type": "done", "ok": False, "error": str(e)})
    return sse_response(gen())


@app.route("/strategy/<sid>/<path:name>")
def strategy_static(sid, name):
    """通用插件静态资源路由：提供 strategies/<sid>/ 下的页面与资源。"""
    folder = strategy_folder(sid)
    if not folder:
        return "策略目录不存在", 404
    return send_from_directory(folder, name)


@app.route("/api/strategy/compute", methods=["POST"])
def api_strategy_compute():
    """通用计算：按 engine 动态加载模块，对当前标的计算评分/三线/买点。

    请求体：{engine, params, rows?}；rows 省略时取 bonds 表。
    返回：{ok, engine, rows:[{code,score,buy_lines,hit_index, ...}], params}
    """
    body = request.get_json(silent=True) or {}
    engine = str(body.get("engine", "")).strip()
    try:
        mod = load_engine(engine)
    except Exception as e:
        log_fetch_error("strategy_engine", engine, "", e, str(body)[:300])
        return jresp({"ok": False, "error": f"引擎加载失败：{type(e).__name__}: {e}"}, 400)
    try:
        if "rows" in body and isinstance(body["rows"], list):
            rows = body["rows"]
        else:
            with db() as conn:
                rows = [dict(r) for r in conn.execute("SELECT * FROM bonds ORDER BY code")]
        params = dict(body.get("params") or {})
        if hasattr(mod, "default_params"):
            defaults = mod.default_params()
            merged = dict(defaults or {})
            merged.update(params)
            params = merged
        if not hasattr(mod, "compute"):
            raise RuntimeError("引擎模块缺少 compute(rows, params) 函数")
        result = mod.compute(rows, params)
        if not isinstance(result, list):
            raise RuntimeError("compute() 必须返回列表")
        return jresp({"ok": True, "engine": engine, "rows": result, "params": params})
    except Exception as e:
        log_fetch_error("strategy_engine", engine, "", e, str(body)[:300])
        return jresp({"ok": False, "error": f"计算失败：{type(e).__name__}: {e}"}, 500)


@app.route("/api/strategy/explain", methods=["POST"])
def api_strategy_explain():
    """通用溯源：调用引擎的 explain(row, params) 返回计算过程说明。"""
    body = request.get_json(silent=True) or {}
    engine = str(body.get("engine", "")).strip()
    row = body.get("row")
    if not isinstance(row, dict):
        return jresp({"ok": False, "error": "缺少 row 对象"}, 400)
    try:
        mod = load_engine(engine)
    except Exception as e:
        return jresp({"ok": False, "error": f"引擎加载失败：{e}"}, 400)
    if not hasattr(mod, "explain"):
        return jresp({"ok": True, "engine": engine, "explain": {"说明": "该引擎未提供 explain()"}, "params": body.get("params") or {}})
    try:
        params = dict(body.get("params") or {})
        if hasattr(mod, "default_params"):
            merged = dict(mod.default_params() or {})
            merged.update(params)
            params = merged
        return jresp({"ok": True, "engine": engine, "explain": mod.explain(row, params), "params": params})
    except Exception as e:
        log_fetch_error("strategy_engine", engine, row.get("code", ""), e, "explain")
        return jresp({"ok": False, "error": f"溯源失败：{type(e).__name__}: {e}"}, 500)


@app.route("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")


@app.route("/trace.html")
def trace_page():
    return send_from_directory(WEB_DIR, "trace.html")


@app.route("/web/<path:name>")
def web_file(name):
    return send_from_directory(WEB_DIR, name)


@app.route("/api/status")
def api_status():
    cfg = load_config()
    cookie = cfg.get("cookie", "")
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM bonds").fetchone()["c"]
        last = conn.execute("SELECT captured_at, record_count, cookie_on FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
        last_ytm = cfg.get("last_ytm_refresh") or conn.execute("SELECT MAX(ytm_tax_at) AS m FROM bonds").fetchone()["m"]
    return jresp({
        "cookie_configured": bool(cookie),
        "cookie_masked": masked_cookie(cookie),
        "bond_count": count,
        "last_fetch": last["captured_at"] if last else None,
        "last_ytm_refresh": last_ytm,
        "vol_algo": vol_algorithm(),
        "last_record_count": last["record_count"] if last else 0,
        "last_cookie_on": bool(last["cookie_on"]) if last else False,
        "login_url": JSL_PAGE,
        "server_time": now_str(),
    })


@app.route("/api/bonds")
def api_bonds():
    return jresp(bonds_payload())


@app.route("/api/fetch", methods=["POST"])
def api_fetch():
    cfg = load_config()
    cookie = cfg.get("cookie", "").strip()
    captured = now_str()
    body = request.get_json(silent=True) or {}
    try:
        rows, raw_classic, raw_web, skipped_unlisted = fetch_jsl(cookie)
        if not rows:
            log_fetch_error("jsl_fetch", "", "", "接口未返回数据", "请检查 Cookie 是否失效或接口变更")
            return jresp({"ok": False, "error": "接口未返回数据，请检查 cookie 是否失效"}, 502)
        # 安全阀：Cookie 未生效时接口可能只返回游客 30 条，禁止全量覆盖已有清单
        with db() as conn:
            old_count = conn.execute("SELECT COUNT(*) c FROM bonds").fetchone()["c"]
        if old_count >= 100 and len(rows) < old_count * 0.6 and not body.get("force"):
            return jresp({
                "ok": False, "protected": True, "count": len(rows), "old_count": old_count,
                "error": (f"接口仅返回 {len(rows)} 条（库内已有 {old_count} 条），疑似 Cookie 未生效或游客模式；"
                          "已保留原清单与评分。请确认 Cookie 后重试，或用「强制拉取全量清单」覆盖"),
            }, 409)
        save_snapshot(captured, rows, raw_classic, raw_web, bool(cookie))
        normalized = replace_bonds(rows, captured)
        blocked = sorted({f for r in normalized for f in (r["member_fields"] or "").split(",") if f})
        return jresp({
            "ok": True,
            "count": len(normalized),
            "captured_at": captured,
            "cookie_on": bool(cookie),
            "member_fields_blocked": blocked,
            "skipped_unlisted": skipped_unlisted,
            "message": ("游客模式仅返回部分数据；" if not cookie else "") + f"已过滤待上市转债 {skipped_unlisted} 只",
        })
    except Exception as e:
        log_fetch_error("jsl_fetch", "", "", e, JSL_CLASSIC)
        return jresp({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)


@app.route("/api/refresh_prices", methods=["POST"])
def api_refresh_prices():
    """按现有清单刷新现价，不增删标的、不改动评分与税后收益。"""
    cfg = load_config()
    try:
        return jresp(refresh_prices(cfg.get("cookie", "").strip()))
    except Exception as e:
        log_fetch_error("price_refresh", "", "", e, JSL_CLASSIC)
        return jresp({"ok": False, "error": f"{type(e).__name__}: {e}",
                      "message": "刷新现价失败，原清单与评分已保留"}, 500)


@app.route("/api/config", methods=["GET", "POST"])
def api_config():
    cfg = load_config()
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        if "cookie" in body:
            cfg["cookie"] = str(body["cookie"]).strip()
        if "params" in body and isinstance(body["params"], dict):
            p = body["params"]
            # 基于已有参数合并，避免只传部分字段时丢失其它字段（如 tiers）
            params = dict(cfg.get("params") or {})
            params.pop("maxPick", None)  # 已废弃字段，清理旧配置
            # 仅保存白名单字段并做范围校验
            for key, lo, hi in (("wRating", 0, 1), ("wVol", 0, 1),
                                ("threshold", 0, 10)):
                if key in p:
                    try:
                        v = float(p[key])
                        params[key] = max(lo, min(hi, v))
                    except (TypeError, ValueError):
                        pass
            # 价格分算法与两组逻辑参数
            if "volAlgo" in p and str(p["volAlgo"]) in ("amplitude", "ann_vol"):
                params["volAlgo"] = str(p["volAlgo"])
            if "ampThresholds" in p and isinstance(p["ampThresholds"], list) and len(p["ampThresholds"]) == 5:
                try:
                    ts = sorted(float(x) for x in p["ampThresholds"])
                    if all(0 < v <= 100 for v in ts):
                        params["ampThresholds"] = ts
                except (TypeError, ValueError):
                    pass
            if "volBandPct" in p:
                try:
                    params["volBandPct"] = max(1.0, min(50.0, float(p["volBandPct"])))
                except (TypeError, ValueError):
                    pass
            if "volScoreMax" in p:
                try:
                    params["volScoreMax"] = max(1, min(10, int(round(float(p["volScoreMax"])))))
                except (TypeError, ValueError):
                    pass
            if "volScoreMin" in p:
                try:
                    hi = int(params.get("volScoreMax", 10))
                    params["volScoreMin"] = max(0, min(hi, int(round(float(p["volScoreMin"])))))
                except (TypeError, ValueError):
                    pass
            # 三线收益率档位：数组，逐档校验 min 与三条收益率
            if "tiers" in p and isinstance(p["tiers"], list):
                tiers = []
                for t in p["tiers"]:
                    if not isinstance(t, dict):
                        continue
                    try:
                        mn = float(t.get("min"))
                        rates = [float(x) for x in (t.get("rates") or [])[:3]]
                        if len(rates) != 3:
                            continue
                        tiers.append({"min": mn, "rates": rates,
                                      "cls": str(t.get("cls") or "lx"), "label": str(t.get("label") or ("≥" + str(mn)))})
                    except (TypeError, ValueError):
                        continue
                if tiers:
                    params["tiers"] = tiers
            cfg["params"] = params
        save_config(cfg)
    saved = load_config().get("params", {})
    return jresp({
        "cookie_configured": bool(cfg.get("cookie")),
        "cookie_masked": masked_cookie(cfg.get("cookie", "")),
        "params": saved,
        "config_path": str(CONFIG_PATH),
        "note": "cookie 与策略参数仅保存在本地 data/config.json，不会下发到前端以外的位置",
    })


LOGIN_HELPER = BASE / "login_helper.py"
LOGIN_STATUS = DATA_DIR / "login_status.json"


@app.route("/api/login/start", methods=["POST"])
def api_login_start():
    try:
        if LOGIN_STATUS.exists():
            st = json.loads(LOGIN_STATUS.read_text(encoding="utf-8"))
            if st.get("status") in ("waiting", "starting"):
                return jresp({"ok": True, "message": "登录窗口已打开", "status": st.get("status")})
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen([sys.executable, str(LOGIN_HELPER)], cwd=str(BASE),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        return jresp({"ok": True, "message": "正在打开登录浏览器", "status": "starting"})
    except Exception as e:
        return jresp({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)


@app.route("/api/login/status")
def api_login_status():
    try:
        st = json.loads(LOGIN_STATUS.read_text(encoding="utf-8"))
    except Exception:
        st = {"status": "idle", "message": "尚未启动自动登录"}
    return jresp(st)


@app.route("/api/positions", methods=["GET", "POST"])
def api_positions():
    """买卖/持仓标记：长期保存，写入 positions 表（整包 JSON），与临时行情数据分离。"""
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        rows = body.get("positions") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            return jresp({"ok": False, "error": "positions 必须是数组"}, 400)
        payload = json.dumps(rows, ensure_ascii=False)
        with db() as conn:
            conn.execute("DELETE FROM positions")  # 整包替换，保持与前端 state.positions 一致
            conn.execute("INSERT INTO positions(payload,updated_at) VALUES(?,?)", (payload, now_str()))
            conn.commit()
        return jresp({"ok": True, "count": len(rows), "updated_at": now_str()})
    with db() as conn:
        row = conn.execute("SELECT payload,updated_at FROM positions ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return jresp({"positions": [], "updated_at": None})
    try:
        rows = json.loads(row["payload"])
    except Exception:
        rows = []
    return jresp({"positions": rows, "updated_at": row["updated_at"]})


@app.route("/api/db/stats")
def api_db_stats():
    """各表行数与体积，便于监控数据库增长。"""
    with db() as conn:
        tables = ["bonds", "snapshots", "price_series", "amplitude_runs", "fetch_errors", "positions"]
        out = {}
        for t in tables:
            c = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
            out[t] = {"rows": c}
        try:
            size = os.path.getsize(DB_PATH)
        except Exception:
            size = 0
    return jresp({"tables": out, "db_bytes": size, "keep_policy": KEEP,
                 "note": "positions 长期保留；snapshots/errors/runs 超阈值自动清理；price_series 按正股×交易日封顶"})


@app.route("/api/db/clean", methods=["POST"])
def api_db_clean():
    """清理临时数据。白名单控制，禁止清理 positions（长期数据）与 bonds（当前快照）。"""
    body = request.get_json(silent=True) or {}
    targets = body.get("tables") or []
    allowed = {"snapshots", "price_series", "amplitude_runs", "fetch_errors"}
    targets = [t for t in targets if t in allowed]
    if not targets:
        return jresp({"ok": False, "error": "没有可清理的表；仅允许清理 " + ", ".join(sorted(allowed))}, 400)
    before = {}
    after = {}
    with db() as conn:
        for t in targets:
            before[t] = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
            conn.execute(f"DELETE FROM {t}")
            after[t] = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
        conn.commit()
    return jresp({"ok": True, "cleared": {t: before[t] - after[t] for t in targets},
                  "note": "positions（持仓）与 bonds（当前快照）未被清理"})


@app.route("/api/snapshots")
def api_snapshots():
    with db() as conn:
        rs = conn.execute(
            "SELECT id,captured_at,source,record_count,cookie_on,length(raw_classic) AS raw_size "
            "FROM snapshots ORDER BY id DESC LIMIT 30"
        ).fetchall()
    return jresp({"rows": [dict(r) for r in rs]})


def ytm_refresh_events(body):
    """生成器：逐条抓取税后收益并 yield SSE 事件。前端可边收边显示。"""
    only_missing = bool(body.get("only_missing", True))
    limit = int(body.get("limit", 0) or 0)
    min_score = float(body.get("min_score", 7) or 7)
    cookie = load_config().get("cookie", "").strip()
    if not cookie:
        yield sse_event({"type": "error", "error": "未配置登录 Cookie。请先在「全部可转债」页自动登录或手动配置 Cookie。"})
        return
    cfg = load_config()
    cfg["last_ytm_refresh"] = now_str()
    save_config(cfg)
    with db() as conn:
        where = ["(COALESCE(rating_score,0)*0.7 + COALESCE(vol_score,0)*0.3) >= ?"]
        args = [min_score]
        if only_missing:
            where.append("ytm_after_tax IS NULL")
        sql = ("SELECT code,name,rating_score,vol_score FROM bonds WHERE " + " AND ".join(where) +
               " ORDER BY (COALESCE(rating_score,0)*0.7 + COALESCE(vol_score,0)*0.3) DESC, code")
        targets = [dict(x) for x in conn.execute(sql, args).fetchall()]
        total_scored = conn.execute(
            "SELECT COUNT(*) AS c FROM bonds WHERE (COALESCE(rating_score,0)*0.7 + COALESCE(vol_score,0)*0.3) >= ?",
            (min_score,)).fetchone()["c"]
    if limit > 0:
        targets = targets[:limit]
    yield sse_event({"type": "start", "total": len(targets), "total_scored": total_scored,
                     "min_score": min_score, "only_missing": only_missing,
                     "started_at": cfg["last_ytm_refresh"]})
    success, failed, skipped = 0, [], []
    for i, t in enumerate(targets):
        status, val, reason = "fail", None, ""
        try:
            raw = fetch_ytm_after_tax(t["code"], cookie)
            val = parse_pct(raw)
            if val is None:
                raise RuntimeError(f"百分比解析失败: {raw}")
            with db() as conn:
                conn.execute("UPDATE bonds SET ytm_after_tax=?, ytm_tax_at=? WHERE code=?",
                             (val, now_str(), t["code"]))
            success += 1
            status = "ok"
        except NoYtmData as ne:
            skipped.append({"code": t["code"], "reason": str(ne)})
            status, reason = "skip", str(ne)
        except Exception as e:
            failed.append(t["code"])
            log_fetch_error("ytm_after_tax", t["code"], t["name"], e, JSL_DETAIL + t["code"])
            reason = str(e)
        yield sse_event({"type": "progress", "i": i + 1, "total": len(targets),
                         "code": t["code"], "name": t["name"], "status": status,
                         "value": val, "reason": reason})
        if i < len(targets) - 1:
            time.sleep(0.8 + random.random() * 1.2)  # 0.8-2.0s 随机延时
    yield sse_event({"type": "done", "ok": True, "success": success, "failed": failed,
                     "skipped": skipped, "total": len(targets), "total_scored": total_scored,
                     "min_score": min_score, "captured_at": now_str(),
                     "message": "税后收益%s完成（仅评分≥%s）" % ("补缺抓取" if only_missing else "强制全部抓取", min_score)})


@app.route("/api/ytm/refresh", methods=["POST"])
def api_ytm_refresh():
    """JSON 接口（兼容）：汇总返回，逐条进度请用 /api/ytm/refresh/stream。"""
    body = request.get_json(silent=True) or {}
    result = None
    for frame in ytm_refresh_events(body):
        obj = json.loads(frame[len("data: "):].strip())
        if obj.get("type") == "error":
            return jresp({"ok": False, "error": obj["error"]}, 400)
        if obj.get("type") == "done":
            result = obj
    return jresp(result or {"ok": False, "error": "未产生结果"})


@app.route("/api/ytm/refresh/stream", methods=["POST"])
def api_ytm_refresh_stream():
    """流式接口：每抓完一条立即推送进度事件。"""
    body = request.get_json(silent=True) or {}
    return sse_response(ytm_refresh_events(body))


@app.route("/api/errors")
def api_errors():
    with db() as conn:
        rs = conn.execute(
            "SELECT id,captured_at,task,code,name,error,detail FROM fetch_errors ORDER BY id DESC LIMIT 500"
        ).fetchall()
    return jresp({"rows": [dict(r) for r in rs]})


def score_refresh_events(body):
    """生成器：逐条重算价格分并 yield SSE 事件。

    algo=amplitude：正股近3年区间极差，按 0.6/1/2/3/5 固定分档。
    algo=ann_vol：正股近3年年化波动率（对数收益标准差×√242），全量计算后按分位数排名：
                  前10%得10分、前20%得9分……前100%得1分。
    """
    limit = int(body.get("limit", 0) or 0)
    vp = vol_params()
    algo = vp["volAlgo"]
    with db() as conn:
        targets = [dict(x) for x in conn.execute(
            "SELECT DISTINCT stock_code, code, name FROM bonds "
            "WHERE stock_code IS NOT NULL AND stock_code <> '' ORDER BY code")]
    if limit > 0:
        targets = targets[:limit]
    start, end = three_year_range()
    captured = now_str()
    success, failed, cached = 0, [], 0
    pending = []  # (code, ann_vol)，新算法全量收集后统一排名
    today = datetime.now().strftime("%Y-%m-%d")
    yield sse_event({"type": "start", "total": len(targets), "start_date": start,
                     "end_date": end, "algo": algo})
    for t in targets:
        # 当日已抓过且区间一致则跳过网络请求，避免重复刷接口
        sc = t["stock_code"]
        status, amp, vs, reason = "fail", None, None, ""
        with db() as conn:
            cached_row = conn.execute(
                "SELECT COUNT(*) c, MAX(captured_at) cap FROM price_series WHERE code=?", (sc,)
            ).fetchone()
            has_today = cached_row["c"] > 0 and cached_row["cap"] and cached_row["cap"].startswith(today)
        try:
            if has_today:
                with db() as conn:
                    rs = conn.execute(
                        "SELECT trade_date, close FROM price_series WHERE code=? ORDER BY trade_date", (sc,)
                    ).fetchall()
                closes = [(r["trade_date"], r["close"]) for r in rs]
                cached += 1
            else:
                closes = fetch_sohu_closes(t["stock_code"], start, end)
            amp = annualized_vol(closes) if algo == "ann_vol" else amplitude_of(closes)
            if amp is None:
                failed.append(t["code"])
                reason = ("无有效收盘价或年化波动率样本不足" if algo == "ann_vol"
                          else "无有效收盘价或区间最高/最低计算失败")
                log_fetch_error("score_amplitude", t["code"], t["name"], reason,
                                f"正股 {sc} · 价格点数 {len(closes)} · 缓存命中 {has_today} · 算法 {algo}")
                if algo == "ann_vol":
                    with db() as conn:
                        conn.execute("UPDATE bonds SET amplitude=NULL, vol_score=0 WHERE code=?",
                                     (t["code"],))
                yield sse_event({"type": "progress", "i": success + len(failed), "total": len(targets),
                                 "code": t["code"], "name": t["name"], "status": "fail",
                                 "amp": None, "vol_score": None, "cached": has_today, "reason": reason})
                continue
            if algo == "ann_vol":
                pending.append((t["code"], amp))
                with db() as conn:
                    conn.execute("UPDATE bonds SET amplitude=?, vol_score=0 WHERE code=?",
                                 (amp, t["code"]))
            else:
                vs = vol_score(amp, vp["ampThresholds"])
                with db() as conn:
                    conn.execute("UPDATE bonds SET amplitude=?, vol_score=? WHERE code=?",
                                 (amp, vs, t["code"]))
            if not has_today:
                with db() as conn:
                    conn.executemany(
                        "INSERT OR REPLACE INTO price_series(code,trade_date,close,captured_at) VALUES(?,?,?,?)",
                        [(sc, d, c, captured) for d, c in closes])
            success += 1
            status = "ok"
            if not has_today:
                time.sleep(0.2 + random.random() * 0.1)  # 200-300ms 随机延迟
        except Exception as e:
            failed.append(t["code"])
            reason = str(e)
            status = "fail"
            log_fetch_error("score_amplitude", t["code"], t["name"], e,
                            f"正股 {sc} · 缓存命中 {has_today} · {SOHU_HIS}")
        yield sse_event({"type": "progress", "i": success + len(failed), "total": len(targets),
                         "code": t["code"], "name": t["name"], "status": status,
                         "amp": amp, "vol_score": vs, "cached": has_today, "reason": reason})

    # 新算法：全量计算完成后统一按年化波动率分位数排名并写入价格分
    score_note = ""
    if algo == "ann_vol":
        scores = quantile_vol_scores(pending, vp["volBandPct"], vp["volScoreMax"], vp["volScoreMin"])
        with db() as conn:
            conn.executemany("UPDATE bonds SET vol_score=? WHERE code=?",
                             [(scores.get(r["code"], 0), r["code"]) for r in
                              conn.execute("SELECT code FROM bonds").fetchall()])
        score_note = (f"按 {len(scores)} 只正股近3年年化波动率降序分位数打分："
                      f"每 {vp['volBandPct']:g}% 一档，最高 {vp['volScoreMax']} 分、"
                      f"每档递减 1 分至最低 {vp['volScoreMin']} 分")
        yield sse_event({"type": "scoring", "algo": algo, "score_count": len(scores),
                         "note": score_note})
    with db() as conn:
        conn.execute(
            "INSERT INTO amplitude_runs(captured_at,start_date,end_date,code_count,success_count,raw_note) "
            "VALUES(?,?,?,?,?,?)",
            (captured, start, end, len(targets), success,
             json.dumps({"algo": algo, "failed": failed}, ensure_ascii=False)))
    ts_note = " / ".join(f">{t:g}→{(i + 1) * 2}" for i, t in enumerate(vp["ampThresholds"]))
    formula = ("正股近3年年化波动率 = 对数收益率样本标准差 × √242；"
               f"价格分按全部标的分位数排名（每 {vp['volBandPct']:g}% 一档，"
               f"{vp['volScoreMax']} 分起每档递减 1 分至 {vp['volScoreMin']} 分）"
               if algo == "ann_vol" else
               "振幅 = (区间最高收盘价 - 最低收盘价) / 最低收盘价；分档 " + ts_note)
    yield sse_event({"type": "done", "ok": True, "success": success, "failed": failed,
                     "total": len(targets), "cached": cached, "start_date": start,
                     "end_date": end, "captured_at": captured, "algo": algo,
                     "vol_params": vp, "formula": formula, "score_note": score_note})


@app.route("/api/score/refresh", methods=["POST"])
def api_score_refresh():
    """JSON 接口（兼容）：汇总返回，逐条进度请用 /api/score/refresh/stream。"""
    body = request.get_json(silent=True) or {}
    result = None
    for frame in score_refresh_events(body):
        obj = json.loads(frame[len("data: "):].strip())
        if obj.get("type") == "done":
            result = obj
    return jresp(result or {"ok": False, "error": "未产生结果"})


@app.route("/api/score/refresh/stream", methods=["POST"])
def api_score_refresh_stream():
    """流式接口：每算完一条立即推送进度事件。"""
    body = request.get_json(silent=True) or {}
    return sse_response(score_refresh_events(body))


@app.route("/api/score/status")
def api_score_status():
    with db() as conn:
        rs = conn.execute("SELECT * FROM amplitude_runs ORDER BY id DESC LIMIT 10").fetchall()
        pts = conn.execute("SELECT COUNT(*) AS c FROM price_series").fetchone()["c"]
    return jresp({"price_points": pts, "rows": [dict(r) for r in rs]})


@app.route("/api/price/codes")
def api_price_codes():
    """列出已有历史收盘价的标的（正股代码 + 正股名称），供前端下拉选择。"""
    with db() as conn:
        rs = conn.execute("""
            SELECT p.code, COALESCE(b.stock_name, p.code) AS name,
                   COUNT(*) AS points, MIN(p.trade_date) AS first_date,
                   MAX(p.trade_date) AS last_date
            FROM price_series p LEFT JOIN bonds b ON b.stock_code = p.code
            GROUP BY p.code ORDER BY p.code
        """).fetchall()
    return jresp({"rows": [dict(r) for r in rs]})


@app.route("/api/price/series")
def api_price_series():
    """按标的 + 时间范围返回收盘价序列，附区间统计。"""
    code = request.args.get("code", "").strip()
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()
    if not code:
        return jresp({"error": "缺少 code 参数"}, 400)
    sql = "SELECT trade_date, close FROM price_series WHERE code=?"
    args = [code]
    if start:
        sql += " AND trade_date>=?"
        args.append(start)
    if end:
        sql += " AND trade_date<=?"
        args.append(end)
    sql += " ORDER BY trade_date"
    with db() as conn:
        rs = conn.execute(sql, args).fetchall()
        name_row = conn.execute("SELECT stock_name FROM bonds WHERE stock_code=? LIMIT 1", (code,)).fetchone()
    rows = [[r["trade_date"], r["close"]] for r in rs]
    stats = {}
    if rows:
        vals = [r[1] for r in rows]
        lo, hi = min(vals), max(vals)
        lo_date = rows[vals.index(lo)][0]
        hi_date = rows[vals.index(hi)][0]
        stats = {
            "points": len(rows),
            "first_date": rows[0][0], "last_date": rows[-1][0],
            "first_close": rows[0][1], "last_close": rows[-1][1],
            "min_close": lo, "min_date": lo_date,
            "max_close": hi, "max_date": hi_date,
            "amplitude": (hi - lo) / lo if lo else 0,
            "change": (rows[-1][1] - rows[0][1]) / rows[0][1] if rows[0][1] else 0,
        }
    return jresp({"code": code, "name": (name_row["stock_name"] if name_row and name_row["stock_name"] else code),
                  "rows": rows, "stats": stats})


@app.route("/api/export")
def api_export():
    payload = bonds_payload()
    fmt = request.args.get("format", "csv").lower()
    if fmt == "json":
        return Response(
            json.dumps(payload, ensure_ascii=False, indent=2),
            mimetype="application/json; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=jisilu_bonds.json"},
        )
    out = io.StringIO()
    cols = [
        ("code", "代码"), ("name", "名称"), ("price", "现价"), ("change", "涨跌幅"),
        ("stock_code", "正股代码"), ("stock_name", "正股名称"), ("stock_price", "正股价"),
        ("pb", "正股PB"), ("convert_price", "转股价"), ("convert_value", "转股价值"),
        ("premium", "转股溢价率"), ("dual_low", "双低"), ("bond_value", "纯债价值"),
        ("rating", "评级"), ("option_value", "期权价值"), ("amplitude", "正股振幅"),
        ("put_trigger", "回售触发价"), ("redeem_trigger", "强赎触发价"),
        ("convert_ratio", "转债流通市值占比"), ("fund_holding", "基金持仓"),
        ("maturity", "到期时间"), ("remain_year", "剩余年限"), ("scale", "剩余规模（亿）"),
        ("volume", "成交额（万）"), ("turnover", "换手率"), ("ytm", "到期税前收益"),
        ("put_ytm", "回售收益"), ("rating_score", "评级分"), ("vol_score", "振幅分"),
        ("captured_at", "采集时间"),
    ]
    w = csv.writer(out)
    w.writerow([c[1] for c in cols])
    for r in payload["rows"]:
        w.writerow([r.get(c[0]) if r.get(c[0]) is not None else "" for c in cols])
    return Response(
        "\ufeff" + out.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=jisilu_bonds.csv"},
    )


if __name__ == "__main__":
    init_db()
    print("=" * 60)
    print("可转债策略本地服务已启动")
    print("打开浏览器访问: http://127.0.0.1:8765")
    print("停止服务: 在本窗口按 Ctrl+C")
    print("=" * 60)
    app.run(host="127.0.0.1", port=8765, debug=False, threaded=True)
