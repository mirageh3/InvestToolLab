# -*- coding: utf-8 -*-
"""红利类指数技术买卖点 - 数据源。

历史日K：东财 push2his（主） + 中证官网（补早年历史） + 腾讯日K（沪市备份）
实时现价：腾讯（沪市 000 系）、东财 push2（中证系，带偏离校验）、新浪（恒生系）
所有接口失败均返回空，不抛异常；返回来源标识供页面标注。
"""
import datetime
import json
import re
import time
import urllib.request

BJT = datetime.timezone(datetime.timedelta(hours=8))
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "*/*",
}

# 常用红利类与宽基指数目录（用于候选框联想；不在目录内的代码也可手动输入）
INDEX_CATALOG = [
    ("000015", "红利指数"), ("000922", "中证红利"), ("000825", "央企红利"),
    ("000151", "上国红利"), ("930955", "红利低波100"), ("H30269", "红利低波"),
    ("932315", "中证红利质量"), ("932305", "智选高股息"), ("930914", "港股通高股息"),
    ("HSHYLV", "恒生港股通高股息"), ("000821", "300红利"), ("H30094", "消费红利"),
    ("931130", "红利成长低波"), ("930740", "红利价值"), ("931468", "红利质量"),
    ("H30217", "500红利低波"), ("H30270", "红利价值"), ("930893", "300红利低波"),
    ("931052", "国企红利"), ("980092", "自由现金流"),
    ("000016", "上证50"), ("000300", "沪深300"), ("000905", "中证500"),
    ("000852", "中证1000"), ("000688", "科创50"), ("399300", "沪深300(深)"),
    ("399905", "中证500(深)"), ("930050", "中证A50"), ("000985", "中证全指"),
    ("HSI", "恒生指数"), ("HSCEI", "恒生国企指数"), ("HSTECH", "恒生科技指数"),
]


def now_bjt():
    return datetime.datetime.now(BJT)


def trading_phase():
    """返回(是否取实时价, 口径说明)。
    工作日 9:30-18:00 取实时价（15:00 后为当日收盘价兜底），其余用最新收盘。
    """
    n = now_bjt()
    if n.weekday() >= 5:
        return False, "非交易日，用最新收盘价"
    t = n.hour * 60 + n.minute
    if 9 * 60 + 30 <= t <= 15 * 60:
        return True, "交易时段，用日内实时价"
    if 15 * 60 < t <= 18 * 60:
        return True, "已收盘，用当日收盘价"
    return False, "非交易时段，用最新收盘价"


def normalize_code(code):
    c = str(code or "").strip().upper()
    if c.isdigit():
        return c.zfill(6)
    return c


def suggest(keyword, limit=12):
    """候选框：按代码或名称模糊匹配内置指数目录。"""
    k = (keyword or "").strip().upper()
    if not k:
        return [{"code": c, "name": n} for c, n in INDEX_CATALOG[:limit]]
    out = [{"code": c, "name": n} for c, n in INDEX_CATALOG
           if k in c.upper() or k in n.upper()]
    return out[:limit]


def _http(url, timeout=10, referer=None, enc="utf-8"):
    h = dict(UA)
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(enc, "ignore")


def secid(code):
    """推断东财 secid 与市场代码。"""
    c = normalize_code(code)
    if c.startswith("HSH") or c in ("HSI", "HSCEI", "HSTECH"):
        return "124." + c
    if c.startswith(("399", "980")):  # 深证 399 系、国证 980 系
        return "0." + c
    if c.startswith(("000", "001", "002")):
        return "1." + c
    return "2." + c  # 930/931/932/H2/H3 等中证系


def page_url(code):
    """可视化行情页链接（非接口返回值）。"""
    c = normalize_code(code)
    if c.startswith("HSH") or c in ("HSI", "HSCEI", "HSTECH"):
        return "https://quote.eastmoney.com/hk/124.%s.html" % c
    if c.startswith("980"):
        return "https://quote.eastmoney.com/zs%s.html" % c
    if c.startswith("399"):
        return "https://quote.eastmoney.com/sz%s.html" % c
    if c.startswith(("000", "001", "002")):
        return "https://quote.eastmoney.com/sh%s.html" % c
    return "https://quote.eastmoney.com/zz/2.%s.html" % c


