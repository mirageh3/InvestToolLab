# -*- coding: utf-8 -*-
"""ROCE筛选器 - 东方财富数据源与反爬限速。

名单：RPT_DMSK_TS_STOCKNEW（沪深A股）+ RPT_F10_BASIC_ORGINFO（北交所A股）
财务：RPT_F10_FINANCE_GINCOME（营业利润）+ RPT_F10_FINANCE_GBALANCE（总资产、流动负债合计）
"""
import datetime
import json
import random
import time
import urllib.parse
import urllib.request

BJT = datetime.timezone(datetime.timedelta(hours=8))
DC = "https://datacenter-web.eastmoney.com/api/data/v1/get"
UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
]
REFERERS = [
    "https://emweb.securities.eastmoney.com/",
    "https://data.eastmoney.com/",
    "https://quote.eastmoney.com/",
    "https://www.eastmoney.com/",
]


def now_bjt():
    return datetime.datetime.now(BJT)


def now_str():
    return now_bjt().strftime("%Y-%m-%d %H:%M:%S")


def random_delay(lo, hi, sleeper=time.sleep):
    lo, hi = float(lo), float(hi)
    if hi < lo:
        lo, hi = hi, lo
    d = random.uniform(max(0.0, lo), max(0.0, hi))
    if d > 0:
        sleeper(d)
    return d


def _request(params, timeout=20, sleeper=time.sleep, retry=3, retry_base=8.0):
    """单次报表请求，含随机请求头、失败指数退避重试。"""
    url = DC + "?" + urllib.parse.urlencode(params)
    last = ""
    for attempt in range(max(1, int(retry))):
        try:
            headers = {
                "User-Agent": random.choice(UAS),
                "Referer": random.choice(REFERERS),
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Connection": "close",
            }
            with urllib.request.urlopen(
                    urllib.request.Request(url, headers=headers), timeout=timeout) as r:
                j = json.loads(r.read().decode("utf-8", "ignore"))
            if j.get("success"):
                return (j.get("result") or {}).get("data") or []
            last = str(j.get("message") or j.get("code") or "接口返回失败")
            if "不存在" in last or "报表配置" in last:
                return []
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, str(e)[:80])
        if attempt + 1 < int(retry):
            backoff = float(retry_base) * (2 ** attempt) + random.uniform(0.5, 3.0)
            sleeper(backoff)
    raise RuntimeError(last or "请求失败")


def _report_all(report_name, extra_filter, columns="ALL", page_size=500,
                timeout=20, sleeper=time.sleep, retry=3, retry_base=8.0):
    """分页拉取单个报表全部数据（含失败重试与页间随机间隔）。"""
    out = []
    page = 1
    while True:
        params = {
            "reportName": report_name, "columns": columns,
            "pageNumber": page, "pageSize": page_size,
            "sortColumns": "REPORT_DATE" if report_name.startswith("RPT_F10_FINANCE") else "SECURITY_CODE",
            "sortTypes": -1 if report_name.startswith("RPT_F10_FINANCE") else 1,
            "source": "HSF10" if report_name.startswith("RPT_F10_FINANCE") else "WEB",
            "client": "PC" if report_name.startswith("RPT_F10_FINANCE") else "WEB",
        }
        if extra_filter:
            params["filter"] = extra_filter
        rows = _request(params, timeout=timeout, sleeper=sleeper,
                        retry=retry, retry_base=retry_base)
        out.extend(rows)
        pages = 1
        if rows:
            try:
                pages = max(1, int(rows[0].get("__PAGES__") or 1))
            except (TypeError, ValueError):
                pages = 1
        # _request 不返回 pages，单页满页时继续翻页直到空页（避免额外解析）
        if len(rows) < page_size:
            break
        page += 1
        random_delay(0.3, 0.9, sleeper)
    return out


