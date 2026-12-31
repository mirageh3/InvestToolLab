# -*- coding: utf-8 -*-
"""分红率计算器 - 数据源。

分类识别：东财搜索 suggest（Classify=OTCFUND/Fund/AStock/BStock）+ 代码段兜底
开放基金/ETF 分红：东财天天基金 F10 fhsp_{code}.html（静态直出）
A股/B股 分红：新浪分红送配列表 + B股明细页（直接给报价币种税前红利）
现价/净值：场外基金 f10/lsjz 最新单位净值；场内腾讯行情（新浪兜底）
"""
import datetime
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

BJT = datetime.timezone(datetime.timedelta(hours=8))
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "*/*",
}
KIND_LABEL = {"oef": "开放基金", "etf": "ETF", "ashare": "A股", "bshare": "B股"}
SUGGEST_URL = ("https://searchapi.eastmoney.com/api/suggest/get?input=%s"
               "&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=10")
FHSP_URL = "https://fundf10.eastmoney.com/fhsp_%s.html"
SINA_LIST = "https://vip.stock.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus/stockid/%s.phtml"
SINA_DETAIL = ("https://vip.stock.finance.sina.com.cn/corp/view/"
               "vISSUE_ShareBonusDetail.php?stockid=%s&type=1&end_date=%s")
EM_DATACENTER = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EM_F10_REFERER = "https://emweb.securities.eastmoney.com/"


def now_bjt():
    return datetime.datetime.now(BJT)


def _http(url, enc="utf-8", referer=None, timeout=12):
    h = dict(UA)
    if referer:
        h["Referer"] = referer
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode(enc, "ignore")


def normalize_code(code):
    c = str(code or "").strip().upper()
    if c.isdigit():
        return c.zfill(6)
    return c


def currency_for(code, kind=None):
    c = normalize_code(code)
    if c.startswith("900"):
        return "USD"
    if c.startswith("200"):
        return "HKD"
    return "CNY"


def search_candidates(keyword, limit=10):
    """东财代码/名称联想，返回 kind/name/currency。"""
    kw = str(keyword or "").strip()
    if not kw:
        return []
    try:
        txt = _http(SUGGEST_URL % urllib.parse.quote(kw), timeout=9,
                    referer="https://www.eastmoney.com/")
        data = (json.loads(txt).get("QuotationCodeTable") or {}).get("Data") or []
    except Exception:
        return []
    out = []
    for x in data:
        code = normalize_code(x.get("Code"))
        cls = (x.get("Classify") or "").upper()
        kind = {"OTCFUND": "oef", "FUND": "etf", "ASTOCK": "ashare", "BSTOCK": "bshare"}.get(cls)
        if not kind or not re.fullmatch(r"\d{6}", code):
            continue
        out.append({"code": code, "name": x.get("Name") or code,
                    "kind": kind, "kind_label": KIND_LABEL[kind],
                    "security_type": x.get("SecurityTypeName") or "",
                    "currency": currency_for(code, kind)})
    return out[:limit]


def detect_kind(code):
    """返回 (kind, name, currency)；同代码多类型时取搜索优先级第一项。"""
    c = normalize_code(code)
    if not re.fullmatch(r"\d{6}", c):
        return None, "", "CNY"
    cands = [x for x in search_candidates(c) if x["code"] == c]
    if cands:
        order = {"ashare": 0, "bshare": 0, "etf": 1, "oef": 2}
        cands.sort(key=lambda x: order.get(x["kind"], 9))
        return cands[0]["kind"], cands[0]["name"], cands[0]["currency"]
    # 兜底：按代码段推断
    if c.startswith(("51", "15", "56", "58")):
        kind = "etf"
    elif c.startswith(("900", "200")):
        kind = "bshare"
    elif c.startswith(("600", "601", "603", "605", "000", "001", "002", "300", "688", "8", "4")):
        kind = "ashare"
    else:
        kind = "oef"
    return kind, "", currency_for(c, kind)


