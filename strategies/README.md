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

## v3 子文件夹插件（当前推荐，app.py 已一次性改造完成）

**每个策略一个子文件夹，新增策略只放文件，永不再改 app.py。**

```
strategies/
└─ my_fund_strategy/          # 文件夹名 = 策略 id，字母数字下划线
   ├─ strategy.json          # 策略定义（必须），enabled:true 才显示
   ├─ engine.py              # 计算引擎（可选）：default_params/compute/explain
   ├─ routes.py              # 自定义接口（可选）：handle(action, body, ctx) / stream(action, body, ctx)
   ├─ index.html             # 自定义页面（可选）
   └─ *.css / *.js           # 其他静态资源（可选）
```

通用层能力：

| 能力 | 路由 | 插件侧实现 |
|---|---|---|
| 策略发现 | `GET /api/strategies` | 扫描每个子文件夹的 `strategy.json`，返回 `_layout:"folder"` |
| 计算引擎 | `POST /api/strategy/compute` | `engine.py` 的 `default_params/compute/explain`，也可用 `<id>.py` 命名 |
| 自定义动作 | `GET/POST /api/strategy/<id>/<action>` | `routes.py` 的 `handle(action, body, ctx)` 返回 dict |
| 流式动作 | `POST /api/strategy/<id>/stream/<action>` | `routes.py` 的 `stream(action, body, ctx)` 生成器 yield SSE 帧 |
| 静态页面 | `/strategy/<id>/<path>` | 直接放 `index.html` / css / js 等文件 |

`ctx` 向插件注入 `db`（数据库函数，用法 `with ctx["db"]() as conn`）、`log_error`、`now_str`、`base`、`data_dir`、`folder`。插件无需 import app.py。

下划线开头的文件夹视为模板，**不加载**。`_plugintest/` 是可运行的插件自检样例，包含上述全部四类的最小实现，可作为新策略模板复制。

## v2 旧式单文件策略（向后兼容）

`strategies/engines/<engine_id>.py` 仍可加载，旧的双低示例继续有效。新增策略优先用 v3 子文件夹方式。

通用接口：
- `POST /api/strategy/compute`：`{engine, params?, rows?}` → 计算结果
- `POST /api/strategy/explain`：`{engine, row, params?}` → 溯源说明

引擎名仅允许字母/数字/下划线；引擎不存在或计算失败时前端自动回退到内置计算。

## 双低轮动（示例，暂不显示）

`dual-low.json` 是一个已接入接口但 `enabled: false` 的扩展策略样例。把它的 `enabled` 改为 `true` 即可在首页显示；不需要时直接删除该文件。
