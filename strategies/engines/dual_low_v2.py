# -*- coding: utf-8 -*-
"""示例扩展引擎：双低轮动。

演示按《扩展策略开发规范》v2 契约实现 compute/explain/default_params。
把 dual-low.json 的 enabled 改为 true、engine 设为 "dual_low_v2" 即可在前端启用。
"""


def default_params():
    return {
        "score_threshold": 7,       # 达标线
        "weight_dual_low": 1.0,     # 双低权重
        "target_rates": [1, 3, 5],  # 三线目标收益率(%)
    }


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def compute(rows, params):
    """双低策略：评分 = (100 - 双低值)×权重归一化；三线用固定目标收益率档。"""
    out = []
    ds = [_num(r.get("dual_low")) for r in rows]
    valid = [d for d in ds if d is not None]
    lo, hi = (min(valid), max(valid)) if valid else (0, 1)
    span = (hi - lo) or 1
    rates = params.get("target_rates") or [1, 3, 5]

    for r in rows:
        d = _num(r.get("dual_low"))
        # 双低值越低越好，归一化到 0-10
        sc = round((1 - (d - lo) / span) * 10, 2) if d is not None else 0.0
        price = _num(r.get("price"))
        j = _num(r.get("ytm_after_tax"))
        years = _num(r.get("remain_year")) or 1
        if years <= 0:
            years = 1

        def line(pct):
            if price is None or j is None or j <= 0:
                return None
            return round(price * ((1 + j) / (1 + pct / 100.0)) ** years, 3)

        buy = [line(x) for x in rates]
        px = price
        hit = -1
        for i, lv in enumerate(buy):
            if px is not None and lv is not None and px <= lv:
                hit = i
                break
        item = dict(r)
        item.update({
            "score": sc,
            "buy_lines": buy,
            "hit_index": hit,
            "rules": rates,
            "_engine_note": "双低=%s 归一化区间[%.1f,%.1f]" % (d, lo, hi),
        })
        out.append(item)
    return out


def explain(row, params):
    rates = params.get("target_rates") or [1, 3, 5]
    return {
        "策略": "双低轮动（示例引擎）",
        "双低值": row.get("dual_low"),
        "综合分": row.get("score"),
        "归一化说明": row.get("_engine_note", ""),
        "三线目标收益率": "%s%% / %s%% / %s%%" % tuple(rates),
        "三线价格": row.get("buy_lines"),
        "命中档位": row.get("hit_index"),
        "参数": params,
    }