def official_url(code):
    c = normalize_code(code)
    if c.startswith("980"):  # 国证指数官网详情页
        return "https://www.cnindex.com.cn/module/index-detail.html?act_menu=1&indexCode=" + c
    if c.isdigit() or c.startswith("H"):
        return "https://www.csindex.com.cn/#/indices/family/detail?indexCode=" + c
    return ""


def _fetch_kline_em_once(code, start, end, sid=None):
    """东财历史日K单次请求（区间不宜超过 3 年，否则接口只返回近 2 年）。"""
    c = normalize_code(code)
    sid = sid or secid(c)
    hosts = ("push2his.eastmoney.com", "7.push2his.eastmoney.com",
             "82.push2his.eastmoney.com")
    for attempt in range(3):
        for host in hosts:
            try:
                url = ("https://%s/api/qt/stock/kline/get?secid=%s&klt=101&fqt=0"
                       "&beg=%s&end=%s&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55"
                       % (host, sid, start, end))
                txt = _http(url, timeout=10, referer="https://quote.eastmoney.com/")
                d = json.loads(txt).get("data") or {}
                klines = d.get("klines") or []
                if not klines:
                    continue
                out = {}
                for line in klines:
                    p = line.split(",")
                    if len(p) >= 3 and p[2] not in ("", "-"):
                        try:
                            out[p[0].replace("-", "")] = float(p[2])
                        except ValueError:
                            pass
                return out, d.get("name", "")
            except Exception:
                time.sleep(0.25)
                continue
        if attempt < 2:
            time.sleep(0.7)
    return {}, ""


def fetch_kline_em(code, start="20150101", end=None):
    """东财历史日K：跨度超过 3 年时按 3 年分段拉取，避免接口截断只返回近 2 年。"""
    c = normalize_code(code)
    end = end or now_bjt().strftime("%Y%m%d")
    sid = secid(c)
    try:
        d0 = datetime.datetime.strptime(str(start), "%Y%m%d")
        d1 = datetime.datetime.strptime(str(end), "%Y%m%d")
    except Exception:
        return _fetch_kline_em_once(c, start, end, sid)
    out, name = {}, ""
    cur = d0
    while cur <= d1:
        nxt = min(cur + datetime.timedelta(days=365 * 3 - 1), d1)
        rows, nm = _fetch_kline_em_once(c, cur.strftime("%Y%m%d"), nxt.strftime("%Y%m%d"), sid)
        out.update(rows)
        if nm and not name:
            name = nm
        cur = nxt + datetime.timedelta(days=1)
        if rows:
            time.sleep(0.25)
    return out, name


def fetch_kline_csindex(code, start, end):
    """中证指数官网历史日K（权威，全历史），返回 {YYYYMMDD: close}。"""
    c = normalize_code(code)
    if c.startswith("HSH") or not (c.isdigit() or c.startswith("H")):
        return {}
    url = ("https://www.csindex.com.cn/csindex-home/perf/index-perf?"
           "indexCode=%s&startDate=%s&endDate=%s" % (c, start, end))
    try:
        d = json.loads(_http(url, timeout=14)).get("data") or []
        return {str(r["tradeDate"])[:8]: float(r["close"])
                for r in d if r.get("tradeDate") and r.get("close") not in (None, "")}
    except Exception:
        return {}


def fetch_kline_tencent(code, count=2000):
    """腾讯日K备份：仅覆盖沪市 000 系与深市 399 系。"""
    c = normalize_code(code)
    if c.startswith(("399", "980")):
        key = "sz" + c
    elif c.startswith(("000", "001", "002")):
        key = "sh" + c
    else:
        return {}
    try:
        url = ("https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param="
               "%s,day,,,%d" % (key, count))
        d = json.loads(_http(url, timeout=12)).get("data") or {}
        arr = (d.get(key) or {}).get("day") or []
        return {r[0].replace("-", ""): float(r[2]) for r in arr if len(r) >= 3}
    except Exception:
        return {}


