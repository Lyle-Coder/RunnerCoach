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

### M2 前端骨架 + 只读「今日」（已完成）

- `web/`：Vite + React + TS（**零 UI 库**），设计令牌由 `design.py` 生成，
  手写 30 行路由、一个 fetch 封装、一个 45 秒查询缓存
- `server/api/`：只读 JSON 接口 `/api/v1/{me,today}`，子进程 + Cookie 鉴权
- 口径收敛：`garmin_cn/todayapi.py` 是新的一份视图模型，结论/基线/建议三件
  文案搬过去，`ui.py` 里那三个函数降级为转发——**同一份口径两种渲染**
- `server/spa.py`：`/next/*` 静态托管 + history 回退
- 灰度：`RC_SPA=1` 或 `?spa=1` 让 `/app` 303 到 `/next`，`?spa=0` 回旧版
- 验收：本地 40ms 出骨架（骨架先出、数据后到）、`test_web.py` 67 项全绿、
  接口与原页面逐项对拍（结论句/分数一致）
- **APK 内嵌推迟到 M5**：代码包只覆盖 `*.py`，静态资源塞不进热更新；
  Capacitor 壳本来就在 M5，那时一起做，不做「把 JS 塞进 Python 模块」这种绕法
- 契约文档：`docs/rearch/api.md`

### M3 同步层（本地优先）（已完成）

- 本地库 `web/src/store/`：适配器接口（5 个方法）+ IndexedDB 实现 + 内存兜底；
  表：`days` / `acts` / `plan` / `notes` / `outbox` / `meta` / `today`
- 协议 `/api/v1/sync`：GET 拉（整窗口 + rev 游标）、POST 推（OCC `base_rev`）；
  服务端 `server/api/sync.py`，`sync.db` 存 `revs` / `changes` / `tombstones` /
  `applied`（幂等）
- 合并语义只有两种：`note`、`plan`，都是「整条替换 / 撤销」，冲突判定看
  `base_rev` 是否等于服务端 rev。**不用时间戳定胜负**（客户端时钟不可信）
- 冲突可见：并排显示「我的 / 服务器的」，两个按钮；校验失败单独一栏只能丢弃
- 页面：今日（本地优先 + 笔记卡）、`/next/plan`（休息 / 备注）、`/next/history`
- 验收：断网模拟（接口全 503）下今日/历史照常渲染、写笔记进 outbox 并显示
  「1 条待同步」；`test_sync.py` 36 项、`test_web.py` 78 项全绿
- 契约与边界：`docs/rearch/sync.md`
- **没做**：改课次内容（留 App）、SQLite 适配器（M5 随 Capacitor）、SSE（M4）

### M4 小组与实时（已完成）

- 事件总线 `server/live.py`：进程内频道 + 每订阅者 32 深队列 + 32 条环形补发；
  慢消费者置 `overflow` → 前端 `resync`
- `groups._notify()` 挂在四个写入点（上报 / 评论 / 建赛事 / 改名），**推送失败
  不影响写**；上报后立刻 publish `board`
- SSE `GET /api/v1/live?gid=N`（`server/api/live.py`）：先验成员身份再发头，
  20 秒心跳，支持 `Last-Event-ID` 补发
- 组只读 JSON `server/api/groupapi.py`：`/api/v1/groups`、
  `/api/v1/group/{gid}/board?range=week|month`，数值全部来自 `groups.api_*`
- 小组页 `/next/group[/{gid}]`：实时徽标（实时 / 重连中）、周月切换、
  变动的行闪 3 秒；断线由浏览器自动重连，不用点按钮
- 灰度：`/w` 与 `/w/g/{id}` 在 `RC_SPA=1` 或 `?spa=1` 时 303 到 SPA，`?spa=0`
  回旧页面
- **没做「物化视图」**：实测 `api_board` 只要 10~20ms，而缓存不失效正好会制造
  「队友上报了榜单不动」——那正是 M4 要治的症状。选择「不缓存 + 事件驱动重取」
- 验收：`test_web.py` 里 A 挂 SSE、B 上报 5.2km，**2 秒内收到 `event: board`**
  （实测 <100ms）；`test_web` 90 项、`test_groups` 324 项全绿
- 设计说明与边界：`docs/rearch/live.md`

### M5 分享（已完成）/ 原生壳（Android 已内嵌，未发布）

分享部分：

- 活动图在客户端出（WebView 里的 html2canvas，App 与网页同一段代码），
  `POST /api/v1/share` 收 PNG 发短链
- `GET /s/<token>` 公开页：不需要登录、`noindex`、`og:image` 绝对地址
- `GET /s/<token>/card.png` 原样返回上传字节（不重压）
- token `secrets.token_urlsafe(12)`；每人每小时 20 条；90 天过期，
  `deploy/cleanup.py` 每天 04:10 清
- 客户端：卡片页多一个「分享链接」按钮，出 1 倍图（1080 宽，300~600 KB）上传，
  页面上给出链接 + 复制
