# InvestToolLab 投资策略实验室

> 基于原 VBA 代码迁移到 Web

本地运行的数据服务：采集集思录可转债数据 → 标准化（对齐原 xlsm策略 的「数据源-jsl」口径）→ SQLite 入库 → 供前端页面调用。

## 快速开始（Windows）

1. 确保已安装 **Python 3.10+**（安装时勾选 `Add Python to PATH`）
2. 双击 **`run.bat`**
3. 浏览器自动打开 `http://127.0.0.1:8765`
4. 已预置一次游客模式采集快照（30 条），打开即可看到；点**刷新现价（保清单）**只按现有清单更新现价并重算三线，不增删标的、不清空价格分；点**拉取全量清单**才会重新采集并替换清单（返回条数异常偏少时自动拒绝覆盖，另有**强制拉取全量清单**供确认后覆盖）
5. 「全部可转债」页点**列设置**可逐列显隐、设置冻结左侧列数；次要字段与未获取的会员字段默认隐藏，列宽按内容自适应；分页支持 10 / 30 / 100 / 全部
6. 「策略总览 / 评分计算 / 三线划线 / 复式计算」各页表格右上角均有**快速搜索框**，输入代码、名称、正股代码或正股名即可实时筛选定位；策略总览与三线划线表展示**全部评分达标标的**，并可按**买点状态**筛选（全部 / 已到买点 / 仅已到建仓线 / 仅已到加仓线 / 仅已到重仓线 / 未到买点）与**税后正收益**筛选（全部 / 仅已到税后正收益 / 仅未达或未抓），两类筛选可叠加；买点状态按现价**已触及的最深档**判定（价格低于建仓线、加仓线、重仓线时分别显示对应档位），「策略总览」与「三线价格明细」两表中已触发的那一档价格均以红色高亮标注；「已到税后正收益」即到期税后收益 > 0、已算出三线的标的
7. 「策略总览」概述卡片与「三线划线」页提示区显示**已到买点数**与**税后正收益数**（已算出三线），两者均基于全部评分达标标的统计，展示全部不受截断，口径一致
8. 「策略总览」页参数设置区的权重（默认 70% / 30%）、**价格分算法**（原近 3 年区间极差分档 / 新近 3 年年化波动率分位数排名）及两种算法各自的可调参数（极差 5 档阈值、分位数每档占比与最高/最低分）与**三线目标税后收益率档位**（各评分档对应的建仓/加仓/重仓线收益率）均可手动调整，点**保存参数到后端**可持久保存（`data/config.json`，重启有效）；调整后三线价格立即按新档位重算，档位卡片与三线明细表同步更新；切换价格分算法后需到「评分计算」页点**重算价格分**重新打分
9. 「三线划线」明细表新增**当前税后收益**列与**集思录跳转**按钮；「复式计算」页分两个清单：**① 已持仓转债**（所有标记买入的转债）与 **② 进入复式转债**（已持仓且现价 > 130 元）；每条记录均保留**溯源买入**与**集思录跳转**按钮
10. 买入按**单价 + 数量**录入（金额 = 单价 × 数量，自动计算），**买入档位按实际买入单价自动判定**（单价低于哪条线即归入该档，允许低于划线价成交；历史记录展示时同样按单价重判），卖出同样按单价 + 数量；买入记录可手动**修改/删除**，卖出记录可手动**修改/删除**，防止误操作；溯源买入面板内列出全部卖出记录并支持逐条改删

## 获取完整数据（登录 cookie）

**推荐：自动登录（无需 F12）**

1. 在「全部可转债」页点击**自动登录获取 Cookie**
2. 程序弹出浏览器窗口打开集思录，在窗口中完成登录（账号密码/验证码手动输入）
3. 登录成功后程序自动检测登录态并保存 Cookie，**自动按现有清单刷新现价并重算三线**，原有转债清单与价格分保持不变
4. 如需纳入新上市转债，手动点**拉取全量清单**；如需更新评分，点**重算价格分**或对应税后收益抓取按钮

