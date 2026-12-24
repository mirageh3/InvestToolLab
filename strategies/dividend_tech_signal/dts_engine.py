# -*- coding: utf-8 -*-
"""红利类指数技术买卖点 - 计算引擎。

周线 SMA（含当周运行值，与通达信盘中周线口径一致）：
  买点 = 现价跌破 N 周均线；卖点 = 现价涨超 N 周均线 ×(1 + 卖出阈值)
纯价格判定，不追踪持仓与历史买卖状态。
"""
import datetime

DEFAULT_PARAMS = {
    "ma_weeks": [144, 175, 350],
    "sell_ups": [0.125, 0.15, 0.30],
    "use_realtime": True,
    "max_dev": 0.15,
    "chart_weeks": 120,
}


def default_params():
    return {
        "ma_weeks": list(DEFAULT_PARAMS["ma_weeks"]),
        "sell_ups": list(DEFAULT_PARAMS["sell_ups"]),
        "use_realtime": True,
        "max_dev": DEFAULT_PARAMS["max_dev"],
        "chart_weeks": DEFAULT_PARAMS["chart_weeks"],
    }


def normalize_params(params):
    p = default_params()
    if not isinstance(params, dict):
        return p
    weeks = params.get("ma_weeks")
    ups = params.get("sell_ups")
    if isinstance(weeks, list) and weeks:
        try:
            ws = [int(x) for x in weeks if int(x) > 0]
            if ws:
                p["ma_weeks"] = ws[:5]
        except (ValueError, TypeError):
            pass
    if isinstance(ups, list) and ups:
        try:
            us = [float(x) for x in ups if float(x) >= 0]
            if us:
                p["sell_ups"] = us[:5]
        except (ValueError, TypeError):
            pass
    # 档数对齐：多的截断，少的用最后一档补齐
    n = len(p["ma_weeks"])
    while len(p["sell_ups"]) < n:
        p["sell_ups"].append(p["sell_ups"][-1] if p["sell_ups"] else 0.15)
    p["sell_ups"] = p["sell_ups"][:n]
    if "use_realtime" in params:
        p["use_realtime"] = bool(params["use_realtime"])
    try:
        p["max_dev"] = max(0.01, min(0.50, float(params.get("max_dev", p["max_dev"]))))
    except (ValueError, TypeError):
        pass
    try:
        p["chart_weeks"] = max(20, min(400, int(params.get("chart_weeks", p["chart_weeks"]))))
    except (ValueError, TypeError):
        pass
    return p


def week_key(d):
    s = str(d).replace("-", "")
    try:
        return datetime.date(int(s[:4]), int(s[4:6]), int(s[6:8])).isocalendar()[:2]
    except Exception:
        return (0, 0)


def weekly_series(dates, closes):
    """按 ISO 周聚合，取每周最后一个交易日的收盘价。"""
    wk_dates, wk_closes = [], []
    last_key = None
    for d, c in zip(dates, closes):
        k = week_key(d)
        if k != last_key:
            wk_dates.append(str(d))
            wk_closes.append(float(c))
            last_key = k
        else:
            wk_closes[-1] = float(c)
            wk_dates[-1] = str(d)
    return wk_dates, wk_closes


def sma_at(wk_closes, idx, win):
    """含当周运行值的 win 周 SMA；预热不足返回 None。"""
    if idx < win - 1 or win <= 0:
        return None
    return sum(wk_closes[idx - win + 1: idx + 1]) / float(win)


def compute(dates, closes, params=None, price_info=None):
    """返回三档线位、达成情况、周线序列与历史买卖点标注。"""
    p = normalize_params(params)
    if not dates or not closes:
        return {"lines": [], "weekly": [], "markers": [], "triggered": [],
                "price": None, "params": p}
    wk_dates, wk_closes = weekly_series(dates, closes)
    n = len(wk_closes)
    wi = n - 1
    px = wk_closes[-1]
    lines = []
    for L, sup in zip(p["ma_weeks"], p["sell_ups"]):
        ma = sma_at(wk_closes, wi, L)
        if ma is None:
            lines.append({"win": L, "sell_up": sup, "ma": None, "sell": None,
                          "buy_trig": False, "sell_trig": False,
                          "dist_buy": None, "dist_sell": None, "status": "预热不足",
                          "need_weeks": L - n})
            continue
        sell = ma * (1 + sup)
        buy_trig = px < ma
        sell_trig = px > sell
        status = "已到买点" if buy_trig else ("已到卖点" if sell_trig else "未触发")
        lines.append({
            "win": L, "sell_up": sup, "ma": ma, "sell": sell,
            "buy_trig": buy_trig, "sell_trig": sell_trig,
            "dist_buy": ma / px - 1, "dist_sell": sell / px - 1,
            "status": status, "need_weeks": 0,
        })
    # 图表序列：全部均线先算好，只截取最近 chart_weeks 周输出
    start = max(0, n - p["chart_weeks"])
    weekly = []
    markers = []
    prev_state = {}
    for i in range(start, n):
        row = {"date": wk_dates[i], "close": wk_closes[i]}
        for ln in lines:
            L = ln["win"]
            ma = sma_at(wk_closes, i, L)
            row["ma_%d" % L] = ma
            row["buy_%d" % L] = ma
            row["sell_%d" % L] = None if ma is None else ma * (1 + ln["sell_up"])
            if ma is not None:
                state = 1 if wk_closes[i] < ma else (-1 if wk_closes[i] > row["sell_%d" % L] else 0)
                old = prev_state.get(L, 0)
                if state != 0 and old != state:
                    markers.append({"date": wk_dates[i], "close": wk_closes[i],
                                    "type": "buy" if state == 1 else "sell", "win": L})
                prev_state.setdefault(L, 0)
                if state != 0:
                    prev_state[L] = state
        weekly.append(row)
    triggered = []
    for ln in lines:
        if ln["buy_trig"]:
            triggered.append("买点(%dw)" % ln["win"])
        elif ln["sell_trig"]:
            triggered.append("卖点(%dw)" % ln["win"])
    return {
        "lines": lines,
        "weekly": weekly,
        "markers": markers,
        "triggered": triggered,
        "price": price_info or {"value": px, "date": wk_dates[-1], "source": "收盘价", "note": "收盘"},
        "params": p,
    }


def explain(dates, closes, params=None):
    """溯源文本，便于排查计算口径。"""
    r = compute(dates, closes, params)
    out = ["周线数：%d，现价 %.2f（%s，%s）" % (
        len(weekly_series(dates, closes)[0]), r["price"]["value"],
        r["price"]["date"], r["price"]["source"])]
    for ln in r["lines"]:
        if ln["ma"] is None:
            out.append("%dw：预热不足，尚缺 %d 周" % (ln["win"], ln["need_weeks"]))
        else:
            out.append("%dw：均线 %.2f，买点 %.2f（距 %.2f%%），卖点 %.2f（距 %+.2f%%）→ %s" % (
                ln["win"], ln["ma"], ln["ma"], ln["dist_buy"] * 100,
                ln["sell"], ln["dist_sell"] * 100, ln["status"]))
    return "\n".join(out)
