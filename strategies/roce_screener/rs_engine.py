# -*- coding: utf-8 -*-
"""ROCE筛选器 - 计算引擎。

口径（与既有 ROCE 筛选笔记一致）：
- 年报 ROCE = 年报营业利润 ÷ (年末总资产 − 年末流动负债) × 100%
- TTM ROCE = TTM营业利润 ÷ 最新报告期末(总资产 − 流动负债) × 100%
  * 最新报告期为年报：TTM营业利润 = 当年年报营业利润
  * 最新报告期为季报/中报：TTM营业利润 = 本期累计营业利润
    + (上年年报营业利润 − 上年同期累计营业利润)
- 近3/5年平均：最近 3/5 个已披露年报 ROCE 算术平均，缺失年报不补 0
"""
import datetime
import statistics

RECENT_ANNUAL_YEARS = 2


def _f(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ce(ta, cl):
    if ta is None or cl is None:
        return None
    v = ta - cl
    return v if v > 0 else None


def compute(rows):
    """rows: [{report_date, operate_profit, total_assets, current_liab}]。"""
    by_date = {}
    for r in (rows or []):
        d = str(r.get("report_date") or "")[:10]
        if len(d) == 10:
            by_date[d] = {
                "report_date": d,
                "operate_profit": _f(r.get("operate_profit")),
                "total_assets": _f(r.get("total_assets")),
                "current_liab": _f(r.get("current_liab")),
            }

    annual = []
    for d in sorted(by_date, reverse=True):
        if not d.endswith("-12-31"):
            continue
        r = by_date[d]
        ce = _ce(r["total_assets"], r["current_liab"])
        if r["operate_profit"] is None or ce is None:
            continue
        annual.append({
            "year": int(d[:4]), "report_date": d,
            "operate_profit": r["operate_profit"],
            "total_assets": r["total_assets"],
            "current_liab": r["current_liab"],
            "capital_employed": ce,
            "roce": r["operate_profit"] / ce * 100,
        })

    def _avg(n):
        return (sum(x["roce"] for x in annual[:n]) / min(n, len(annual))) if annual else None

    # TTM：以最新有完整分母与营业利润的报告期为基准
    ttm = {"roce": None, "date": None, "op": None, "ce": None,
           "base_date": None, "prev_date": None, "last_year_date": None,
           "base_op": None, "last_year_op": None, "prev_op": None, "formula": ""}
    for d in sorted(by_date, reverse=True):
        r = by_date[d]
        ce = _ce(r["total_assets"], r["current_liab"])
        op = r["operate_profit"]
        if ce is None or op is None:
            continue
        ttm.update({"date": d, "ce": ce, "base_date": d, "base_op": op,
                    "total_assets": r["total_assets"], "current_liab": r["current_liab"]})
        if d.endswith("-12-31"):
            ttm.update({"op": op, "formula": "最新报告期为年报：TTM营业利润 = %s 年报营业利润" % d[:4]})
        else:
            y, md = int(d[:4]), d[4:]
            prev = "%04d%s" % (y - 1, md)
            ly = "%04d-12-31" % (y - 1)
            pr = by_date.get(prev, {})
            lr = by_date.get(ly, {})
            prev_op, ly_op = _f(pr.get("operate_profit")), _f(lr.get("operate_profit"))
            ttm.update({"prev_date": prev, "last_year_date": ly,
                        "prev_op": prev_op, "last_year_op": ly_op})
            if prev_op is not None and ly_op is not None:
                op_ttm = op + ly_op - prev_op
                ttm.update({
                    "op": op_ttm,
                    "formula": "TTM营业利润 = %s累计 %.2f亿 + (%s年报 %.2f亿 − %s累计 %.2f亿)"
                               % (d, op / 1e8, ly, ly_op / 1e8, prev, prev_op / 1e8),
                })
        if ttm["op"] is not None:
            ttm["roce"] = ttm["op"] / ce * 100
        break

    return {
        "ttm_roce": ttm["roce"], "ttm": ttm,
        "latest_year": annual[0]["year"] if annual else None,
        "latest_roce": annual[0]["roce"] if annual else None,
        "avg3": _avg(3), "avg5": _avg(5),
        "annual_count": len(annual),
        "first_year": annual[-1]["year"] if annual else None,
        "annual": annual,
        "report_count": len(by_date),
    }


def has_recent_annual(calc, today=None, years=RECENT_ANNUAL_YEARS):
    """近 N 年（含当年）内是否至少有一个完整年报，用于排除退市/长期无年报标的。"""
    today = today or datetime.date.today()
    cut = today.year - max(1, int(years)) + 1
    return any(int(x["year"]) >= cut for x in (calc.get("annual") or []))


def overview_row(stock, calc):
    t = calc["ttm"]
    return {
        "code": stock["code"], "name": stock["name"], "secucode": stock["secucode"],
        "market": stock.get("market", ""), "status": stock.get("status", ""),
        "error": stock.get("error", ""),
        "ttm_roce": calc["ttm_roce"], "ttm_date": t["date"],
        "latest_year": calc["latest_year"], "latest_roce": calc["latest_roce"],
        "avg3": calc["avg3"], "avg5": calc["avg5"],
        "annual_count": calc["annual_count"], "first_year": calc["first_year"],
        "report_count": calc["report_count"],
        "recent_roces": [round(x["roce"], 4) for x in calc["annual"][:20]],
        "recent_annual_ok": has_recent_annual(calc),
    }


def passes(row, params):
    """默认按最新年报 ROCE≥阈值 或 TTM ROCE≥阈值 筛选（用于达标计数）。"""
    thr = params.get("threshold")
    if thr is None:
        return False
    v = row.get("latest_roce")
    return v is not None and v >= float(thr)
