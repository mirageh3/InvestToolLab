# -*- coding: utf-8 -*-
"""基金数据源：候选框、历史净值、日内估值。

多源容错，逐条返回来源标识；所有接口失败返回空值不抛异常。
"""
import json
import re
import time
import random

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept": "*/*"}

# 可视化页面链接（跳转用，非接口返回值）
# 净值源与估值源分开：天天基金网页版已不展示盘中估值（只有净值），
# 故 fundcomapi 估值源的落地页用能显示盘中估值的 dayfund 基金页。
PAGE_URLS = {
    "pingzhongdata": "https://fund.eastmoney.com/{code}.html",
    "lsjz": "https://fund.eastmoney.com/{code}.html",
    "fundcomapi": "https://www.dayfund.com.cn/fund/{code}.html",
    "dayfund": "https://www.dayfund.com.cn/fund/{code}.html",
    "sina": "https://finance.sina.com.cn/fund/quotes/{code}/bc.shtml",
    "cache": "https://fund.eastmoney.com/{code}.html",
}


def source_page(code, source):
    tpl = PAGE_URLS.get(source or "", PAGE_URLS["pingzhongdata"])
    return tpl.format(code=code)


def estimate_page(code, source=None):
    """日内估值跳转：严格按实际返回数据的源映射到对应可视化页面。"""
    # 估值源与净值源共用映射表；无估值记录时返回空，不伪造链接
    if not source:
        return ""
    tpl = PAGE_URLS.get(source)
    return tpl.format(code=code) if tpl else ""


def suggest(keyword, limit=10):
    """基金候选框：代码或名称联想。天天基金 fundsuggest 接口。"""
    key = (keyword or "").strip()
    if not key:
        return []
    url = "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx"
    try:
        r = requests.get(url, params={"m": 1, "key": key}, headers=HEADERS, timeout=12)
        data = r.json()
        out = []
        for d in (data.get("Datas") or [])[:limit]:
            code = str(d.get("CODE") or d.get("_id") or "").strip()
            name = str(d.get("NAME") or "").strip()
            if not code:
                continue
            out.append({"code": code, "name": name,
                        "type": d.get("CATEGORYDESC") or "", "source": "fundsuggest"})
        return out
    except Exception:
        return []


def fetch_nav_lsjz(code, days=180):
    """实时历史净值接口（api.fund.eastmoney.com/f10/lsjz），更新比静态 pingzhongdata 及时。

    分页拉满 days 条，返回 (rows[(date,nav)], name, source)。
    """
    url = "https://api.fund.eastmoney.com/f10/lsjz"
    headers = dict(HEADERS, Referer="https://fundf10.eastmoney.com/jjjz_%s.html" % code)
    picked = []
    page = 1
    per = 20  # 接口单页上限 20 条
    while len(picked) < days:
        try:
            r = requests.get(url, params={"fundCode": code, "pageIndex": page, "pageSize": per},
                             headers=headers, timeout=15)
            data = r.json().get("Data") or {}
            rows = data.get("LSJZList") or []
            if not rows:
                break
            for it in rows:
                d, v = it.get("FSRQ"), it.get("DWJZ")
                if d and v not in (None, ""):
                    try:
                        picked.append((str(d)[:10], float(v)))
                    except ValueError:
                        pass
            if len(rows) < per:
                break
            page += 1
        except Exception:
            break
    return (picked[:days], "", "lsjz") if picked else ([], "", "lsjz")


def fetch_nav_pingzhongdata(code, days=180):
    """静态 JS 历史净值（备用），含基金名称。返回 (rows[(date,nav)], name, source)。"""
    url = "https://fund.eastmoney.com/pingzhongdata/%s.js?" % code
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        text = r.content.decode("utf-8-sig", errors="ignore")
        m = re.search(r'fS_name\s*=\s*"([^"]+)"', text)
        name = m.group(1).strip() if m else ""
        m = re.search(r'Data_netWorthTrend\s*=\s*(\[.*?\])\s*;', text, re.S)
        if not m:
            return [], name, "pingzhongdata"
        arr = json.loads(m.group(1))
        picked = []
        for it in arr[-days:]:
            ts = it.get("x")
            nav = it.get("y")
            if ts is None or nav is None:
                continue
            dt = time.gmtime(ts / 1000.0 + 8 * 3600)
            date = "%04d-%02d-%02d" % (dt.tm_year, dt.tm_mon, dt.tm_mday)
            picked.append((date, float(nav)))
        picked.reverse()
        return picked, name, "pingzhongdata"
    except Exception:
        return [], "", "pingzhongdata"


def fetch_nav(code, days=180):
    """历史单位净值：pingzhongdata 提供 180 天底座，lsjz 实时接口覆盖并补新日期。

    lsjz 分页上限约 100 条但更新更及时；两者合并既保证 180 天长度，
    又能第一时间拿到当日新净值。返回 (rows[(date,nav)], name, source)。
    """
    rows1, _, _ = fetch_nav_lsjz(code, days)
    rows2, name, _ = fetch_nav_pingzhongdata(code, days)
    merged = {}
    for d, v in rows2:
        merged[d] = (v, "pingzhongdata")
    for d, v in rows1:
        merged[d] = (v, "lsjz")
    if not merged:
        return [], name, ""
    dates = sorted(merged.keys(), reverse=True)[:days]
    # 最新一条的来源即为本次生效数据源
    src = merged[dates[0]][1]
    return [(d, merged[d][0]) for d in dates], name, src


def _timed(fetch_fn, code):
    t0 = time.time()
    try:
        return fetch_fn(code), time.time() - t0
    except Exception:
        return None, time.time() - t0


def fetch_estimate(code):
    """日内估值：多源容错。返回 (val, growth, est_date, est_time, source, ok)。

    顺序：fundcomapi → dayfund.com.cn → sina。全部失败返回 ok=False。
    """
    # 源1：天天基金新版
    try:
        r = requests.get(
            "https://fundcomapi.tiantianfunds.com/mm/newCore/FundValuationLast",
            params={"FCODES": code, "FIELDS": "FCODE,SHORTNAME,GSZZL,GZTIME,GSZ,NAV,PDATE"},
            headers=HEADERS, timeout=12)
        d = (r.json().get("data") or [])
        if d:
            it = d[0]
            gsz = it.get("GSZ")
            if gsz not in (None, "", "-"):
                gz = it.get("GZTIME") or ""
                return (float(gsz), it.get("GSZZL"), gz[:10],
                        gz[11:16] if len(gz) >= 16 else "", "fundcomapi", True)
    except Exception:
        pass

    # 源2：dayfund.com.cn（实测多为空串，空则跳过）
    try:
        r = requests.get(
            "https://www.dayfund.com.cn/ajs/ajaxdata.shtml",
            params={"showtype": "getfundvalue", "fundcode": code},
            headers=dict(HEADERS, Referer="https://www.dayfund.com.cn/"), timeout=10)
        parts = r.text.split("|")
        if len(parts) >= 11 and parts[7].strip():
            return (float(parts[7]), parts[5], parts[9], parts[10], "dayfund", True)
    except Exception:
        pass

    # 源3：新浪
    try:
        r = requests.get(
            "https://hq.sinajs.cn/list=f_" + code,
            headers=dict(HEADERS, Referer="https://finance.sina.com.cn/"), timeout=10)
        txt = r.content.decode("gbk", errors="ignore")
        m = re.search(r'"([^"]*)"', txt)
        if m:
            parts = m.group(1).split(",")
            if len(parts) >= 4 and parts[3] not in ("", "0.000"):
                return (float(parts[3]), parts[2] if len(parts) > 2 else None,
                        parts[0], "", "sina", True)
    except Exception:
        pass

    return None, None, None, None, "", False
