# -*- coding: utf-8 -*-
"""插件自检路由：验证 handle / stream / 静态页面三类通用路由。"""


def handle(action, body, ctx):
    if action == "ping":
        return {"ok": True, "pong": body.get("msg", ""), "folder": str(ctx["folder"])}
    if action == "dbcount":
        with ctx["db"]() as conn:
            n = conn.execute("SELECT COUNT(*) c FROM bonds").fetchone()["c"]
        return {"ok": True, "bonds": n}
    return {"ok": False, "error": "未知动作 " + action}


def stream(action, body, ctx):
    yield "data: {\"type\": \"start\", \"total\": 3}\n\n"
    for i in range(3):
        yield "data: {\"type\": \"progress\", \"i\": %d}\n\n" % (i + 1)
    yield "data: {\"type\": \"done\", \"ok\": true}\n\n"