def fetch_kline_cnindex(code, start="20050101", end=None):
    """国证指数官网历史日K（权威全历史，980092 实测 3394 条，2012-12 起）。

    item: [timestamp,current,high,open,low,close,...]，索引 5 为收盘价。
    返回 {YYYYMMDD: close}。
    """
    c = normalize_code(code)
    if not c.startswith(("980", "399")):
        return {}
    end = end or now_bjt().strftime("%Y%m%d")
    url = ("https://www.cnindex.com.cn/market/market/getIndexDailyData?"
           "indexCode=%s&startDate=%s&endDate=%s" % (c, start, end))
    try:
        d = json.loads(_http(url, timeout=15,
                             referer="https://www.cnindex.com.cn/")).get("data") or {}
        arr = d.get("data") or []
        out = {}
        for r in arr:
            if len(r) < 6 or r[0] in (None, "") or r[5] in (None, ""):
                continue
            dt = datetime.datetime.fromtimestamp(float(r[0]) / 1000.0 + 8 * 3600,
                                                 datetime.timezone.utc)
            out[dt.strftime("%Y%m%d")] = float(r[5])
        return out
    except Exception:
        return {}


def fetch_realtime_cnindex(code):
    """国证指数官网实时价，返回 (px, source, note) 或 (None, '', '')。"""
    c = normalize_code(code)
    if not c.startswith(("980", "399")):
        return None, "", ""
    try:
        url = ("https://www.cnindex.com.cn/market/market/getIndexLatestRealTimeData?"
               "indexCode=" + c)
        d = json.loads(_http(url, timeout=9,
                             referer="https://www.cnindex.com.cn/")).get("data") or {}
        arr = d.get("data") or []
        if arr and len(arr[0]) >= 2 and arr[0][1] not in (None, 0, ""):
            dt = datetime.datetime.fromtimestamp(float(arr[0][0]) / 1000.0 + 8 * 3600,
                                                 datetime.timezone.utc)
            return float(arr[0][1]), "国证官网实时", dt.strftime("%H:%M")
    except Exception:
        pass
    return None, "", ""


def fetch_kline_sina(code):
    """新浪日K备用源：实测覆盖国证 980 系（如 980092 约 486 条），返回 {YYYYMMDD: close}。"""
    c = normalize_code(code)
    if not c.startswith("980"):
        return {}
    try:
        url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               "CN_MarketData.getKLineData?symbol=sz%s&scale=240&ma=no&datalen=5000" % c)
        txt = _http(url, timeout=12, referer="https://finance.sina.com.cn/")
        arr = json.loads(txt) if txt.lstrip().startswith("[") else []
        return {str(r["day"]).replace("-", "")[:8]: float(r["close"])
                for r in arr if r.get("day") and r.get("close") not in (None, "")}
    except Exception:
        return {}


def clean_rows(rows):
    """过滤周末与官网幻影行（OHLC 全平且等于前收）。"""
    out, prev = {}, None
    for d in sorted(rows):
        try:
            dt = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
        except Exception:
            continue
        if dt.weekday() >= 5 or rows[d] is None:
            continue
        c = float(rows[d])
        if prev is not None and abs(c - prev) < 1e-9 and d[4:] == "0101":
            continue
        out[d] = c
        prev = c
    return out


