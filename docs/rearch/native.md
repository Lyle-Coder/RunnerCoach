# 原生壳与 iOS：现在能做什么、卡在哪

对应 `docs/理想架构.md` §2（一个前端覆盖四端）。Android 这一半**已经做完了**
（2026-11-24，未发布）；iOS 按「网页版 + 分享链接」定档。

## 1. 现状

| 端 | 状态 |
|---|---|
| 浏览器（网页版） | ✅ SPA 跑在 `/next`，服务端同源、Cookie 登录 |
| Android | ✅ SPA 打进 APK，由 App 自带本地服务托管（`/next` + `/api/v1/*`）；默认首页仍是旧页面，「我的 → 试用新版界面」进 |
| iOS | ◻ 不做原生壳：用 Safari 打开网页版，活动图用分享链接（见 §6） |

## 2. 两条路，选一条

### 路 A：SPA 放进 App 自带的本地服务（推荐）

Android 现在就是「Chaquopy + `garmin_cn/serve.py` 起一个 127.0.0.1 服务」，
WebView 打开 `http://127.0.0.1:PORT/`。把 SPA 产物放进同一个静态目录，
`serve.py` 加两条路由即可：

- `GET /next*` → `garmin_cn/web/spa/`（静态 + history 回退）
- `GET /api/v1/{today,sync,groups}` → 直接调本机数据（不需要 Cookie，本机服务信任本机）

好处：**完全离线**、和现在的登录/同步/小组是同一套代码、不用处理跨源。
代价：APK 体积 +260 KB（gzip 后 80 KB 的 JS），且**必须重打 APK**
（代码包只打 `*.py`，静态资源进不去）。iOS 要复刻这条路，得先有 Python 运行时
（Briefcase / Kivy-iOS 都可以，但这是一次独立的技术验证）。

### 路 B：Capacitor 壳 + 远程接口

Capacitor 把 SPA 打进 `capacitor://localhost`，接口指回服务器
（`VITE_API_BASE=https://…`）。看起来最省事，但有三个真问题：

1. **Cookie 不通**：会话 Cookie 是 `SameSite=Lax; HttpOnly`，跨源不发送。
   要改 Bearer 令牌，而服务端的设备接口 `/v1` 本来就有 Bearer——等于把 SPA
   接到设备接口上，那套接口的语义是「App 自己算、只上行」，和 SPA 的
   「服务端算、只下行」正好相反。
2. **离线没了**：所有数据要联网取，M3 做的本地优先在这条路上白做。
3. **两套鉴权**：网页用 Cookie、壳用 Token，多一条要维护的分支。

**结论：路 A。** 路 B 只有在「不想发 APK、只想有个能装的壳」时才值得，而那
恰好是本项目最不需要的形态（用户都是安卓内测，安装包本来就在发）。

## 3. 已经做了的一步

`web/src/api/client.ts` 支持 `VITE_API_BASE`（默认空 = 同源）。这样路 A 之外
的实验不用改代码就能试，但也把限制写在了注释里：**前缀不解决 Cookie**。

## 4. 落地（Android，已完成）

决定：走**路 A**。实现只有三块，都不改协议：

1. **静态托管一处实现**：`garmin_cn/spaserve.py`（白名单取文件、history 回退、
   目录穿越校验）。云端 `server/spa.py` 与 App `garmin_cn/serve.py::_spa()` 都调它，
   只是根目录不同（`server/web/spa` / `garmin_cn/spaweb`）。
2. **接口复用**：`garmin_cn/native.py` 提供 `/api/v1/{today,sync,me}`，数据来自本机。
   同步协议**没有第二份**——`garmin_cn/syncapi.py` 就是云端那份
   （`server/api/sync.py` 只剩转发），所以 App 的笔记/计划覆盖写的就是本机
   `coach_notes` 与 `plan_overrides.json`。
3. **产物随包**：`android/sync_python.{sh,bat}` 把 `server/web/spa` 拷成
   `garmin_cn/spaweb`，一起编译进 `assets/chaquopy/app.imy`。没构建会打一行警告。

几个只有装进 App 才需要处理的细节：

- **同源页面不知道自己是 App**：`serve.py` 往 `index.html` 里插一段
  `window.RC_NATIVE`，前端据此把底部导航的教练/小组/我的指向 `/ai`、`/groups`、
  `/me`（云端是 `/app/ai`、`/w`、`/app/me`）。
- **状态条不能说「已同步」**：App 里那台「服务器」就在手机里，没有云端参与，
  所以 `/api/v1/sync` 回 `native: true`，界面写「本机数据 · 15:57」。
- **小组仍是旧页面**：组数据要云端那份共享状态，本机的 `/api/v1/groups` 明确回
  501（带一句「原生版的小组在旧页面」），而不是假装成功给个空榜单。
- **401 不跳登录页**：App 里没有登录页，跳过去只会 404。

**没发布的验证做到了哪一步**：构建通过（APK 23.0 MB，+0.13 MB）、
`app.imy` 里能看到 `garmin_cn/spaweb/index.html` 与两个 assets、
`garmin_cn/native.pyc`；同一套 `_Handler` 在桌面上用真实数据跑过
`/next`、`/api/v1/today`、`/api/v1/sync`（含写入笔记落库）。
**没有在真机上验证**（手上没有设备），第一次装包时要看的就是「我的 → 试用新版界面」
能否打开——打不开会显示「找的是：<路径>」，那一行就是诊断信息。

## 5. iOS：定档「网页版 + 分享链接」

不装原生壳：iPhone 上用 Safari 打开网页版（`/next` 是响应式的），活动图用
`/s/<token>` 分享链接看。理由：现在没有一台 iOS 设备可验证，而「iOS 装 Python
运行时」是一次独立的技术验证（Briefcase / Kivy-iOS 各自都有坑），做完也无法
确认可用。真有 iOS 用户、并且反馈「必须装个 App」时再评估。

## 6. 卡点（已解决的那部分留档）

原来的两个卡点都清了：重打 APK 已做（未发布）、iOS 定档不需要壳。
剩下的是**发版**：`versionName/versionCode` 现在仍是 `2.0.3 / 171`（与线上一致，
这样能覆盖安装），正式发布前要抬版本号——这一项按项目规矩等你定。

## 7. 分享（M5 已完成的部分）

和原生壳无关，但同属 M5：活动图现在能变成一条链接。

- `POST /api/v1/share`（登录）收 PNG，发短链
- `GET /s/<token>` 公开页（不需要登录、`noindex`、90 天过期）
- `GET /s/<token>/card.png` 原样返回上传的图片

为什么图在客户端出、服务端只存：服务端零第三方依赖，把 HTML 变 PNG 要么装
无头 Chromium（几百 MB），要么装 cairo。而出图在客户端本来就已经做好了
（WebView 里的 html2canvas，App 和网页共用同一段代码），服务端只做最薄的
「收下、发短链」。详见 `docs/rearch/share.md`。
