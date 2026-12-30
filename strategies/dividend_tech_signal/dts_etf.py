# -*- coding: utf-8 -*-
"""红利类指数技术买卖点 - 跟踪 ETF 分红与股息率计算。

分红来源：东方财富天天基金 F10 分红送配页（静态直出，UTF-8）：
    https://fundf10.eastmoney.com/fhsp_{etf_code}.html
现价来源：腾讯行情（sh/sz 前缀）为主，新浪、东财 push2 兜底。

口径（每份分红 / ETF 现价）：
    近1年股息率     = 最近12个月（除息日）每份分红合计 / 现价
    近N年平均股息率 = 所选时间段每份分红合计 / 月数 × 12 / 现价
    今年已分红金额  = 本年度（除息日）每份分红合计，同时给出对应股息率
"""
import datetime
import json
import re

try:
    import dts_source
except ImportError:
    import importlib.util
    from pathlib import Path
    _p = Path(__file__).resolve().parent / "dts_source.py"
    _s = importlib.util.spec_from_file_location("dts_source_local", _p)
    dts_source = importlib.util.module_from_spec(_s)
    _s.loader.exec_module(dts_source)


FHSP_URL = "https://fundf10.eastmoney.com/fhsp_%s.html"
MONTH_DAYS = 30.4375  # 365.25 / 12


def _http(url, timeout=12, referer=None, enc="utf-8"):
    h = dict(dts_source.UA)
    if referer:
        h["Referer"] = referer
    import urllib.request
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(enc, "ignore")


def minus_years(d, n):
    try:
        return d.replace(year=d.year - n)
    except ValueError:  # 2月29日
        return d.replace(year=d.year - n, day=28)


def fetch_dividends(etf_code):
    """从东财天天基金 F10 分红送配页解析全部分红明细。

    返回 (ok, name, dividends, note)；dividends 按除息日倒序，
    每项含 year/record_date/ex_date/per10_cash/per_cash/pay_date。
    """
    code = dts_source.normalize_code(etf_code)
    if not re.fullmatch(r"\d{6}", code):
        return False, "", [], "ETF 代码应为 6 位数字"
    try:
        html = _http(FHSP_URL % code, timeout=12,
                     referer="https://fundf10.eastmoney.com/")
    except Exception as e:
        return False, "", [], "东财分红页不可达：%s" % str(e)[:80]
    m = re.search(r"<title>([^<(（]+)", html)
    name = m.group(1).strip() if m else ""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = [re.sub(r"<[^>]+>", "", c).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(cells) < 5:
            continue
        yr = re.fullmatch(r"(\d{4})年", cells[0])
        fm = re.fullmatch(r"每10份派现金\s*([\d.]+)\s*元", cells[3])
        if not (yr and fm and re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[2])):
            continue
        per10 = float(fm.group(1))
        rows.append({
            "year": int(yr.group(1)),
            "record_date": cells[1],
            "ex_date": cells[2],
            "per10_cash": per10,
            "per_cash": round(per10 / 10.0, 6),
            "pay_date": cells[4],
            "fetched_at": dts_source.now_bjt().strftime("%Y-%m-%d %H:%M:%S"),
        })
    rows.sort(key=lambda x: x["ex_date"], reverse=True)
    note = "东方财富天天基金 F10 分红送配" if rows else "该 ETF 暂无分红记录（东财 F10）"
    return True, name, rows, note


def _tencent_quote(code):
    prefix = "sh" if code[0] in "51" else "sz"
    txt = _http("https://qt.gtimg.cn/q=%s%s" % (prefix, code), timeout=8, enc="gbk")
    m = re.search(r'="([^"]+)"', txt)
    if not m:
        return None
    f = m.group(1).split("~")
    if len(f) < 4:
        return None
    px = float(f[3])
    if px <= 0:
        return None
    tm = (f[30] if len(f) > 30 else "")
    tm = "%s-%s-%s %s:%s" % (tm[0:4], tm[4:6], tm[6:8], tm[8:10], tm[10:12]) if len(tm) >= 12 else ""
    return {"price": px, "name": f[1], "source": "腾讯行情", "time": tm}


def _sina_quote(code):
    prefix = "sh" if code[0] in "51" else "sz"
    txt = _http("https://hq.sinajs.cn/list=%s%s" % (prefix, code), timeout=8,
                referer="https://finance.sina.com.cn/", enc="gbk")
    m = re.search(r'="([^"]+)"', txt)
    if not m:
        return None
    f = m.group(1).split(",")
    px = float(f[3]) if len(f) > 3 else 0
    if px <= 0:
        return None
    return {"price": px, "name": f[0], "source": "新浪行情",
            "time": "%s %s" % (f[30], f[31]) if len(f) > 31 else ""}


