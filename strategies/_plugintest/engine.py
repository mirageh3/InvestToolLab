# -*- coding: utf-8 -*-
"""插件自检引擎：验证子文件夹内 engine.py 能被通用层加载。"""


def default_params():
    return {"k": 1}


def compute(rows, params):
    k = params.get("k", 1)
    return [dict(r, score=(r.get("rating_score") or 0) * k) for r in rows]


def explain(row, params):
    return {"说明": "插件自检引擎", "参数": params}
