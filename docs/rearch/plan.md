# 重构执行计划（dev-rearch）

对应 `docs/理想架构.md`。这个分支只做重构，**不发版**；发版仍走
`dev/liyufei-lyle` → `main`。两份代码在迁移期并行存在，靠兼容垫片共存。

## 0. 分支与发布

| 分支 | 用途 | 谁能合 |
|---|---|---|
| `dev/liyufei-lyle` | 线上功能与修复，继续发代码包 / APK | 用户点头后合 main |
| `dev-rearch` | 架构重构（内核、新前端、新服务端） | 阶段性 `--no-ff` 合回 dev，不直接发版 |

合并节奏：每个里程碑完成后先把 `dev/liyufei-lyle` 合进 `dev-rearch`（吸收新
功能），再评估把重构成果合回去。**不允许**在 rearch 上顺手改产品逻辑。

## 1. 里程碑

### M1 领域内核（本次完成）

目标：把"纯计算"从业务代码里剥出来，成为独立、可测试、唯一的一份。

已完成：

- `kernel/` 包（`__init__.py` 写明三条规则：不 import 上层、不做 I/O、确定性）
- `kernel/constants.py`：`RUN_TYPES` / `BIKE_TYPES` / `SWIM_TYPES` 的唯一一份；
  `garmin_cn/sports.py` 改为从内核 import（依赖方向变成单向）
- `kernel/interval.py`：间歇切分（原 `garmin_cn/interval.py`）
- `kernel/easteregg.py`：彩蛋判定（原 `garmin_cn/easteregg.py`）
- `garmin_cn/interval.py`、`garmin_cn/easteregg.py` 变成**兼容垫片**，只转发
- `tools/kernel_golden.py` + `kernel/tests/golden/interval.json`：
  83 条真实活动明细的结果快照，改内核必须过它
- `android/sync_python.{sh,bat}` 同步 `kernel/`，`kernel/tests` 不进 APK

验收：`cli.py selftest` 通过、`tools/kernel_golden.py` 一致、APK 同步脚本能跑。

### M2 前端骨架 + 只读「今日」（下一步）

- `web/`：Vite + React + TS，设计令牌、路由、查询层
- `server/api/`：新增只读 JSON 接口（今日、历史），先包着现有 Python 逻辑，
  不重写
- APK 里用特性开关让内测用户进 SPA 路由，其余人仍是旧 HTML
- 验收：TTI < 1.5s、今日页数据与旧页面一致（截图 + 数字对拍）

### M3 同步层（本地优先）

- 本地库 schema（活动 / 日汇总 / 计划 / 笔记），op-sqlite + IndexedDB 双适配
- `push/pull` 游标协议与三种合并语义（追加 / 字段 LWW / 集合并集）
- 离线队列与冲突可见
- 验收：飞行模式下改计划、写笔记、看历史，恢复网络后一致

### M4 小组与实时

- 服务端把小组/远征的物化视图独立出来，SSE 推送共享状态变化
- 小组页迁到 SPA；旧 `/w` 改为 302
- 验收：队友上报后 2s 内上榜并高亮

### M5 iOS 与分享

- Capacitor iOS 壳（同一份 web）
- 活动图改为内核出 SVG，服务端转 PNG，分享页 `/s/<id>`
- 验收：同一活动在 Android / iOS / 网页三端出图逐像素一致

### M6 收尾

- 删兼容垫片、删 `serve.py` 的 HTML 渲染、退役代码包（换签名 JS 包 + 灰度）
- 验收：删掉旧路径后所有指标不退化

## 2. 迁移期必须遵守的三条

1. **内核只放稳定逻辑。** 代码包只覆盖 `garmin_cn`，不覆盖 `kernel`——改内核
   必须发 APK。所以先搬已经稳定、有金标准兜底的算法（间歇、彩蛋），
   正在快速迭代的（计划生成、卡片版式）等稳定了再搬。
2. **改内核必须先跑金标准。** `python tools/kernel_golden.py`；
   故意改行为时用 `--update`，并在提交信息里写清哪几条、为什么。
3. **垫片里不许写逻辑。** `garmin_cn/interval.py` 只做转发。否则"同一件事两份
   实现"会以另一种形式回来。

## 3. 当前门禁

```bash
python cli.py selftest              # 2034 条断言
python tools/kernel_golden.py       # 83 条真实明细的行为锁定
server/test_groups.py               # 324 项
server/test_web.py                  # 42 项
tools/test_bgsync.py                # 20 项
python tools/text_audit.py          # 基线 54 处，不得新增
python tools/audit_ui.py --width 360 390 430
```

M2 起再加两条：SPA 的 `npm run build` 必须无错、契约测试（内核 Python ↔ TS
子集对拍）。

## 4. 目录约定（目标形态）

```
kernel/            纯函数，无 I/O，唯一一份计算
garmin_cn/         现有业务层（I/O、连接器、旧 HTML 渲染）——迁移期继续存在
server/            网关：设备 API、网页、组、后台
web/               SPA（M2 起）：Android/iOS/浏览器共用
  src/api/         接口层（fetch + SSE）
  src/store/       本地库与查询缓存
  src/pages/       页面
  src/design/      设计令牌
tools/             门禁与发布脚本
```