def _em_quote(code):
    secid = ("1." if code[0] in "51" else "0.") + code
    for host in ("push2.eastmoney.com", "7.push2.eastmoney.com"):
        try:
            txt = _http("https://%s/api/qt/stock/get?secid=%s&fields=f43,f57,f58"
                        % (host, secid), timeout=7,
                        referer="https://quote.eastmoney.com/")
            d = (json.loads(txt).get("data") or {})
            px = d.get("f43")
            if px in (None, "-", ""):
                continue
            px = float(px)
            if px <= 0:
                continue
            return {"price": px, "name": d.get("f58") or "", "source": "东财行情",
                    "time": dts_source.now_bjt().strftime("%Y-%m-%d %H:%M")}
        except Exception:
            continue
    return None


def fetch_quote(etf_code):
    """取 ETF 场内现价，失败返回 None。"""
    code = dts_source.normalize_code(etf_code)
    if not re.fullmatch(r"\d{6}", code):
        return None
    for fn in (_tencent_quote, _sina_quote, _em_quote):
        try:
            q = fn(code)
            if q:
                return q
        except Exception:
            continue
    return None


def save_dividends(db, etf_code, dividends, fetched_at=None):
    code = dts_source.normalize_code(etf_code)
    ts = fetched_at or dts_source.now_bjt().strftime("%Y-%m-%d %H:%M:%S")
    with db() as conn:
        conn.execute("DELETE FROM dts_etf_dividend WHERE etf_code=?", (code,))
        for d in dividends:
            conn.execute(
                "INSERT OR REPLACE INTO dts_etf_dividend"
                "(etf_code,ex_date,record_date,pay_date,yr,per10_cash,per_cash,fetched_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (code, d["ex_date"], d.get("record_date"), d.get("pay_date"),
                 d.get("year"), d.get("per10_cash"), d["per_cash"], ts))
        conn.commit()


def load_dividends(db, etf_code):
    code = dts_source.normalize_code(etf_code)
    with db() as conn:
        rows = conn.execute(
            "SELECT ex_date,record_date,pay_date,yr AS year,per10_cash,per_cash,fetched_at"
            " FROM dts_etf_dividend WHERE etf_code=? ORDER BY ex_date DESC",
            (code,)).fetchall()
    return [dict(r) for r in rows]


def compute_yield(dividends, price, today=None, avg_start=None, avg_end=None):
    """按「每份分红 / 现价」计算三项股息率指标。

    avg_start / avg_end 为 YYYY-MM-DD；缺省为近 3 年。
    """
    today = today or dts_source.now_bjt().date()
    if isinstance(today, str):
        today = datetime.date.fromisoformat(today[:10])
    end = datetime.date.fromisoformat(avg_end[:10]) if avg_end else today
    start = datetime.date.fromisoformat(avg_start[:10]) if avg_start else minus_years(today, 3)
    if start >= end:
        return {"error": "时间段开始日期必须早于结束日期"}
    if not price or float(price) <= 0:
        return {"error": "ETF 现价不可达，无法计算股息率"}

    px = float(price)
    cutoff_1y = minus_years(today, 1).isoformat()
    today_s, end_s, start_s = today.isoformat(), end.isoformat(), start.isoformat()

    def in_range(d, lo, hi):
        return lo < d <= hi

    r_1y = [d for d in dividends if in_range(d["ex_date"], cutoff_1y, today_s)]
    r_avg = [d for d in dividends if in_range(d["ex_date"], start_s, end_s)]
    r_ytd = [d for d in dividends if d["ex_date"].startswith("%04d-" % today.year)
             and d["ex_date"] <= today_s]

    sum_1y = round(sum(float(d["per_cash"]) for d in r_1y), 6)
    sum_avg = round(sum(float(d["per_cash"]) for d in r_avg), 6)
    sum_ytd = round(sum(float(d["per_cash"]) for d in r_ytd), 6)
    months = round((end - start).days / MONTH_DAYS, 1)
    annual_avg = sum_avg / months * 12 if months > 0 else 0.0

    return {
        "price": px,
        "avg_start": start_s, "avg_end": end_s, "avg_months": months,
        "cutoff_1y": cutoff_1y,
        "yield_1y": sum_1y / px * 100,
        "sum_1y": sum_1y, "count_1y": len(r_1y),
        "yield_avg": annual_avg / px * 100,
        "sum_avg": sum_avg, "count_avg": len(r_avg),
        "annual_avg": annual_avg,
        "ytd_amount": sum_ytd, "yield_ytd": sum_ytd / px * 100,
        "count_ytd": len(r_ytd),
        "dividend_count": len(dividends),
        "latest_dividend": dividends[0] if dividends else None,
        "records": dividends,
    }
