# Rust 重构评估（2026-12-24）

问题：如果把 RunnerCoach 用 Rust 重写一遍，有哪些优势和问题？

全文数字均为本仓库实测（命令与口径见文末），估计值一律标「估」。

---

## 结论先说

1. **性能不是理由。** 实测首页 8 ms、看板 82 ms、榜单接口 10~20 ms；
   线上是单进程 `ThreadingHTTPServer` + SQLite，几十个用户，2 核 1.6G 余量很大。
   服务端换 Rust，用户感知不到任何变化。
2. **唯一能量化的大头在安卓端。** APK 24 MB 里约 22 MB 是 Chaquopy / CPython
   运行时，冷启动有 0.8~2 s 是解释器初始化（黑屏），还常驻一个解释器。
   Rust 走 JNI / UniFFI 换成本地 `.so`，包体、启动、内存三项都能实打实改善。
   这是全项目唯一「Rust 明显更好」的地方。
3. **但代价是结构性的，不是体力活的问题：**
   - 现在「改行为不下 APK」靠的是 Python 代码包（下发 `.py` 覆盖模块）。
     Rust 编译产物没法这么热更，改一行字都得重下 APK → 你 180 天 +22.6 万行的
     迭代节奏直接撞墙；
   - 「零第三方依赖」这条硬约定保不住：Rust 标准库没有 JSON / HTTP / TLS /
     SQLite / 正则 / 日期，一引就是 serde、rusqlite、rustls、tokio/axum…
     上百个传递依赖，等于把当初刻意避开的东西请回来；
   - 约 6 万行是 HTML / CSS / SVG 字符串拼装（54 个文件），这一半代码换 Rust
     开发更慢、收益为零——像素是 WebView / 浏览器画的，Rust 一行都不会变快；
   - 真正的债不是「语言旧」，是「同一件事写了两遍」（双 UI 栈、四套 handler、
     上帝模块、979 处 `except Exception`）。换语言不会自动消掉它们，全量重写
     只会把它们照抄成 Rust 版。
4. **建议：现在不做全量重写。** 若想要 Rust 的确定性收益，走两步：
   先花 1~2 天把 `kernel/`（2,010 行、83 条金标准）译成 Rust 试着量一量
   行数比、工时、测试通过率；只有「安卓启动 / 包体 / 内存」成为留存问题、
   或 iOS 原生提上日程，才升级到「安卓端去 Chaquopy」的中等重构，
   服务端继续 Python。

---

## 现状画像（实测）

| 项 | 数字 | 说明 |
|---|---|---|
| 生产 Python | **124k 行** | `garmin_cn` 103,086（不含 selftest）+ `server` 20,653（不含 test_*） |
| 内核 | 2,010 行 / 6 文件 | 纯函数、无 I/O、确定性，83 条金标准快照（`kernel/`） |
| 渲染层 | **约 58k 行 / 54 文件** | 含 `<div>` `<svg>` `<style>` 等标记的模块（ui / groupui / aiui / eventui / card / actcard / report / yearui…） |
| 非渲染层 | 约 65k 行 | 计算、同步、连接器、存储、HTTP 处理，渲染层之外的候选面 |
| 测试 | 14k 行 selftest | 3,563 条断言 + `test_groups` 324 + `test_web` 108 + `test_sync` 36 + `test_native` 24 + `test_bgsync` 20 + `test_spa_nav` 7 + 金标准 83 |
| Kotlin | 14,886 行 / 29 文件 | `MainActivity.kt` 7,032 行；Kotlin→Python 调用点 15 处（Chaquopy `Python.getInstance()`） |
| 第三方依赖 | **0** | Android 侧与服务端都是纯 stdlib（`build.gradle.kts` 写明「零第三方依赖」） |
| APK | 23.97 MB（v2.1.66-238） | Python/Chaquopy 相关条目约 22.1 MB（~92%）：`libpython3.13.so` 5.4 MB、`libcrypto_python.so` 4.5 MB、stdlib 4.3 MB、`app.imy` 2.5 MB、sqlite 1.2 MB、ssl 1.0 MB… |
| 性能实测 | 首页 8.0 ms / 看板 82 ms / 状态 4.2 ms | `docs/体验与性能评估-v0.6.2.md`；冷启动 0.8~2 s 来自 Chaquopy 初始化 |
| 部署 | 单进程 + systemd + Caddy，2 核 1.6G 阿里云 | `docs/架构评审.md`；几十个用户 |
| 迭代节奏 | 1,075 次提交（近 90 天），180 天 +225,995 / −37,434 行 | 1,024 / 1,075 为同一作者，其余 4 人零星 |
| 宽泛异常 | 979 处 `except Exception` | 11-24 评审时 539 处，仍在增长 |
| 双份维护标记 | 37 个文件含「两处 / 同时改 / 必须一致」 | 评审里 P1/P2 的化石 |

