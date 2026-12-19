# 策略扩展目录

本目录存放**可插拔策略定义**。把一个符合规范的 `.json` 文件放进本目录，重启本地服务后，该策略会出现在前端左侧「策略列表」；删除或把 `enabled` 设为 `false` 即可从首页移除。主程序（`app.py` / `web/index.html`）无需改动。

## 文件命名

- 每个策略一个独立的 `.json` 文件，文件名即策略标识，例如 `my_strategy.json`
- 以 `_` 开头的文件（如 `_template.json`）视为模板，不加载
- `enabled: false` 的策略不显示在首页

## 最小定义（v1 元数据型）

够让策略出现在侧栏并能点开一个基础页签：

```json
{
  "id": "my_strategy",
  "name": "我的策略",
  "desc": "一句话说明策略思想",
  "icon": "策",
  "enabled": true,
  "engine": null,
  "params": {},
  "views": ["overview", "all-bonds", "scoring"]
}
```

字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 唯一标识，建议与文件名一致（字母/数字/下划线） |
| `name` | 是 | 侧栏显示名称 |
| `desc` | 是 | 侧栏副标题，一句话说明 |
| `icon` | 否 | 侧栏图标文字，1 个字 |
| `enabled` | 是 | `true` 显示，`false` 隐藏 |
| `engine` | 否 | 算法模块名（见下），`null` 表示仅元数据 |
| `params` | 否 | 策略默认参数，键值对 |
| `views` | 否 | 该策略挂载的页签，取值见下方 |

`views` 可选值：`overview`（策略总览）、`all-bonds`（全部可转债）、`scoring`（评分计算）、`lines`（三线划线）、`compound`（复式计算）。

> 当前版本：策略定义用于**注册与切换显示**，计算仍由内置引擎承担。带新算法的策略需按 v2 规范提供 `engine` 模块——v2 通用层已落地，详见下方与笔记《扩展策略开发规范》。

## v2 带新算法策略（已落地）

后端通用层会按 `engine` 名动态加载 `strategies/engines/<engine_id>.py`，前端切换策略时自动调用通用接口。新增策略**无需改动 app.py**，只需：

1. 在 `strategies/engines/` 新建一个 `.py` 模块，实现 `default_params()` / `compute(rows, params)` / `explain(row, params)`
2. 在策略 json 里把 `engine` 设为模块名（不含 `.py`），并设 `enabled:true`
3. 重启服务，切换策略即自动调用引擎计算

`compute()` 返回的每条记录需含 `score`（综合分）、`buy_lines`（三线价格数组）、`hit_index`（命中档位，-1 未到）、`rules`（目标收益率档位）。参考 `engines/dual_low_v2.py`。

通用接口：
- `POST /api/strategy/compute`：`{engine, params?, rows?}` → 计算结果
- `POST /api/strategy/explain`：`{engine, row, params?}` → 溯源说明

引擎名仅允许字母/数字/下划线；引擎不存在或计算失败时前端自动回退到内置计算。

## 双低轮动（示例，暂不显示）

`dual-low.json` 是一个已接入接口但 `enabled: false` 的扩展策略样例。把它的 `enabled` 改为 `true` 即可在首页显示；不需要时直接删除该文件。