> 首次使用自动登录需要下载 Playwright 浏览器运行时，`run.bat` 会自动安装；账号密码不会经过本服务。

**手动方式（自动登录不可用时）**

1. 打开集思录登录页 `https://www.jisilu.cn/web/data/cb/list` 并登录
2. 登录后按 `F12` → `Network（网络）` → 刷新页面 → 找 `cb_list_new` 请求 → `Headers` 里复制 **Cookie** 整行
3. 点**手动配置 Cookie**，粘贴保存后同样**自动按现有清单刷新现价并重算三线**，不会覆盖清单或清空价格分
4. 需要新标的或新评分时再分别手动点**拉取全量清单** / **重算价格分**

> cookie 只保存在本地 `data/config.json`，**不会下发到前端**。过期后重复上述步骤更新即可。更新 Cookie 若尚未生效，接口可能只返回游客 30 条：此时现价刷新会提示失败并保留原清单与评分，全量清单拉取也会被安全阀拦截（HTTP 409），不会造成数据丢失。

## 数据口径

| 项目 | 说明 |
|---|---|
| 主数据源 | `https://www.jisilu.cn/data/cbnew/cb_list_new/`（63 字段，含名称/评级/到期/规模） |
| 上市状态过滤 | 经典版接口会一并返回待上市转债（价格为面值 100、成交量为 0、`list_dt` 为空），这类数据算出的收益没有意义。我按 `list_dt` 非空过滤，与集思录网页展示口径一致；跳过数量在采集完成提示中显示 |
| 校验源 | `https://www.jisilu.cn/webapi/cb/list/`（27 字段，实时行情） |
| 单位换算 | 涨跌幅、正股涨跌、溢价率、换手率、到期收益等百分数统一折算为**小数**（与原 xlsm 一致） |
| 评分字段 | 安全分：评级 AAA=10 / AA+=9 / AA=8 / AA−=7 / A+=6 / A=4 / A−=2 / 其他=0 |
| 价格分（算法与参数均可调） | 在「参数设置」页选择算法并调整各自参数，保存到本地 `data/config.json` 的 `params`：<br>**① 原算法 `amplitude`**：正股近 3 年区间极差 =（最高−最低）/最低；5 个分档阈值 `ampThresholds`（默认 `[0.6, 1, 2, 3, 5]`，依次对应 2 / 4 / 6 / 8 / 10 分，低于最小阈值得 0 分）可在界面手动修改；<br>**② 新算法 `ann_vol`**：正股近 3 年全样本对数收益率样本标准差 × √242（年化波动率，相邻记录间隔 > 7 自然日的停牌缺口跳过、不补零，最少 120 个有效日收益），全部标的算完后按年化波动率**降序分位数排名**；可调 `volBandPct`（每档占比%，默认 10）、`volScoreMax`（最高分，默认 10）、`volScoreMin`（最低分，默认 1），每档递减 1 分，无数据记 0 分。默认即前 10%→10 分、前 20%→9 分……前 100%→1 分；若整体评分偏高，可调小每档占比或降低最高分。<br>切换算法或修改上述参数后须在「评分计算」页点**重算价格分**才会按新参数重新打分；当日已抓过正股则复用 `price_series` 缓存，重新采集行情只更新现价与基础字段，已算出的价格分与税后收益按代码保留 |
| 综合分 | 安全分 × 0.7 + 价格分 × 0.3（权重可在前端调整，价格分算法见上） |
| 三线目标价 | **复利公式**：目标价 = 现价 × ((1 + 当前到期税后收益) ÷ (1 + 目标收益率)) ^ 剩余年限。目标收益率按评分分档：≥8.5→1/3/5%、≥8→2/4/6%、≥7.5→2.5/4.5/6.5%、≥7→4/6/8% |
| 税后收益 | 必须登录集思录详情页抓取（`ytm_after_tax` 字段），**不使用税前收益回退**；未抓到的标的不显示三线价。抓取带 0.8–2.0s 随机延时防封。提供**补缺抓取**（只抓 `ytm_after_tax IS NULL`）与**强制全部抓取**（先重新采集集思录最新现价，再重抓全部评分≥7 标的，使现价与税后收益保持同一时点）两个按钮，按钮旁显示最近抓取时间 |
| 抓取错误日志 | 所有采集任务（集思录列表、搜狐行情、详情页税后收益）失败均写入日志；「导入/导出」页底部可查看，评分页失败时也会直接显示失败清单 |
| 历史价格浏览 | 在「评分计算」页点某条记录的「过程」按钮，弹出的溯源面板内含正股历史价格趋势图（时间范围可调、每页条数可自定义）与分页明细，支持导出区间 CSV；点「新标签打开」会在**独立页面 `web/trace.html`** 展示同一条记录的完整评分过程与历史价格（含图表），不受主界面干扰 |
| 数据导出 | JSON 导出会嵌入**每只标的对应正股的全部历史收盘价**；溯源单条导出同样包含该正股完整历史 |
| 会员字段 | 未登录时接口返回 `buy`，入库为 `null`，并在 `member_fields` 中标记 |
| 可追溯 | 每次采集的完整原始响应写入 `snapshots` 表，标准化结果写入 `bonds` 表 |

## HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/status` | cookie 状态、最后采集时间、记录数 |
| GET | `/api/bonds` | 标准化后的可转债数据（前端主接口） |
| POST | `/api/login/start` | 启动自动登录浏览器（弹窗登录后自动保存 Cookie） |
| GET | `/api/login/status` | 查询自动登录进度 |
| POST | `/api/fetch` | 拉取全量清单并替换入库；库内 ≥100 条而接口返回不足 60% 时默认拒绝覆盖（409 保护），传 `{"force":true}` 强制覆盖 |
| POST | `/api/refresh_prices` | 按现有清单刷新现价与行情字段，不增删标的、不改动价格分与税后收益；更新 Cookie 后自动调用 |
| POST | `/api/score/refresh/stream` | **流式**重算价格分（SSE）；每算完一条立即推送进度，前端边收边显示。事件：`start` / `progress` / `done` |
| POST | `/api/score/refresh` | 同上，JSON 汇总版（兼容旧调用，不逐条推送）。可传 `{"limit":3}` 小规模测试；带 200–300ms 随机间隔、当日缓存跳过 |
| POST | `/api/ytm/refresh/stream` | **流式**抓集思录详情页税后收益（SSE），逐条推送进度。仅抓评分≥7；`only_missing=true` 补缺、`false` 全量重抓 |
| POST | `/api/ytm/refresh` | 同上，JSON 汇总版（兼容）。必须登录 Cookie，0.8–2.0s 随机延时防封；默认 `{"only_missing":true}` |
| GET | `/api/errors` | 抓取错误日志（Cookie 失效、限流、解析失败等），供分析排查 |

> 前端「重算价格分」与「补缺抓取 / 强制全部抓取」均走 `/stream` 流式接口，计算过程中页面会逐条显示每个标的的结果（成功/无数据/失败），无需等待全部完成。SSE 事件为 `data: {json}\n\n` 格式，`progress` 事件含 `i/total/code/name/status` 等字段。
| GET | `/api/price/codes` | 列出已有历史收盘价的正股（正股代码 + 名称 + 起止日期） |
| GET | `/api/price/series?code=<正股代码>&start=&end=` | 按正股代码与时间范围返回收盘价序列 + 区间统计 |
| GET | `/api/score/status` | 评分重算历史与价格点数量 |
| GET | `/api/strategies` | 扫描 strategies/ 子文件夹插件 + 旧式 json，返回已启用策略定义 |
| POST | `/api/strategy/compute` | 通用计算：按 engine 动态加载模块并计算评分/三线/买点 |
| POST | `/api/strategy/explain` | 通用溯源：调用引擎 explain() 返回计算过程 |
| POST | `/api/strategy/<id>/<action>` | 插件自定义动作（如基金策略的 `funds`、`global_update`、`db_clean`） |
| POST | `/api/strategy/<id>/stream/<action>` | 插件 SSE 流式动作（如 `nav_fetch`、`estimate_fetch`），事件 `start` / `progress` / `error` / `done` |
| GET | `/strategy/<id>/<path>` | 插件独立页面与静态资源 |
| POST | `/api/positions` | 买卖/持仓标记入库（GET 读取） |
| GET | `/api/db/stats` | 各表行数、数据库体积与保留策略 |
| POST | `/api/db/clean` | 清理临时数据表（持仓与快照禁止清理） |
| GET | `/api/config` | 查看/保存 cookie 与策略参数（`wRating` / `wVol` / `threshold` / `tiers` / `volAlgo`） |
| GET | `/api/snapshots` | 采集历史 |
| GET | `/api/export?format=csv\|json` | 导出数据 |