---

## 收益：分层看，Rust 到底买到了什么

| 层 | 行数量级 | Rust 收益 | 判断 |
|---|---|---|---|
| **内核 / 纯计算**（kernel、指标、评估、间歇、负荷、计划） | ~8k（kernel 2k + metrics/assess/trainload/similar/interval…） | 类型 + `Result` 强制处理错误 + 同份代码可给 Android/iOS/服务端；速度在当前数据量下**无感** | 收益是「质量与可移植」，不是性能；值得试点，不值得为它单开大工程 |
| **同步 / 连接器**（garmin / coros / huawei / mi / 高驰 / 华为健康，解析 + 增量落库） | ~25k | 解析性能与并发模型更好，但当前同步是串行 I/O、不是瓶颈；倒逼「静默失败」变显式 | 中性偏正，非决定性 |
| **服务端网关 / 存储**（server 20.7k，SQLite，SSE，组/赛事/远征） | ~21k | 去掉「每请求起 Python 子进程隔离 HOME」的权宜之计，常驻内存更低；axum + rusqlite 是 Rust 最成熟组合 | 几十用户下收益可忽略；属于「顺手迁移很机械」的一档 |
| **HTML / SVG 渲染**（ui、groupui、card、actcard、yearui、report…） | **~58k** | **零性能收益**（渲染引擎是 WebView / Chrome），Rust 写模板与字符串更啰嗦、迭代慢；类型检查那点好处 Python 加类型标注也能拿八成 | **不值得**。这是 Rust 的逆风区，不是优势区 |
| **影音**（motion / overlay / lottie / video / transcode + Kotlin MotionEncoder/Audio） | ~8k + 1.5k Kotlin | 真正干活的已经是 WebView canvas、MediaCodec、ffmpeg | **换不掉，也不该换** |
| **安卓宿主 / 运行时**（Kotlin 壳 + Chaquopy 内嵌 CPython） | Kotlin 14.9k + 22 MB 运行时 | 去 Chaquopy：包体、冷启动、常驻内存三项可量化改善；不用再维护 Kotlin↔Python 的字符串桥；`cargo-ndk` + UniFFI 已成熟 | **唯一明显划算的地方** |
| **前端 SPA / WebView** | JS/TS | 不在 Rust 射程内（除非 wasm，见路径 B） | 不动 |

### 安卓端能省的（估）

| 项 | 现在 | Rust 后（估） | 依据 |
|---|---|---|---|
| APK | 24 MB | **8~12 MB** | 去掉 22 MB Python 运行时，换成 3~6 MB 的 `.so`（含 rustls + SQLite + 业务核心） |
| 冷启动 | Chaquopy 初始化 0.8~2 s | 减掉解释器初始化，剩应用初始化 + WebView 首帧 | 体验评估实测项；具体省多少取决于首屏是否等核心数据 |
| 常驻内存 | 解释器 + 模块若干十 MB | 几 MB 级 | 无 GC / 无解释器；对低端机是实打实的 |
| 类型安全 | dict / JSON 到处传，schema 漂移靠 selftest 抓 | 结构体 + serde 编译期约束 | 需先把数据契约显式化——这一步在 Python 用 TypedDict 成本仅十分之一 |

---

## 问题：为什么现在不值

### 1. 交付机制会被打断（最硬的一条）

代码包（`garmin_cn/codepack.py`）的本质是「服务端下发 `.py`，挂到模块搜索路径前面」。
Rust 编译产物是 `.so`，**没法安全热更**：从可写目录加载原生库在 Android 上受限、
风险高、各厂 ROM 行为不一。结果是：

- 改一句文案、调一个阈值都要重下 24 MB APK 并重装——代码包存在的唯一理由就是避免这件事；
- 即使 SPA 化后前端 JS 可热更，**后端行为改动**（口径、同步、计算、分组）仍然回到 APK；
- 现在 `kernel/` 已有「只能发 APK」的先例，但它只有 2 千行、且是稳定算法；
  把 10 万行都变成「必须发 APK」，发布频率与风险都要重估。

