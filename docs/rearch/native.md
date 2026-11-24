# 原生壳与 iOS：现在能做什么、卡在哪

对应 `docs/理想架构.md` §2（一个前端覆盖四端）。**这一份是判断与待办，不是
「已完成」的说明。**

## 1. 现状

| 端 | 状态 |
|---|---|
| 浏览器（网页版） | ✅ SPA 跑在 `/next`，服务端同源、Cookie 登录 |
| Android | ⚠️ App 里仍是旧 HTML 页面（`garmin_cn/serve.py` 本地服务）；SPA 还没打进 APK |
| iOS | ❌ 没有壳，也没有打包链路 |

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

## 4. 卡点（需要你决定）

1. **要不要为 SPA 重打 APK？** 这是路 A 的入场券。涉及 `android/`、要抬版本号，
   按项目规矩必须你点头。
2. **iOS 要做到什么程度？** 「能在 iPhone 上打开并看今日/历史」和「能同步、
   能进小组」是两件事：前者一个 WebView + 服务端地址就够（本质是网页版），
   后者需要把 Python 运行时搬过去。

我的建议：先做「iOS = 网页版 + 分享链接」这一档（零成本、立刻可用），把
「iOS 装 Python」留到真有 iOS 用户再说——现在连一个 iOS 设备都没有，做完也
没法验证。

## 5. 分享（M5 已完成的部分）

和原生壳无关，但同属 M5：活动图现在能变成一条链接。

- `POST /api/v1/share`（登录）收 PNG，发短链
- `GET /s/<token>` 公开页（不需要登录、`noindex`、90 天过期）
- `GET /s/<token>/card.png` 原样返回上传的图片

为什么图在客户端出、服务端只存：服务端零第三方依赖，把 HTML 变 PNG 要么装
无头 Chromium（几百 MB），要么装 cairo。而出图在客户端本来就已经做好了
（WebView 里的 html2canvas，App 和网页共用同一段代码），服务端只做最薄的
「收下、发短链」。详见 `docs/rearch/share.md`。