## 目录

```
cb_strategy_service/
├─ run.bat
├─ requirements.txt
├─ app.py
├─ web/index.html          # 前端页面
├─ strategies/             # 扩展策略目录（可插拔）
│  ├─ README.md            # 开发规范
│  ├─ _template.json       # 策略模板（不加载）
│  ├─ dual-low.json        # 双低轮动示例（enabled=false，首页不显示）
│  ├─ _plugintest/         # v3 插件自检样例
│  ├─ fund_compound_sell/  # 基金复式卖出策略（已启用）
│  │  ├─ strategy.json     # 策略注册
│  │  ├─ engine.py         # 回撤与信号计算
│  │  ├─ routes.py         # 自定义接口与 SSE 抓取
│  │  ├─ fund_db.py        # 数据层（fs_* 五张表）
│  │  ├─ fund_source.py    # 净值/估值多源接口
│  │  └─ index.html / app.js / README.md
│  ├─ dividend_tech_signal/ # 红利类指数技术买卖点策略（已启用）
│  │  ├─ strategy.json     # 策略注册
│  │  ├─ dts_engine.py     # 周线均线与买卖点计算
│  │  ├─ routes.py         # 自定义接口与 SSE 抓取
│  │  ├─ dts_db.py         # 数据层（dts_* 六张表）
│  │  ├─ dts_source.py     # 指数K线/实时价多源接口
│  │  ├─ dts_etf.py        # 跟踪 ETF 分红抓取与股息率计算
│  │  └─ index.html / app.js / README.md
│  ├─ dividend_yield_calc/ # 分红率计算器（已启用）
│  │  ├─ strategy.json     # 策略注册
│  │  ├─ dyf_engine.py     # 特别分红识别、多口径股息率与 ROCE 计算
│  │  ├─ routes.py         # 标的增删改与计算接口
│  │  ├─ dyf_db.py         # 数据层（dyf_* 六张表）
│  │  ├─ dyf_source.py     # 分类识别、四类分红源与现价/净值接口
│  │  └─ index.html / app.js / README.md
│  ├─ roce_screener/        # ROCE筛选器（已启用）
│  │  ├─ strategy.json     # 策略注册
│  │  ├─ rs_db.py          # 数据层（rs_* 四张表）
│  │  ├─ rs_source.py      # 全量A股名单、东财财务数据与反爬限速
│  │  ├─ rs_engine.py      # 全量年报 ROCE、近3/5年平均与 TTM 计算
│  │  ├─ rs_worker.py      # 后台线程单例与断点续跑
│  │  ├─ routes.py         # 任务控制、进度、总览与明细接口
│  │  └─ index.html / app.js / README.md
│  └─ engines/             # v2 算法模块
│     └─ dual_low_v2.py    # 示例引擎
└─ data/                   # 运行时自动生成
   ├─ cb_strategy.db       # SQLite
   └─ config.json          # 本地 cookie 配置
```

## 数据保存策略

数据库按数据性质区分，避免越用越大：