def fetch_stock_universe(params=None, sleeper=time.sleep):
    """全量 A股名单：沪深主板/创业板/科创板/风险警示板 + 北交所。"""
    p = params or {}
    retry = max(3, int(p.get("retry", 3)))
    rb = p.get("retry_base", 8.0)
    timeout = max(30, int(p.get("timeout", 20)))
    out = {}

    # 1) 沪深 A股（RPT_DMSK_TS_STOCKNEW，每页 500，共约 11 页）
    page = 1
    while True:
        params_q = {
            "reportName": "RPT_DMSK_TS_STOCKNEW",
            "columns": "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR",
            "pageNumber": page, "pageSize": 500,
            "sortColumns": "SECURITY_CODE", "sortTypes": 1,
            "source": "WEB", "client": "WEB",
        }
        rows = _request(params_q, timeout=timeout, sleeper=sleeper, retry=retry, retry_base=rb)
        for r in rows:
            code = str(r.get("SECURITY_CODE") or "").strip()
            if len(code) == 6 and code.isdigit():
                out[code] = {
                    "code": code, "secucode": r.get("SECUCODE") or _secucode(code),
                    "name": str(r.get("SECURITY_NAME_ABBR") or code).strip(),
                    "market": "沪深A股",
                }
        if len(rows) < 500:
            break
        page += 1
        random_delay(0.4, 1.0, sleeper)

    # 2) 北交所 A股（RPT_F10_BASIC_ORGINFO，TRADE_MARKET=北京证券交易所）
    page = 1
    while True:
        params_q = {
            "reportName": "RPT_F10_BASIC_ORGINFO",
            "columns": "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,SECURITY_TYPE",
            "filter": '(TRADE_MARKET="北京证券交易所")',
            "pageNumber": page, "pageSize": 500,
            "sortColumns": "SECURITY_CODE", "sortTypes": 1,
            "source": "HSF10", "client": "PC",
        }
        rows = _request(params_q, timeout=timeout, sleeper=sleeper, retry=retry, retry_base=rb)
        for r in rows:
            code = str(r.get("SECURITY_CODE") or "").strip()
            if len(code) == 6 and code.isdigit():
                out[code] = {
                    "code": code, "secucode": r.get("SECUCODE") or _secucode(code),
                    "name": str(r.get("SECURITY_NAME_ABBR") or code).strip(),
                    "market": "北交所A股",
                }
        if len(rows) < 500:
            break
        page += 1
        random_delay(0.4, 1.0, sleeper)

    return sorted(out.values(), key=lambda x: x["code"])


def _secucode(code):
    if code.startswith(("60", "68", "90")):
        return code + ".SH"
    if code.startswith(("00", "20", "30")):
        return code + ".SZ"
    if code.startswith(("43", "83", "87", "92")):
        return code + ".BJ"
    return code + ".SH"


def _f(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_financial(secucode, params=None, sleeper=time.sleep):
    """抓取单只股票全历史利润表与资产负债表，按报告期合并。"""
    p = params or {}
    retry, rb, timeout = p.get("retry", 3), p.get("retry_base", 8.0), p.get("timeout", 20)
    flt = '(SECUCODE="%s")' % secucode
    inc = _report_all("RPT_F10_FINANCE_GINCOME", flt, columns="REPORT_DATE,OPERATE_PROFIT",
                      timeout=timeout, sleeper=sleeper, retry=retry, retry_base=rb)
    random_delay(p.get("inner_delay_min", 0.6), p.get("inner_delay_max", 1.5), sleeper)
    bal = _report_all("RPT_F10_FINANCE_GBALANCE", flt,
                      columns="REPORT_DATE,TOTAL_ASSETS,TOTAL_CURRENT_LIAB",
                      timeout=timeout, sleeper=sleeper, retry=retry, retry_base=rb)
    merged = {}
    for r in inc:
        d = str(r.get("REPORT_DATE") or "")[:10]
        if len(d) == 10:
            merged.setdefault(d, {"report_date": d})["operate_profit"] = _f(r.get("OPERATE_PROFIT"))
    for r in bal:
        d = str(r.get("REPORT_DATE") or "")[:10]
        if len(d) == 10:
            m = merged.setdefault(d, {"report_date": d})
            m["total_assets"] = _f(r.get("TOTAL_ASSETS"))
            m["current_liab"] = _f(r.get("TOTAL_CURRENT_LIAB"))
    return list(merged.values())
