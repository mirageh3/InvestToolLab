# InvestToolLab 投资策略实验室

> 基于原 VBA 代码迁移到 Web

本地运行的数据服务：采集集思录可转债数据 → 标准化（对齐你 xlsm 的「数据源-jsl」口径）→ SQLite 入库 → 供前端页面调用。

## 快速开始（Windows）

1. 确保已安装 **Python 3.10+**（安装时勾选 `Add Python to PATH`）
2. 双击 **`run.bat`**
3. 浏览器自动打开 `http://127.0.0.1:8765`
4. 已预置一次游客模式采集快照（30 条），打开即可看到；点**刷新集思录数据**可重新采集
5. 「全部可转债」页点**列设置**可逐列显隐、设置冻结左侧列数；次要字段与未获取的会员字段默认隐藏，列宽按内容自适应；分页支持 10 / 30 / 100 / 全部

## 获取完整数据（登录 cookie）

**推荐：自动登录（无需 F12）**

1. 在「全部可转债」页点击**自动登录获取 Cookie**
2. 程序弹出浏览器窗口打开集思录，请在窗口中完成登录（账号密码/验证码由你输入）
3. 登录成功后程序自动检测登录态并保存 Cookie，页面显示「Cookie 已自动保存」
4. 点**刷新集思录数据**即可拿到全量数据

> 首次使用自动登录需要下载 Playwright 浏览器运行时，`run.bat` 会自动安装；账号密码不会经过本服务。

**手动方式（自动登录不可用时）**

1. 打开集思录登录页 `https://www.jisilu.cn/web/data/cb/list` 并登录
2. 登录后按 `F12` → `Network（网络）` → 刷新页面 → 找 `cb_list_new` 请求 → `Headers` 里复制 **Cookie** 整行
3. 点**手动配置 Cookie**，粘贴保存
4. 再点**刷新集思录数据**

> cookie 只保存在本地 `data/config.json`，**不会下发到前端**。过期后重复上述步骤更新即可。

## 数据口径

| 项目 | 说明 |
|---|---|
| 主数据源 | `https://www.jisilu.cn/data/cbnew/cb_list_new/`（63 字段，含名称/评级/到期/规模） |
| 校验源 | `https://www.jisilu.cn/webapi/cb/list/`（27 字段，实时行情） |
| 单位换算 | 涨跌幅、正股涨跌、溢价率、换手率、到期收益等百分数统一折算为**小数**（与你 xlsm 一致） |
| 评分字段 | 安全分：评级 AAA=10 / AA+=9 / AA=8 / AA−=7 / A+=6 / A=4 / A−=2 / 其他=0 |
| 价格分 | 抓正股近 3 年日线收盘价，振幅 =（最高−最低）/最低；按 0.6→2、1→4、2→6、3→8、5→10 分档 |
| 综合分 | 安全分 × 0.7 + 价格分 × 0.3（权重可在前端调整） |
| 评分可追溯 | 原始收盘价写入 `price_series` 表，每次重算写入 `amplitude_runs` 表 |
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
| POST | `/api/fetch` | 立即采集并入库 |
| POST | `/api/score/refresh` | 抓正股近 3 年收盘价，重算价格分并写回（可传 `{"limit":3}` 小规模测试）；带 200–300ms 随机间隔、失败重试 2 次、当日缓存跳过 |
| GET | `/api/price/codes` | 列出已有历史收盘价的正股（正股代码 + 名称 + 起止日期） |
| GET | `/api/price/series?code=<正股代码>&start=&end=` | 按正股代码与时间范围返回收盘价序列 + 区间统计 |
| GET | `/api/score/status` | 评分重算历史与价格点数量 |
| GET/POST | `/api/config` | 查看/保存 cookie |
| GET | `/api/snapshots` | 采集历史 |
| GET | `/api/export?format=csv\|json` | 导出数据 |

## 目录

```
cb_strategy_service/
├─ run.bat
├─ requirements.txt
├─ app.py
├─ web/index.html          # 前端页面
└─ data/                   # 运行时自动生成
   ├─ cb_strategy.db       # SQLite（bonds + snapshots）
   └─ config.json          # 本地 cookie 配置
```

## 安全提醒

- 不要把 `data/config.json` 发给别人或提交到代码仓库
- 后续模块接入后端时，凭证统一走本地配置或环境变量，不写进前端代码