def page_url(code, kind):
    c = normalize_code(code)
    if kind in ("oef", "etf"):
        return "https://fund.eastmoney.com/%s.html" % c
    p = "sh" if c.startswith(("6", "9")) else "sz"
    return "https://quote.eastmoney.com/%s%s.html" % (p, c)


def _clean_text(html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", "|", t)
    return re.sub(r"[|\s]+", "|", t).strip("|")


def fetch_fund_dividends(code):
    """开放基金/ETF：东财 F10 分红送配页。返回 (name, records)。"""
    c = normalize_code(code)
    try:
        html = _http(FHSP_URL % c, timeout=12, referer="https://fundf10.eastmoney.com/")
    except Exception as e:
        return "", []
    m = re.search(r"<title>([^<(（]+)", html)
    name = m.group(1).strip() if m else ""
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = [re.sub(r"<[^>]+>", "", x).strip()
                 for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(cells) < 5:
            continue
        yr = re.fullmatch(r"(\d{4})年", cells[0])
        fm = re.fullmatch(r"每10份派现金\s*([\d.]+)\s*元", cells[3])
        if not (yr and fm and re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[2])):
            continue
        per10 = float(fm.group(1))
        per = round(per10 / 10.0, 6)
        out.append({
            "ann_date": cells[1] or cells[2], "ex_date": cells[2],
            "record_date": cells[1], "year": int(yr.group(1)),
            "per10_rmb": per10, "per_share_rmb": per,
            "per_share_native": per, "native_currency": "CNY", "fx_rate": None,
            "progress": "实施", "note": "基金分红", "source": "东财F10分红送配",
        })
    out.sort(key=lambda x: (x["ex_date"], x["ann_date"]), reverse=True)
    return name, out


def fetch_fx_cny_to(cur, date_s):
    """按日期取 1 CNY 折 cur 的历史汇率；仅公告原币明细不可达时兜底。

    除息日遇周末/节假日时向前回溯最多 7 天取最近交易日汇率。
    """
    if cur == "CNY":
        return None
    try:
        d = datetime.date.fromisoformat(date_s)
    except (ValueError, TypeError):
        return None
    for back in range(0, 8):
        ds = (d - datetime.timedelta(days=back)).isoformat()
        try:
            txt = _http("https://api.frankfurter.app/%s?from=CNY&to=%s" % (ds, cur), timeout=8)
            v = (json.loads(txt).get("rates") or {}).get(cur)
            if v and float(v) > 0:
                return float(v)
        except Exception:
            continue
    return None


def fetch_bshare_detail(code, ann_date):
    """B股单笔分红明细：取公告披露的报价币种税前红利与外币折算汇率。"""
    c = normalize_code(code)
    cur = currency_for(c, "bshare")
    try:
        html = _http(SINA_DETAIL % (c, ann_date), enc="gb18030", timeout=10,
                     referer="https://vip.stock.finance.sina.com.cn/")
        t = _clean_text(html)
    except Exception:
        return None, None, "明细页不可达"
    def val(label):
        m = re.search(re.escape(label) + r"\|([^|]+)", t)
        return m.group(1).strip() if m else None
    raw_native = val("税前红利（报价币种）")
    raw_rmb = val("B、H股税前红利（人民币）")
    raw_fx = val("外币折算汇率")
    try:
        native = float(raw_native) if raw_native and raw_native != "--" else None
    except ValueError:
        native = None
    try:
        rmb = float(raw_rmb) if raw_rmb and raw_rmb != "--" else None
    except ValueError:
        rmb = None
    try:
        fx = float(raw_fx) if raw_fx and raw_fx != "--" and float(raw_fx) > 0 else None
    except ValueError:
        fx = None
    note = "新浪分红明细（原币，每10股→每股）" if native is not None else "原币金额缺失"
    if native is None and rmb is not None and fx:
        native = round(rmb / fx, 6)
        note = "按公告汇率折算（原币缺失）"
    if native is not None:
        native = round(native / 10.0, 6)
    return native, fx, note


def fetch_stock_dividends(code, kind, with_native=True):
    """A股/B股：新浪分红送配列表；B股逐笔取原币金额。返回 (name, records)。"""
    c = normalize_code(code)
    try:
        html = _http(SINA_LIST % c, enc="gb18030", timeout=12,
                     referer="https://vip.stock.finance.sina.com.cn/")
    except Exception:
        return "", []
    m = re.search(r"<title>([^<(（]+)", html)
    name = m.group(1).strip() if m else ""
    i = html.find('id="sharebonus_1"')
    if i < 0:
        i = html.find("sharebonus_1")
    seg = html[i:i + 60000] if i >= 0 else html
    pat = re.compile(
        r"<tr>\s*<td>([\d-]+)</td>\s*<td>([\d.]+)</td>\s*<td>([\d.]+)</td>"
        r"\s*<td>([\d.]+)</td>\s*<td>([^<]+)</td>\s*<td>([\d-]+|--)</td>", re.S)
    out = []
    cur = currency_for(c, kind)
    VALID_PROGRESS = ("实施", "预案", "董事会预案", "股东大会通过", "不分配", "已取消", "停止实施")
    for ann, song, zhuan, per10_s, prog, ex in pat.findall(seg):
        try:
            per10 = float(per10_s)
        except ValueError:
            continue
        prog = prog.strip()
        # 新浪个别行存在列错位（把股本数当作派息），用进度与金额上限双重校验
        if per10 <= 0 or per10 > 500 or prog not in VALID_PROGRESS:
            continue
        ex_date = ex if re.fullmatch(r"\d{4}-\d{2}-\d{2}", ex) else ""
        yr = int((ex_date or ann)[:4])
        per_share = round(per10 / 10.0, 6)
        native = per_share
        fx = None
        note = "新浪分红送配（RMB）"
        if kind == "bshare" and with_native:
            n, f, nt = fetch_bshare_detail(c, ann)
            native, fx, note = n, f, nt
            if native is None:
                # 公告明细不可达时按除息日历史汇率折算为原币，禁止把 RMB 金额直接当 USD/HKD
                rate = fetch_fx_cny_to(cur, ex_date or ann)
                if rate:
                    native = round(per_share * rate, 6)
                    fx = round(1.0 / rate, 4)
                    note = "按除息日历史汇率推算（公告明细不可达）"
                else:
                    native = 0.0
                    note = "原币与汇率均缺失，未计入"
            time.sleep(0.08)
        out.append({
            "ann_date": ann, "ex_date": ex_date, "record_date": "",
            "year": yr, "per10_rmb": per10, "per_share_rmb": per_share,
            "per_share_native": round(native, 6), "native_currency": cur,
            "fx_rate": fx, "progress": prog, "note": note,
            "source": "新浪分红送配" + ("明细" if kind == "bshare" else ""),
        })
    out.sort(key=lambda x: (x["ex_date"] or x["ann_date"], x["ann_date"]), reverse=True)
    return name, out


def fetch_quote(code, kind):
    """取现价/净值：开放基金用最新单位净值，其余用场内现价。"""
    c = normalize_code(code)
    cur = currency_for(c, kind)
    if kind == "oef":
        for host in ("api.fund.eastmoney.com", "fundmobapi.eastmoney.com"):
            try:
                txt = _http("https://%s/f10/lsjz?fundCode=%s&pageIndex=1&pageSize=1" % (host, c),
                            timeout=9, referer="https://fundf10.eastmoney.com/jjjz_%s.html" % c)
                item = ((json.loads(txt).get("Data") or {}).get("LSJZList") or [{}])[0]
                px = float(item.get("DWJZ") or 0)
                if px > 0:
                    return {"price": px, "quote_date": item.get("FSRQ") or "",
                            "source": "东财基金单位净值", "currency": "CNY", "name": ""}
            except Exception:
                continue
        return None
    prefix = "sh" if c.startswith(("6", "9", "5")) else "sz"
    try:
        txt = _http("https://qt.gtimg.cn/q=%s%s" % (prefix, c), enc="gb18030", timeout=8)
        m = re.search(r'="([^"]+)"', txt)
        if m:
            f = m.group(1).split("~")
            px = float(f[3]) if len(f) > 3 else 0
            if px > 0:
                tm = f[30] if len(f) > 30 else ""
                d = ("%s-%s-%s" % (tm[:4], tm[4:6], tm[6:8])) if len(tm) >= 8 else now_bjt().strftime("%Y-%m-%d")
                return {"price": px, "quote_date": d, "source": "腾讯行情",
                        "currency": cur, "name": f[1] if len(f) > 1 else ""}
    except Exception:
        pass
    try:
        txt = _http("https://hq.sinajs.cn/list=%s%s" % (prefix, c), enc="gb18030", timeout=8,
                    referer="https://finance.sina.com.cn/")
        f = re.search(r'="([^"]+)"', txt).group(1).split(",")
        px = float(f[3])
        if px > 0:
            return {"price": px, "quote_date": f[30] if len(f) > 30 else "",
                    "source": "新浪行情", "currency": cur, "name": f[0]}
    except Exception:
        pass
    return None


# ---------- 集思录持仓（与主程序共用 data/config.json 中的 Cookie） ----------
JSL_POSITION_URL = "https://www.jisilu.cn/webapi/positions/position_data/"
JSL_GROUP_LABEL = {"C": "可转债", "F": "基金", "H": "港股", "S": "A股股票"}


def masked_cookie(cookie):
    c = str(cookie or "")
    if not c:
        return ""
    if len(c) <= 12:
        return c[:4] + "****"
    return c[:8] + "****" + c[-4:]


def load_jsl_cookie(base):
    """读取主程序保存的集思录 Cookie，返回 (cookie, masked)；不对外暴露明文。"""
    try:
        cfg = json.loads((Path(base) / "data" / "config.json").read_text(encoding="utf-8"))
        c = str(cfg.get("cookie") or "").strip()
        return c, masked_cookie(c)
    except Exception:
        return "", ""


def parse_position_id(text):
    """从持仓 URL 或纯数字中提取持仓 ID。"""
    s = str(text or "").strip()
    m = re.search(r"/positions/(\d+)", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d+", s):
        return s
    return "117365"


def fetch_jsl_positions(cookie, position_id="117365"):
    """从集思录持仓页接口取持仓明细。

    返回 (ok, items, msg)；items 每项含 code/name/group/group_label。
    分组 C=可转债、F=基金、H=港股、S=A股股票（由官方前端 positions.js 确认）。
    """
    if not cookie:
        return False, [], "未配置集思录 Cookie，请先点击「自动获取集思录 Cookie」登录"
    pid = parse_position_id(position_id)
    h = dict(UA)
    h.update({
        "Content-Type": "application/json; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://www.jisilu.cn",
        "Referer": "https://www.jisilu.cn/web/positions/%s" % pid,
        "Cookie": cookie,
    })
    try:
        req = urllib.request.Request(
            JSL_POSITION_URL,
            data=json.dumps({"position_id": int(pid)}).encode("utf-8"),
            headers=h, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:
        return False, [], "集思录持仓接口不可达：%s" % str(e)[:90]
    code = j.get("code")
    if code != 200:
        return False, [], "集思录返回 code=%s（401 表示 Cookie 未生效或已失效，请重新获取）" % code
    data = j.get("data") or {}
    items = []
    seen = set()
    for g, label in JSL_GROUP_LABEL.items():
        grp = data.get(g) if isinstance(data, dict) else None
        lst = (grp or {}).get("list") or [] if isinstance(grp, dict) else []
        for row in lst:
            code6 = normalize_code(row.get("security_id"))
            if not re.fullmatch(r"\d{6}", code6):
                continue
            key = (code6, g)
            if key in seen:
                continue
            seen.add(key)
            items.append({"code": code6,
                          "name": str(row.get("security_name") or code6).strip(),
                          "group": g, "group_label": label})
    if not items:
        return True, [], "持仓接口已连通，但未解析到标的；请确认持仓 ID 是否正确或持仓非空"
    return True, items, "共解析 %d 条持仓记录" % len(items)


def secucode_for(code):
    """6 位代码转东财 SECUCODE（600519.SH / 000651.SZ / 920183.BJ）。"""
    c = normalize_code(code)
    if c.startswith(("60", "68", "90")):
        return c + ".SH"
    if c.startswith(("00", "20", "30")):
        return c + ".SZ"
    if c.startswith(("43", "83", "87", "92")):
        return c + ".BJ"
    return c + ".SH"


def _to_float(v):
    if v is None or v == "":
        return None
    try:
        f = float(v)
        return f
    except (TypeError, ValueError):
        return None


def _em_report(report_name, secucode, page_size=500):
    """分页拉取东财单股全部报告期数据。"""
    out = []
    page = 1
    while True:
        params = urllib.parse.urlencode({
            "reportName": report_name, "columns": "ALL",
            "filter": '(SECUCODE="%s")' % secucode,
            "pageNumber": page, "pageSize": page_size,
            "sortColumns": "REPORT_DATE", "sortTypes": -1,
            "source": "HSF10", "client": "PC",
        })
        txt = _http(EM_DATACENTER + "?" + params, referer=EM_F10_REFERER, timeout=20)
        j = json.loads(txt)
        if not j.get("success"):
            break
        result = j.get("result") or {}
        rows = result.get("data") or []
        out.extend(rows)
        try:
            pages = max(1, int(result.get("pages") or 1))
        except (TypeError, ValueError):
            pages = 1
        if page >= pages or not rows:
            break
        page += 1
    return out


def fetch_roce(code):
    """抓取个股近年年报 ROCE 原始数据（东财 F10 通用企业利润表与资产负债表）。

    ROCE = 年报营业利润 / (年末总资产 - 年末流动负债) × 100%，与用户既有筛选笔记口径一致。
    返回 (rows, note)，rows 按年度降序，覆盖全部已披露年报。
    """
    sec = secucode_for(code)
    try:
        inc_rows = _em_report("RPT_F10_FINANCE_GINCOME", sec)
        bal_rows = _em_report("RPT_F10_FINANCE_GBALANCE", sec)
    except Exception as e:
        return [], "东财财务数据抓取失败：%s" % str(e)[:80]
    if not inc_rows or not bal_rows:
        return [], "东财通用企业报表无数据（银行/保险等金融类无流动负债口径，ROCE 不适用）"
    inc = {}
    for r in inc_rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        if d.endswith("12-31"):
            inc[d] = _to_float(r.get("OPERATE_PROFIT"))
    out = []
    for r in bal_rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        if not d.endswith("12-31") or d not in inc:
            continue
        op, ta, cl = inc[d], _to_float(r.get("TOTAL_ASSETS")), _to_float(r.get("TOTAL_CURRENT_LIAB"))
        if op is None or ta is None or cl is None:
            continue
        ce = ta - cl
        if ce <= 0:
            continue
        out.append({"year": int(d[:4]), "operate_profit": op, "total_assets": ta,
                    "current_liab": cl, "capital_employed": ce,
                    "roce": op / ce * 100, "source": "东财 F10 GINCOME/GBALANCE"})
    out.sort(key=lambda x: x["year"], reverse=True)
    return out, ("已获取 %d 个年报（%d~%d）" % (len(out), out[-1]["year"], out[0]["year"])) if out else "未解析到有效年报数据"