def fetch_realtime(code, last_close=None, max_dev=0.15, fallback_kline=True):
    """现价：腾讯(沪市) / 东财 push2(中证系, 偏离校验) / 新浪(恒生系)。
    push2 不可达或判为脏数据时，兜底取东财日K当日运行值（盘中随行情更新）。
    返回 (px, source, note)。失败返回 (None, '', 原因)。
    """
    bad_note = ""
    c = normalize_code(code)
    # 沪市 000 系 -> 腾讯，稳定轻量
    if c.startswith(("000", "001", "002", "399", "980")):
        pre = "sz" if c.startswith(("399", "980")) else "sh"
        try:
            txt = _http("https://qt.gtimg.cn/q=s_%s%s" % (pre, c), timeout=8, enc="gbk")
            for seg in txt.split(";"):
                if ("v_s_%s%s" % (pre, c)) in seg and '"' in seg:
                    f = seg.split('"')[1].split("~")
                    if len(f) > 5 and f[3] and float(f[3]) > 0:
                        return float(f[3]), "腾讯实时", now_bjt().strftime("%H:%M")
        except Exception:
            pass
    # 恒生系 -> 新浪
    elif c.startswith("HSH") or c in ("HSI", "HSCEI", "HSTECH"):
        try:
            txt = _http("https://hq.sinajs.cn/list=rt_hk" + c, timeout=8,
                        referer="https://finance.sina.com.cn/", enc="gbk")
            for seg in txt.split(";"):
                if ("rt_hk" + c) in seg and '"' in seg:
                    f = seg.split('"')[1].split(",")
                    if len(f) > 2 and f[2] and float(f[2]) > 0:
                        return float(f[2]), "新浪实时", now_bjt().strftime("%H:%M")
        except Exception:
            pass
    # 东财 push2 兜底（中证系主用，带偏离校验防串线脏数据）
    sid = secid(c)
    for host in ("7.push2.eastmoney.com", "82.push2.eastmoney.com"):
        try:
            url = ("https://%s/api/qt/stock/get?ut=bd1d9ddb04089700cf9c27f6f7426281"
                   "&secid=%s&fields=f43,f58&fltt=2" % (host, sid))
            d = json.loads(_http(url, timeout=8,
                                 referer="https://quote.eastmoney.com/")).get("data") or {}
            px = d.get("f43")
            if px in (None, "-", ""):
                continue
            px = float(px)
            if px <= 0:
                continue
            if last_close and abs(px / float(last_close) - 1) > max_dev:
                bad_note = "东财实时价偏离最新收盘超 %.0f%%，已忽略" % (max_dev * 100)
                continue
            return px, "东财网页实时", now_bjt().strftime("%H:%M")
        except Exception:
            continue
    # 国证 980/399 系：国证官网实时价兜底
    if c.startswith(("980", "399")):
        px, src, tm = fetch_realtime_cnindex(c)
        if px is not None:
            return px, src, tm
    # 兜底：东财日K当日运行值（盘中与行情页同步，收盘后即当日收盘）
    if fallback_kline:
        start = (now_bjt() - datetime.timedelta(days=12)).strftime("%Y%m%d")
        rows, _ = fetch_kline_em(code, start)
        if rows:
            d = max(rows)
            return float(rows[d]), "东财日K运行值", "%s-%s%s" % (
                d[4:6], d[6:8], " 盘中" if now_bjt().hour < 15 else "")
    return None, "", bad_note or "实时源不可达"


def fetch_quotes_batch(codes, last_closes=None, max_dev=0.15):
    """一次请求批量取中证系多只指数实时价，规避东财逐只请求的限频。

    返回 {code: (px, source, note)}；全部失败返回 {}。
    """
    codes = [normalize_code(c) for c in (codes or [])]
    if not codes:
        return {}
    secids = ",".join(secid(c) for c in codes)
    for host in ("7.push2.eastmoney.com", "82.push2.eastmoney.com", "push2.eastmoney.com"):
        for attempt in range(2):
            try:
                url = ("https://%s/api/qt/ulist.np/get?fltt=2&secids=%s"
                       "&fields=f12,f14,f2" % (host, secids))
                d = json.loads(_http(url, timeout=9,
                                     referer="https://quote.eastmoney.com/")).get("data") or {}
                diff = d.get("diff") or []
                items = list(diff.values()) if isinstance(diff, dict) else diff
                out = {}
                for it in items:
                    c = normalize_code(it.get("f12"))
                    px = it.get("f2")
                    if not c or px in (None, "-", ""):
                        continue
                    try:
                        px = float(px)
                    except (ValueError, TypeError):
                        continue
                    if px <= 0:
                        continue
                    lc = (last_closes or {}).get(c)
                    if lc and abs(px / float(lc) - 1) > max_dev:
                        continue
                    out[c] = (px, "东财网页实时", now_bjt().strftime("%H:%M"))
                if out:
                    return out
            except Exception:
                pass
            time.sleep(0.5)
    return {}
