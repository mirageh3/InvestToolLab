# -*- coding: utf-8 -*-
"""分红率计算器 - 口径与特别分红识别引擎。

所有股息率统一按「报价币种每股/每份分红 ÷ 现价（或净值）」计算：
- 常态年度股息率（主口径）：剔除特别分红后，最近 N 个自然年度分红均值 ÷ 现价
- 近1年（TTM）股息率：最近 12 个月实际到手分红合计 ÷ 现价
- 近N年平均股息率：手动时间段总分红 ÷ 月数 × 12 ÷ 现价（与 ETF 策略一致）
- 今年已分红金额：本年度已除息分红合计，附对应股息率
- 静态股息率：最近完整自然年度（最新年报年度）实际除息分红 ÷ 现价（全类型）
- 个股 ROCE：年报营业利润 ÷ (年末总资产 − 年末流动负债)，汇总最新年报、近3/5年平均
"""
import datetime
import statistics

MONTH_DAYS = 30.4375


def default_params():
    return {"special_mult": 2.0, "normal_years": 3, "include_plan": False,
            "exclude_special": True}


def normalize_params(p):
    d = default_params()
    if not isinstance(p, dict):
        return d
    try:
        d["special_mult"] = max(1.1, min(10.0, float(p.get("special_mult", d["special_mult"]))))
    except (TypeError, ValueError):
        pass
    try:
        d["normal_years"] = max(1, min(10, int(p.get("normal_years", d["normal_years"]))))
    except (TypeError, ValueError):
        pass
    d["include_plan"] = bool(p.get("include_plan", d["include_plan"]))
    d["exclude_special"] = bool(p.get("exclude_special", d["exclude_special"]))
    return d


def minus_years(d, n):
    try:
        return d.replace(year=d.year - n)
    except ValueError:
        return d.replace(year=d.year - n, day=28)


def eff_date(r):
    return r.get("ex_date") or r.get("ann_date") or ""


def mark_special(records, mult=2.0, window=8):
    """识别特别分红：同时显著高于近 window 笔中位数与前后 2 年邻域中位数。

    双基准可避免「分红水平趋势性下移」被误判为早期特别分红，也避免
    早年小额分红拉低基准导致近年正常分红被误判。需要至少 3 笔有效样本。
    """
    impl = [r for r in records
            if not r.get("excluded")
            and r.get("progress") in ("实施", "基金分红", "")
            and 0 < (r.get("per_share_rmb") or 0) < 100]
    impl.sort(key=lambda x: eff_date(x))
    sample = [float(r["per_share_rmb"]) for r in impl[-max(3, int(window)):]]
    if len(sample) < 3:
        for r in records:
            r["special"] = 0
        return 0
    recent_med = statistics.median(sample)
    if recent_med <= 0:
        for r in records:
            r["special"] = 0
        return 0
    thr_base = recent_med * float(mult)
    cnt = 0
    for r in records:
        v = float(r.get("per_share_rmb") or 0)
        d = eff_date(r)
        try:
            yr = int(d[:4])
        except (ValueError, TypeError):
            r["special"] = 0
            continue
        if not (0 < v < 100) or v <= thr_base:
            r["special"] = 0
            continue
        neigh = [float(x["per_share_rmb"]) for x in impl if x is not r
                 and (eff_date(x)[:4].isdigit())
                 and abs(int(eff_date(x)[:4]) - yr) <= 2]
        nmed = statistics.median(neigh) if len(neigh) >= 2 else recent_med
        r["special"] = 1 if (nmed > 0 and v > nmed * float(mult)) else 0
        cnt += r["special"]
    return cnt