| 表 | 性质 | 处理 |
|---|---|---|
| `positions` | 长期保存 | 买入 / 持仓 / 卖出标记，永不清理；存浏览器 localStorage 的同时同步入库 |
| `bonds` | 当前快照 | 每次采集整体替换，固定条数 |
| `snapshots` | 可再生 | 原始响应，保留最近 20 条，超出自动清理 |
| `fetch_errors` | 日志 | 保留最近 500 条 |
| `amplitude_runs` | 计算日志 | 保留最近 100 条 |
| `price_series` | 临时计算数据 | 历史行情按正股 × 交易日封顶，主键去重不重复增长 |
| `fs_funds` / `fs_sells` / `fs_config` | 长期保存 | 基金复式卖出策略的清单、卖出记录与全局参数，禁止清理 |
| `fs_nav` / `fs_estimate` | 可再生 | 历史净值与日内估值缓存，在策略页的数据库清理区可勾选清理 |
| `dts_indices` / `dts_config` / `dts_etf_map` | 长期保存 | 红利类指数跟踪清单、均线参数、指数↔跟踪 ETF 绑定与时间段，禁止清理 |
| `dts_kline` / `dts_quote` / `dts_etf_dividend` | 可再生 | 指数历史日K、当日现价与 ETF 分红明细缓存，在策略页的数据库清理区可勾选清理 |
| `dyf_targets` / `dyf_config` / `dyf_ondemand` | 长期保存 | 分红率计算器的标的清单、全局参数与按需查询标的记录，禁止清理 |
| `dyf_dividends` / `dyf_quotes` / `dyf_roce` | 可再生 | 分红明细、现价/净值与个股 ROCE 年报财务缓存，在策略页的数据库清理区可勾选清理 |
| `rs_stocks` / `rs_task` / `rs_config` | 长期保存 | ROCE筛选器的全量A股名单、后台任务状态与速率参数，禁止清理 |
| `rs_financial` / `rs_pe` | 可再生 | ROCE筛选器的全量年报与季报财务缓存、全市场静态/TTM PE 快照，在策略页的数据库清理区可勾选清理 |

接口 `GET /api/db/stats` 可查看各表行数、数据库体积与保留策略；「导入 / 导出」页的**数据库状态**卡片展示同样的信息，并可勾选清理临时数据表（采集快照、历史行情、抓取错误日志、评分计算日志）。`POST /api/db/clean` 采用白名单，`positions`（持仓）与 `bonds`（当前快照）禁止清理。基金复式卖出策略通过 `/api/strategy/fund_compound_sell/db_stats` 与 `db_clean` 单独管理 `fs_*` 表（白名单 `fs_nav` / `fs_estimate`）；红利类指数技术买卖点策略通过 `/api/strategy/dividend_tech_signal/db_stats` 与 `db_clean` 管理 `dts_*` 表（白名单 `dts_kline` / `dts_quote` / `dts_etf_dividend`）；分红率计算器通过 `/api/strategy/dividend_yield_calc/db_stats` 与 `db_clean` 管理 `dyf_*` 表（白名单 `dyf_dividends` / `dyf_quotes` / `dyf_roce`）；ROCE筛选器通过 `/api/strategy/roce_screener/db_stats` 与 `db_clean` 管理 `rs_*` 表（白名单 `rs_financial` / `rs_pe`）。

## 扩展策略

### 已内置策略摘要

