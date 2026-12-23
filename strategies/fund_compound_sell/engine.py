# -*- coding: utf-8 -*-
"""基金复式卖出策略 - 计算引擎。

逐档递推：以基准日为起点，求区间最高净值 H_max；
当前值相对 H_max 的回撤达到本档阈值即触发提示；
手动卖出后基准日重置为卖出日、档位+1、阈值递减 step。

日内用估值、盘后用已披露净值，两列独立计算，清仓后停止。
"""
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fund_db

NAV_FRESH_HOURS = 0  # 当日净值判定：只认 trade_date == 今日


def default_params():
    return {
        "r0": 0.10,        # 首档回撤阈值
        "step": 0.02,      # 每档递减
        "nmax": 5,         # 档位上限
        "sell_ratio": "1/3",  # 默认卖出比例（分数）
    }


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _norm_date(v):
    """把 2026-12-23 / 12-23 / 2026-12-23 15:00 / 20261223 统一成 YYYY-MM-DD。"""
    if v is None:
        return None
    s = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
    if m:
        return "%s-%s-%s" % m.groups()
    m = re.match(r"^(\d{1,2})-(\d{1,2})$", s)
    if m:
        return "%04d-%02d-%02d" % (datetime.now().year, int(m.group(1)), int(m.group(2)))
    return None


def ratio_text(r):
    """把卖出比例统一成可展示文本。"""
    return str(r or "1/3").strip()


def tier_threshold(fund, tier, params):
    """第 tier 档（0-based）的回撤阈值。"""
    r0 = _num(fund.get("r0")) if _num(fund.get("r0")) is not None else _num(params.get("r0")) or 0.10
    step = _num(fund.get("step")) if _num(fund.get("step")) is not None else _num(params.get("step")) or 0.02
    return max(0.0, r0 - tier * step)


def drawdown_series(values, current, threshold):
    """给定基准日以来的值序列与当前值，返回 (H_max, 回撤, 是否触发)。"""
    valid = [v for v in values if v is not None]
    if not valid or current is None:
        return None, None, False
    hmax = max(valid + [current])
    if hmax <= 0:
        return None, None, False
    dd = (current - hmax) / hmax
    return hmax, dd, (dd <= -threshold)


def compute(rows, params):
    """rows 为基金列表，每条含 code/name/r0/step/nmax/cleared/base_date/base_nav
    及 nav_series[(date,nav)]、estimate、estimate_date、today。
    返回带 signal_intraday / signal_after / dd_* / hmax_* 等字段的 rows。
    """
    p = dict(default_params())
    p.update(params or {})
    out = []
    for r in rows:
        item = dict(r)
        cleared = bool(r.get("cleared"))
        tier = int(r.get("tier") or 0)
        nmax = int(r.get("nmax") or p["nmax"])
        thr = tier_threshold(r, tier, p)
        item["tier"] = tier
        item["threshold"] = thr
        item["sell_ratio"] = ratio_text(r.get("sell_ratio") or p["sell_ratio"])

        if cleared or tier >= nmax:
            item.update(signal_intraday=False, signal_after=False,
                        dd_intraday=None, dd_after=None,
                        hmax_intraday=None, hmax_after=None,
                        nav_fallback=False, used_nav_date=None,
                        est_fallback=False, used_est_date=None,
                        nav_updated=False, estimate_updated=False,
                        note="已清仓" if cleared else "已达档位上限")
            out.append(item)
            continue

        today = r.get("today")
        series = r.get("nav_series") or []
        # 盘后：只用已披露净值，且最后一笔必须是今日，否则标记未更新
        # 序列按 trade_date DESC 排列，索引 0 为最新净值
        dated = [(d, v) for d, v in series if v is not None]
        last_nav_date = r.get("last_nav_date")
        nav_updated = bool(last_nav_date and today and str(last_nav_date)[:10] == str(today)[:10])
        current_nav = dated[0][1] if dated else None
        used_nav_date = str(dated[0][0])[:10] if dated else None
        hmax_after, dd_after, hit_after = drawdown_series(
            [v for d, v in dated], current_nav, thr)
        # 当日净值未更新：仍用最近一个交易日数据计算，但标记实际使用日期
        if dated:
            nav_fallback = not nav_updated
        else:
            nav_fallback = False
            dd_after, hit_after = None, False

        # 日内：用估值。QDII 等基金因海外时差无当日实时估值，估值日期可能滞后
        # 或等于最近净值日期；只要估值有效且不早于最新净值日期，就参与回撤计算，
        # 并在非当日时标注实际估值日期，避免"有估值却显示估值未更新"。
        est = _num(r.get("estimate"))
        est_raw = r.get("estimate_date")
        est_date = _norm_date(est_raw)
        if not est_date and r.get("estimate_captured_at"):
            est_date = _norm_date(r["estimate_captured_at"])
        if est is not None and dated:
            # 估值日期不早于最新净值日期（或等于最新净值日期，QDII 沿用净值作估值）
            fresh_enough = (not est_date) or (used_nav_date and est_date >= used_nav_date)
            est_updated = bool(fresh_enough)
            used_est_date = est_date or used_nav_date
            est_fallback = bool(est_updated and today and est_date and str(est_date)[:10] != str(today)[:10])
            if est_updated:
                hmax_intra, dd_intra, hit_intra = drawdown_series([v for d, v in dated], est, thr)
            else:
                hmax_intra, dd_intra, hit_intra = None, None, False
        else:
            est_updated, est_fallback = False, False
            used_est_date = None
            hmax_intra, dd_intra, hit_intra = None, None, False

        item.update(
            signal_intraday=hit_intra, signal_after=hit_after,
            dd_intraday=dd_intra, dd_after=dd_after,
            hmax_intraday=hmax_intra, hmax_after=hmax_after,
            nav_updated=nav_updated, estimate_updated=est_updated,
            nav_fallback=nav_fallback, used_nav_date=used_nav_date,
            est_fallback=est_fallback, used_est_date=used_est_date,
            note=(r.get("note") or ""),
        )
        out.append(item)
    return out


def explain(row, params):
    p = dict(default_params())
    p.update(params or {})
    return {
        "策略": "基金复式卖出",
        "基金": row.get("name"),
        "代码": row.get("code"),
        "当前档位": row.get("tier"),
        "本档阈值": "%.2f%%" % ((row.get("threshold") or 0) * 100),
        "最高净值": row.get("hmax_after"),
        "盘后回撤": (("%.2f%%" % (row["dd_after"] * 100)) +
                  ("（用 %s 净值）" % row["used_nav_date"] if row.get("nav_fallback") else "")) if row.get("dd_after") is not None else "无净值数据",
        "日内回撤": ("%.2f%%" % (row["dd_intraday"] * 100)) if row.get("dd_intraday") is not None else "估值未更新",
        "日内信号": "触发" if row.get("signal_intraday") else "未触发",
        "盘后信号": "触发" if row.get("signal_after") else "未触发",
        "卖出比例": ratio_text(row.get("sell_ratio")),
        "参数": p,
    }