### 2. 与「零第三方依赖」约定正面冲突

Rust 标准库只覆盖集合、字符串、线程、文件、基础同步。以下全部要引 crate：
JSON（serde）、SQLite（rusqlite）、TLS（rustls / native-tls）、HTTP 服务与客户端
（axum / hyper / ureq）、正则（regex）、时间（chrono / time）、压缩与 zip
（flate2 / zip）、加密（aes-gcm / ed25519-dalek）、HTML 转义、Unicode 分段……
一个 `axum + tokio + reqwest + rustls + rusqlite` 的依赖图就是 150~250 个传递 crate。
这不是「不能做」，而是要配套 `Cargo.lock` 锁定、`cargo audit`、离线 vendor、
升级审阅——正是当初选纯标准库想避开的供应链面。README 三条硬约定里的
「不引入第三方依赖」需要改写。

### 3. 渲染层是 Rust 的逆风区

54 个文件、约 5.8 万行在拼 HTML / CSS / SVG（`actcard.py` 单张图上千行 CSS/SVG、
`ui.py` 4,833 行、`groupui.py` 3,133 行、`lottie.py` 1,961 行…）。
Python 的三引号 + f-string 写模板是顺手的；Rust 的 `format!` + 大量 `{}` 转义 +
所有权规则让这类代码更长、更慢、更难改，而且**图形结果完全一样**——
浏览器和 WebView 渲染，与后端语言无关。统计上这是近一半代码。

### 4. 真正的债不是语言问题

11-24 评审已经定位：双 UI 栈、四套 HTTP handler、上帝模块（`MainActivity` 7k 行、
`appapi` 7.7k 行、`selftest` 14k 行）、37 个文件的双份标记、979 处宽泛异常、
没有 CI。方案 A（收敛：抽 httpkit、渲染复用、拆模块、补门禁）还没做完，
dev-rearch 的 M6 仍有 13 个页面在旧实现里。**此时全量换语言，等于在没合并的
重复实现之上再叠一次重写**——债会照抄，还要多维护一套「新旧并存」的垫片。

### 5. 测试即规格，也要一起搬

3,563 条 selftest 断言 + 各组测试 + 83 条金标准，是迁移的安全网，也是工作量。
难点不在「能跑」，在**逐字节一致**：HTML 属性顺序、浮点格式化
（`:.2f` 的舍入与负零）、排序稳定性、时间/时区、JSON 键序。每一条差异都要
差分测试跑出来再决定「改还是保留」。selftest 自身 1.4 万行也得重写或长期
双跑（Python 版当 oracle 是最稳的做法）。

### 6. 人与速度

1,075 次提交里 1,024 次是一个人。换语言后：读懂、评审、半夜排障的能力全部
要重建；构建从「秒级改动即生效」变成首次拉依赖分钟级、改结构体签名牵一发动全身。
2026 年 AI 辅助确实把大移植成本压下来了（GitHub Copilot 运行时 83 万行 Rust /
14.5 周，微软 DirectWriteCore 15.4 万行 / 2 人 / 6 个月），但那是成熟团队、
明确边界、完备测试、且愿意长期维护 Rust 的案例——本项目是单人维护，
「能读懂并敢改」比「移植得快」更要紧。

### 7. 并发与内存并不是当前的痛

服务端 `ThreadingHTTPServer` + SQLite 在几十用户下毫无压力；Rust 的 async 生态
（tokio 运行时、生命周期标注、`Send + Sync` 约束）对「单机小服务」纯属把复杂度
从一处挪到另一处——评审里已经写明「不为异步而 async」。

---

## 三条可选路径

### 路径 A：不动，继续 Python（推荐基线）

把 rearch 走完（M6 剩余 13 页搬进 SPA、httpkit 统一四套 handler、拆上帝模块、
补 CI）。届时项目变成「一份计算 + 一份 JSON 接口 + 一份 SPA（JS）」，
**迁移面自动缩到纯计算与接口层（约 3~4 万行）**，那时若还想换芯，
成本和风险都远低于现在。缺点：安卓侧继续扛 Chaquopy 的 22 MB 与冷启动。

### 路径 B：局部试点（成本 1~2 天，可选择性投入）