| 策略 | 标识 / 图标 | 页面结构 | 核心逻辑 | 数据源与存储 | 详细文档 |
|---|---|---|---|---|---|
| **基金复式卖出** | `fund_compound_sell` /「基」 | 策略总览 / 基金净值获取和复式计算 / 参数设置 | 买入标记后做逐档回撤：首档 **10%**、每档递减 **2%**、档位上限 **5**（每支基金与全局参数均可调）；**日内估值**与**盘后净值**两列独立计算、触发红色高亮，只提示不自动卖；手动点卖出记录**比例**（分数如 `1/3`）并按当日净值记录，卖出后重置基准日与档位；当日净值未出时允许先记卖出、事后按卖出日净值回填；已清仓停止计算；卖出与清仓记录均可改可删 | 基金清单手动输入代码/名称并联想入库；历史净值统一 **180 个交易日**，由 `f10/lsjz` 实时接口与 `pingzhongdata` 双源合并并缓存，逐行标注来源及可视化页面跳转；日内估值三级容错（天天基金新版 → dayfund.com.cn → 新浪），涨跌幅按源口径显示、缺失时按估值日前一交易日净值自算；数据存 `fs_funds` / `fs_nav` / `fs_estimate` / `fs_sells` / `fs_config` 五张表，共用 `data/cb_strategy.db` | `strategies/fund_compound_sell/README.md` |
| **红利类指数技术买卖点** | `dividend_tech_signal` /「红」 | 策略总览 / 指数详情 / 参数调整 | 跟踪指数清单手动添加（默认留空，可一键载入 10 只红利指数）；买点＝现价跌破 **144/175/350 周均线**，卖点＝现价涨超均线 ×(1+**12.5%/15%/30%**)，档位与阈值可在参数调整页增删（最多 5 档）；总览表格展示各档买/卖点线、距达成涨跌幅（正红负绿）与达成情况，点击指数进详情查看 K 线走势、均线实线（买点线）、历史卖点虚线与▲/▼触发标注；详情页价格图表上方支持手动绑定跟踪 ETF 代码，按东财 F10 分红明细展示近1年股息率、近N年平均股息率（时间段可选）与今年已分红金额；首屏读本地缓存秒开，实时价后台静默刷新 | 历史日K以东财 `push2his` 按 3 年分段拉取为主、中证官网补 350 周预热、腾讯/新浪日K按市场兜底；现价东财批量 `ulist.np/get` 优先，叠加逐只实时与日K运行值、当日现价缓存三层容错；交易时段用日内实时价、其余用收盘价；ETF 分红取东财天天基金 F10 `fhsp_{code}.html` 静态页，ETF 现价取腾讯行情（新浪/东财兜底），三项股息率均按每份分红 ÷ 现价计算；支持中证 000/930/932/H 系、深证 399 系、国证 980 系与恒生 HSH 系；数据存 `dts_indices` / `dts_kline` / `dts_quote` / `dts_config` / `dts_etf_map` / `dts_etf_dividend` 六张表，共用 `data/cb_strategy.db` | `strategies/dividend_tech_signal/README.md` |
| **分红率计算器** | `dividend_yield_calc` /「息」 | 计算总览 / 标的详情 / 参数设置 | 支持**开放基金、ETF、A股、B股**手动添加代码并持久化，自动识别类型且可手动修正；以**常态年度股息率**（剔除特别分红后的近 N 年自然年度均值 ÷ 现价/净值）为主口径，并列中位数年度股息率、**静态股息率**（四类标的均计算）、TTM 股息率、近N年平均（时间段可调）与今年已分红；总览表头点击可按股息率、ROCE 等列排序；个股 ROCE 按「年报营业利润 ÷ (总资产 − 流动负债)」计算，总览显示近5年平均、详情给出最新年报与近3/5年平均及逐年明细；**预案参与计算**可开关，特别分红按「近8笔及前后2年邻域中位数 × 倍数」自动识别并支持逐笔手动排除；详情页提供年度分红柱状图与逐笔明细溯源；支持复用主程序自动获取集思录 Cookie，从持仓页增量导入尚未收录的标的；详情页支持任意代码按需计算（不入总览清单）并与 ROCE 筛选器双向跳转 | 开放基金/ETF 分红取东财 F10 `fhsp`，分母为 `f10/lsjz` 最新净值或场内现价；A股分红取新浪分红送配列表；**B股直接取新浪明细页公告披露的 USD/HKD 税前红利（每10股→每股）÷ 腾讯本币现价，不做汇率折算**，官方汇率仅作溯源；个股 ROCE 取东财 F10 通用企业利润表 `RPT_F10_FINANCE_GINCOME`（营业利润）与资产负债表 `RPT_F10_FINANCE_GBALANCE`（总资产、流动负债合计）；数据存 `dyf_targets` / `dyf_dividends` / `dyf_quotes` / `dyf_roce` / `dyf_ondemand` / `dyf_config` 六张表，共用 `data/cb_strategy.db` | `strategies/dividend_yield_calc/README.md` |
| **ROCE筛选器** | `roce_screener` /「R」 | 筛选总览 / 个股明细 / 参数设置 | 后台筛选**全量 A股（沪深 + 北交所，排除银行/证券/保险等金融类及近2年无年报退市标的，约 5830 只）**的 ROCE，按「年报营业利润 ÷ (总资产 − 流动负债)」计算并穷尽全部已披露年报；总览展示 **TTM ROCE、最新年报 ROCE、近3年平均、近5年平均、静态 PE、TTM PE**及年报数，支持阈值/关键词/自定义近N年/PE≤X 筛选、表头排序与 CSV 导出；点击代码进入个股明细查看 TTM 计算拆解与逐年 ROCE 明细；后台抓取支持启动/暂停/继续/停止与刷新/关闭页面后持续运行、断点续跑，进度实时可查；参数设置页展示后台失败日志与重跑失败项，个股明细可跳转分红率明细 | 全量名单取东财 `RPT_F10_BASIC_ORGINFO`（按 `EM2016` 一级「金融」剔除银行/证券/保险/多元金融约 124 只）；财务数据取东财 F10 `RPT_F10_FINANCE_GINCOME`（营业利润）与 `RPT_F10_FINANCE_GBALANCE`（总资产、流动负债合计），按 `SECUCODE` 分页拉全历史；静态/TTM PE 取东财 `RPT_VALUEANALYSIS_DET` 最新交易日批量分页（`PE_LAR` / `PE_TTM`）；单线程随机间隔（默认 2.0~4.5 秒/只、两表间 0.6~1.5 秒）、随机 UA/Referer、失败指数退避重试与自动重跑；后台线程由 `sys.modules` 单例持有，状态持久化在 `rs_stocks` / `rs_financial` / `rs_pe` / `rs_task` / `rs_config` 五张表，共用 `data/cb_strategy.db` | `strategies/roce_screener/README.md` |