- 验收：`test_web.py` 9 项分享用例（含「图片与上传字节完全一致」）

**没做「内核出 SVG」**：活动图版式 2000 多行 CSS，重写成 SVG 等于把同一张图
实现两遍——正是这轮重构要消灭的东西。三端一致现在靠「同一段渲染代码 + 同一张
PNG」，而不是「两份实现碰巧长得一样」。

原生壳（Android 已做，未发布；iOS 定档不做壳）：

- 走「SPA 放进 App 自带本地服务」，不走 Capacitor + 远程接口（Cookie 不通、
  离线没了、两套鉴权）
- `garmin_cn/spaserve.py`：静态托管**一处实现**，云端 `server/spa.py` 与 App 都调它
- `garmin_cn/native.py`：`/api/v1/{today,sync,me}` 读本机；同步协议复用
  `garmin_cn/syncapi.py`（`server/api/sync.py` 已降为转发），**没有第二份实现**
- 产物随包：`sync_python.*` 把 `server/web/spa` 拷成 `garmin_cn/spaweb`
- 入口：我的 → 试用新版界面（Beta）；默认首页仍是旧页面
- 版本号沿用 `2.0.3 / 171`（未发布，可覆盖安装）；正式发版前要抬
- iOS：只用网页版 + 分享链接，不装 Python 运行时
- 详见 `docs/rearch/native.md`

### M6 收尾（进行中）

- ✅ **删兼容垫片**（2026-11-24）：`garmin_cn/{interval,easteregg}.py` 已删，
  全仓库只剩 `kernel/` 一份；selftest 加内核边界断言（不 import 上层、不 I/O、
  垫片不许长回来）
- ✅ **代码包多 base 并存**：`by-base/<版本>.json` + 客户端 `?base=`；修掉
  「发一次新版 APK，老设备从此收不到任何代码包」
- ✅ **「我的」搬进 SPA**：`/next/me` 由 `web/src/pages/Me.tsx` 渲染，数据来自
  `native.me()`，动作走 App 已有的 `window.GC.action()` 桥；`GET /me` 303 过去，
  `?legacy=1` 或没有构建产物时仍回旧页面。新增 `tools/test_native.py`（23 项，
  App 本地服务原来零测试）
- ✅ **界面覆盖包（只发 CSS）**：`garmin_cn/uipack.py` + `server/ui_override.py` +
  `tools/publish_ui.py`；硬校验禁 `url()`/`@import`/`expression()`，改不了文案
- ✅ **路由带页面树 + 返回恢复锚点**：`web/src/lib/router.ts`（`metaOf` 定上一级、
  站内跳转走 pushState、`popstate` 恢复 scrollY、`window.__rcBack()` 给原生返回键）；
  第一个二级页 `/next/day/{date}`（历史行点进去）；`tools/test_spa_nav.py` 真浏览器
  验证「点进→返回→滚动回到原处」
- ❌ **删旧 HTML 渲染**：还剩 13 个页面只有旧实现（活动详情/计划编辑/教练/远征/
  赛事/体态/训练导入/文件/运动设置/账号/隐私/本机小组），搬一页删一页，
  清单与顺序见 `docs/rearch/m6.md` §2
- ❌ **退役代码包**：只做到「样式不发版」；「行为不发版」需要签名 JS 包
  （自实现 Ed25519），`docs/rearch/m6.md` §3 里给了判断
- 验收口径：搬走的页面功能不缺、旧路由 302 到 SPA（不是 404）、审计与首屏不退化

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
server/test_web.py                  # 108 项（含 /api/v1、/next、SSE、分享、多 base、界面包）\ntools/test_native.py                # 24 项（App 本地服务：/next、/api/v1、旧路由 302）\ntools/test_spa_nav.py               # 7 项（真浏览器：跳转不刷新、返回恢复锚点）
server/test_sync.py                 # 36 项（合并语义 / 冲突 / 幂等）
tools/test_bgsync.py                # 20 项
python tools/text_audit.py          # 基线 54 处，不得新增
python tools/audit_ui.py --width 360 390 430
```

M2 起再加两条：

```bash
cd web && npm run build            # 必须无错（tsc + vite）
python tools/gen_tokens.py         # 设计令牌与 design.py 同步
```

## 4. 目录约定（目标形态）

```
kernel/            纯函数，无 I/O，唯一一份计算
garmin_cn/         现有业务层（I/O、连接器、旧 HTML 渲染）——迁移期继续存在
server/            网关：设备 API、网页、组、后台
web/               SPA（M2 起）：Android/iOS/浏览器共用
  src/api/         接口层（client / types / today 查询缓存）
  src/components/  导航与三个手写 SVG 图
  src/pages/       页面（M2 只有 today）
  src/design/      tokens.css（生成）+ app.css（布局）
  src/lib/         格式化（缺值一律画「—」）+ native.ts（宿主编译期注入的配置）
tools/             门禁与发布脚本
```