1. 把 `kernel/`（2,010 行）译成 Rust crate，过 83 条金标准 + 补几条边界；
2. 量三个数：**行数比**（预计 0.9~1.4×）、**工时**、**测试通过率**；
3. 再挑一个纯计算热点（如 `interval` / `assess` / 指标）用 PyO3（maturin）
   编成扩展给桌面与服务器用，安卓先不接。
4. 也可选 wasm 变体：内核编成 `wasm32`，SPA 与 WebView 直接调用——不碰 JNI，
   跨浏览器/Android/iOS，但 I/O 与本地 SQLite 仍需宿主桥接，适合 SPA 化完成后。

产出只有一个：**拿真实数据决定要不要走 C**，试错成本可弃。

### 路径 C：全量 Rust（只在触发条件下启动）

形态：Rust 核心库（去 Chaquopy，JNI / UniFFI 供 Kotlin 调）+ Kotlin 壳保留 +
JS SPA 保留 + 服务端换 axum + rusqlite（或沿用现有结构只换业务层）。

- 工作量：生产 Python 124k 行（tools 19k 不迁）。AI 辅助下现实预期：
  **4~8 周**出可跑骨架与内核/同步/接口通过，**3~6 个月**到可替换线上并过长尾
  渲染/格式化 bug 期（估计，非承诺）。
- 收益：APK 估 8~12 MB、去 Chaquopy 冷启动、常驻内存降一个量级、
  类型与错误处理编译期约束、服务端单二进制部署、为 iOS 原生核心留门。
- 代价：代码包热更报废、零依赖约定作废、5.8 万行模板改写变慢、
  测试与垫片双跑期、单人维护的新语言尾部风险。

**启动 C 的触发条件（满足任意两条）**

- 安卓冷启动 / 包体 / 内存成为留存或差评的主要来源（有数据支撑：启动耗时、
  卸载理由、低端机崩溃率）；
- 用户或并发增长 10 倍以上，2 核 1.6G 的余量吃紧（现在远没到）；
- iOS 原生（离线本地库，而非 PWA）进入排期，且有 Mac 可用；
- rearch 收尾后，纯计算 + 接口层收敛到 3~4 万行，且仍被要求更强的类型保障；
- Python 侧出现语言级硬伤（目前没有：纯 stdlib 全跑通、离线可用、零安装）。

---

## 一句话回答

Rust 对 RunnerCoach 的**唯一硬收益在「删掉安卓里的 CPython」**（包体 −12 MB 级、
冷启动 −1 s 级、内存一个量级），其余大半（渲染、影音、HTML 拼装）不在 Rust
射程内；而它要付出的**交付机制、零依赖约定、5.8 万行模板改写、测试全量迁移、
单人维护**是结构性代价。现在做全量重写不划算——先把架构收敛完，让迁移面自然
缩到 3~4 万行，再用 `kernel/` 试点拿数据说话。

---

## 附：口径与命令

- 生产 Python：`find garmin_cn -name "*.py" ! -name selftest.py` + `server/*.py ! -name test_*` 行数合计 123,739
- 渲染层：`grep -rlE "<div|<svg|<style|class=|style=|<!DOCTYPE|<html" --include="*.py" garmin_cn server` 排除 selftest，54 文件 58,440 行
- 非渲染层：上述两目录中其余文件，64,537 行
- 测试：`garmin_cn/selftest.py` 13,945 行，`assert|check(` 命中 3,563；其余各项见 `docs/rearch/plan.md` §3
- APK：`unzip -l dist/RunnerCoach-2.1.66-238-release.apk`，按条目名含 python/chaquopy 等汇总 22.1 MB / 总 23.97 MB
- 冷启动 0.8~2 s、页面 8 ms / 看板 82 ms：`docs/体验与性能评估-v0.6.2.md`
- 架构债（双 UI 栈 / 四套 handler / 上帝模块 / 37 处双份标记 / 无 CI）：`docs/架构评审.md`
- 迭代节奏：`git rev-list --count HEAD`、`git log --since='180 days ago' --numstat`、`git shortlog -sne`
- 外部对照：Momento QCon SF 2025（Kotlin→Rust 分阶段，编译时间投入 1 人日做 CI 缓存）、
  GitHub Copilot 运行时 832k 行 Rust / 14.5 周 / 约 12 万美元 token（2026，AI 辅助）、
  微软 DirectWriteCore 154k 行 Rust / 2 人 / 6 个月（RustConf 2025）、
  cargo-ndk 4.1.2（Rust 安卓交叉编译）、Android 官方 Rust-Java JNI 互操作文档
