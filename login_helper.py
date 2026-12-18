#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动登录集思录：打开有头浏览器 -> 用户登录 -> 自动检测登录态 -> 保存 Cookie 到本地配置。

由 app.py 的 /api/login/start 以独立进程启动，状态写入 data/login_status.json。
"""
import json
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
STATUS = DATA / "login_status.json"
CONFIG = DATA / "config.json"
PROFILE = DATA / "browser_profile"
LOGIN_URL = "https://www.jisilu.cn/web/data/cb/list"
TIMEOUT_SEC = 300


def set_status(status, message=""):
    STATUS.write_text(
        json.dumps({
            "status": status,
            "message": message,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False),
        encoding="utf-8",
    )


def load_cfg():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cfg(cfg):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def is_logged_in(cookies):
    # 游客也可能有 kbzw__Session，只能以 user_login 类凭证判定登录态
    d = {c["name"]: c["value"] for c in cookies}
    for k, v in d.items():
        if "user_login" in k.lower() and v and len(str(v)) > 20 and str(v).lower() != "null":
            return True
    return False


def cookie_string(cookies):
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def main():
    DATA.mkdir(exist_ok=True)
    set_status("starting", "正在启动浏览器…")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        set_status("failed", f"Playwright 未安装：{e}。请先运行 python -m pip install playwright")
        return

    launch_args = ["--no-sandbox", "--disable-blink-features=AutomationControlled"]
    try:
        with sync_playwright() as p:
            # 优先用系统已安装的 Edge/Chrome，避免必须下载 Playwright 自带 Chromium
            ctx = None
            used = ""
            errors = []
            attempts = [
                ("msedge", {"channel": "msedge"}),
                ("chrome", {"channel": "chrome"}),
                ("chromium", {}),
            ]
            for label, extra in attempts:
                try:
                    ctx = p.chromium.launch_persistent_context(
                        str(PROFILE), headless=False, args=launch_args, **extra
                    )
                    used = label
                    break
                except Exception as e:
                    errors.append(f"{label}: {str(e).splitlines()[0]}")
            if ctx is None:
                set_status("failed", "浏览器启动失败。已尝试 Edge/Chrome/Chromium；请安装 Edge 或运行 python -m playwright install chromium。详情：" + " | ".join(errors))
                return
            set_status("starting", f"已启动浏览器（{used}），正在打开集思录…")
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(LOGIN_URL, timeout=60000, wait_until="domcontentloaded")
            except Exception:
                pass
            set_status("waiting", "请在弹出的浏览器中登录集思录（登录后自动保存 Cookie）")

            deadline = time.time() + TIMEOUT_SEC
            got = ""
            while time.time() < deadline:
                time.sleep(2)
                try:
                    cookies = ctx.cookies()
                except Exception:
                    break
                if is_logged_in(cookies):
                    got = cookie_string(cookies)
                    break
            ctx.close()

        if got:
            cfg = load_cfg()
            cfg["cookie"] = got
            save_cfg(cfg)
            set_status("success", "已自动检测登录态并保存 Cookie")
        else:
            set_status("failed", "等待超时，未检测到登录态。可稍后重试或手动配置 Cookie。")
    except Exception as e:
        msg = str(e)
        if "Executable doesn't exist" in msg or "playwright install" in msg.lower():
            set_status("failed", "浏览器运行时未安装，请运行 python -m playwright install chromium 后重试")
        else:
            set_status("failed", f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