def compute(target, records, price, params=None, today=None):
    """计算全部口径。records 为 dict 列表，会被写入 special 标记。"""
    p = normalize_params(params)
    today = today or datetime.date.today()
    if isinstance(today, str):
        today = datetime.date.fromisoformat(today[:10])
    today_s = today.isoformat()
    mult = p["special_mult"]
    special_cnt_auto = mark_special(records, mult)
    include_plan = bool(target.get("include_plan", p["include_plan"]))
    exclude_special = bool(target.get("exclude_special", p["exclude_special"]))
    normal_years = int(target.get("normal_years") or p["normal_years"])
    cur = target.get("currency") or "CNY"
    kind = target.get("kind") or ""

    # 逐笔归类：预案参与时按公告日归属年度/时间段，TTM 与今年已分红只算实际除息
    for r in records:
        d = eff_date(r)
        r["eff_date"] = d
        r["is_plan"] = (r.get("progress") != "实施") or (not r.get("ex_date")) or (d > today_s)
        r["included"] = (not r.get("excluded")) and (
            include_plan or (not r["is_plan"])) and (not (exclude_special and r.get("special")))
        r["calc_date"] = (r.get("ann_date") or d) if (include_plan and r["is_plan"]) else d
    active = [r for r in records if r["included"]]
    realized = [r for r in active if not r["is_plan"] and eff_date(r) <= today_s]
    active.sort(key=lambda x: x["calc_date"])
    excluded_cnt = sum(1 for r in records if r.get("excluded"))
    special_cnt = sum(1 for r in records if r.get("special") and not r.get("excluded"))
    plan_cnt = sum(1 for r in records if r["is_plan"] and not r.get("excluded"))
    plan_sum = round(sum(float(r.get("per_share_native") or 0)
                         for r in records if r["is_plan"] and not r.get("excluded")), 6)

    # 年度汇总（最近 12 年，含 0 分红年份）
    by_year = {}
    for r in active:
        y = int(r["calc_date"][:4])
        by_year[y] = round(by_year.get(y, 0.0) + float(r.get("per_share_native") or 0), 6)
    years = list(range(today.year - 11, today.year + 1))
    yearly = []
    for y in years:
        yr_recs = [r for r in records if (r["calc_date"] or "").startswith(str(y))]
        yearly.append({
            "year": y, "amount": by_year.get(y, 0.0),
            "count": sum(1 for r in yr_recs if r["included"]),
            "special_count": sum(1 for r in yr_recs if r.get("special") and not r.get("excluded")),
            "plan_count": sum(1 for r in yr_recs if r["is_plan"] and not r.get("excluded")),
            "excluded_count": sum(1 for r in yr_recs if r.get("excluded")),
        })

    # 参与常态计算的年度（含无分红年份按 0 计）
    normal_years_list = [y for y in range(today.year - normal_years + 1, today.year + 1)]
    normal_vals = [by_year.get(y, 0.0) for y in normal_years_list]
    annual_avg = sum(normal_vals) / len(normal_vals)
    annual_med = statistics.median(normal_vals)

    # TTM 近1年
    cutoff_1y = minus_years(today, 1).isoformat()
    sum_1y = round(sum(float(r.get("per_share_native") or 0) for r in realized
                       if cutoff_1y < eff_date(r) <= today_s), 6)
    # 近N年平均（手动时间段，按归属日）
    end = (datetime.date.fromisoformat(target["avg_end"][:10])
           if target.get("avg_end") else today)
    start = (datetime.date.fromisoformat(target["avg_start"][:10])
             if target.get("avg_start") else minus_years(today, 3))
    if start >= end:
        start, end = minus_years(today, 3), today
    months = max(1.0, round((end - start).days / MONTH_DAYS, 1))
    sum_avg = round(sum(float(r.get("per_share_native") or 0) for r in active
                        if start.isoformat() < r["calc_date"] <= end.isoformat()), 6)
    annualized_avg = sum_avg / months * 12
    # 今年已分红（实际除息）
    sum_ytd = round(sum(float(r.get("per_share_native") or 0) for r in realized
                        if eff_date(r).startswith("%04d-" % today.year)), 6)
    count_ytd = sum(1 for r in realized if eff_date(r).startswith("%04d-" % today.year))
    # 静态股息率：最近完整自然年度（最新年报年度）实际除息分红，全类型适用
    static_year = today.year - 1
    static_amount = round(sum(float(r.get("per_share_native") or 0) for r in realized
                              if eff_date(r).startswith("%04d-" % static_year)), 6)

    if price and float(price) > 0:
        px = float(price)
        y_normal = annual_avg / px * 100
        y_normal_med = annual_med / px * 100
        y_1y = sum_1y / px * 100
        y_avg = annualized_avg / px * 100
        y_ytd = sum_ytd / px * 100
        y_static = (static_amount / px * 100) if static_amount is not None else None
        # 含特别分红的对照口径
        all_active = [r for r in records if r["included"] or (r.get("special") and not r.get("excluded"))]
        raw_1y = sum(float(r.get("per_share_native") or 0) for r in all_active
                     if not r["is_plan"] and cutoff_1y < eff_date(r) <= today_s)
        y_1y_raw = raw_1y / px * 100
    else:
        y_normal = y_normal_med = y_1y = y_avg = y_ytd = y_static = y_1y_raw = None

    return {
        "currency": cur, "price": price, "price_ok": bool(price and float(price) > 0),
        "include_plan": include_plan, "exclude_special": exclude_special,
        "normal_years": normal_years, "special_mult": mult,
        "avg_start": start.isoformat(), "avg_end": end.isoformat(), "avg_months": months,
        "cutoff_1y": cutoff_1y,
        "yield_normal": y_normal, "yield_normal_median": y_normal_med,
        "annual_avg": annual_avg, "annual_median": annual_med,
        "normal_years_list": normal_years_list, "normal_vals": normal_vals,
        "yield_1y": y_1y, "sum_1y": sum_1y,
        "yield_avg": y_avg, "sum_avg": sum_avg, "annualized_avg": annualized_avg,
        "ytd_amount": sum_ytd, "yield_ytd": y_ytd, "count_ytd": count_ytd,
        "static_year": static_year,
        "static_amount": static_amount, "yield_static": y_static,
        "yield_1y_with_special": y_1y_raw,
        "count_active": len(active), "count_excluded": excluded_cnt,
        "count_special": special_cnt, "count_special_auto": special_cnt_auto,
        "count_plan": plan_cnt, "plan_sum": plan_sum,
        "yearly": yearly, "records": records,
    }


def roce_summary(rows):
    """个股 ROCE 汇总：最新年报值、近 3 年与近 5 年年报算术平均。

    ROCE = 年报营业利润 ÷ (年末总资产 − 年末流动负债) × 100%。
    缺失年报不补 0（与股息率不同），按实际已披露年报数计算均值。
    """
    valid = sorted([r for r in (rows or []) if r.get("roce") is not None],
                   key=lambda x: int(x.get("year") or 0), reverse=True)
    if not valid:
        return {"latest_year": None, "latest_roce": None,
                "avg3": None, "avg5": None, "count": 0, "rows": []}
    avg = lambda n: sum(float(r["roce"]) for r in valid[:n]) / min(n, len(valid))
    return {"latest_year": int(valid[0]["year"]),
            "latest_roce": float(valid[0]["roce"]),
            "avg3": avg(3), "avg5": avg(5),
            "count": len(valid), "rows": valid}