**v3 子文件夹插件（当前方式）**：每个策略一个子文件夹，新增策略只放文件，**永不再改 app.py**。新增插件时在本节摘要表追加一行即可。

```
strategies/<策略id>/
├─ strategy.json   定义（必须，enabled:true 才显示）
├─ engine.py       计算引擎（可选）：default_params/compute/explain
├─ routes.py       自定义接口（可选）：handle(action,body,ctx) / stream(action,body,ctx)
└─ index.html      独立页面（可选），另有 css/js 等资源直接放同目录
```

> 多个插件并存时，模块名必须唯一：不要用裸 `import engine`（会被其他插件的 `engine.py` 占用 `sys.modules["engine"]`），建议引擎文件带策略前缀（如 `dts_engine.py`），并在 `routes.py` 中用 `importlib.util.spec_from_file_location` 以唯一模块名加载。

通用路由：`/api/strategy/<id>/<action>`（动作）、`/api/strategy/<id>/stream/<action>`（SSE 流式）、`/strategy/<id>/<path>`（静态页面）。下划线开头的文件夹视为模板不加载；`strategies/_plugintest/` 是含全部四类实现的自检样例，可复制为新策略起点。

旧式 `strategies/*.json` 与 `strategies/engines/*.py` 继续兼容（如 `dual-low.json`，默认 `enabled:false`）。详细规范见 `strategies/README.md` 与 ima 笔记《扩展策略开发规范》。

## 安全提醒

- 不要把 `data/config.json` 发给别人或提交到代码仓库
- 后续模块接入后端时，凭证统一走本地配置或环境变量，不写进前端代码
