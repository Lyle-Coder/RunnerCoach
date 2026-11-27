# 新版接口与 SPA（M2）

对应 `docs/理想架构.md`、`docs/rearch/plan.md`。这一份只写**契约**：前端和后端
各自要满足什么，改的时候要动哪几处。

## 1. 路径

| 路径 | 谁提供 | 说明 |
|---|---|---|
| `/next`、`/next/*` | `server/spa.py` | SPA 静态产物；未知路径回 `index.html`（前端路由接管） |
| `/api/v1/*` | `server/api/` | 只读 JSON；Cookie 鉴权，未登录 401 |
| `/app/*`、`/w/*`、`/v1/*` | 原路径 | **一直保留**。灰度失败就把开关关掉，用户回到旧页面 |

灰度开关：`RC_SPA=1`（服务端环境变量）让 `/app` 303 到 `/next`；
单个用户可以用 `?spa=1` / `?spa=0` 自己进退。「我的」页有入口。

## 2. 接口

### `GET /api/v1/me`

```json
{"ok": true, "user": {"id": 7, "nickname": "阿狗", "phone": "138****0000"}}
```

### `GET /api/v1/today[?date=YYYY-MM-DD]`

```json
{
  "ok": true,
  "date": "2026-11-24",          // 页面日期（日历今天）
  "data_date": "2026-11-22",     // 真实数据日
  "stale_days": 2,
  "readiness": {"score": 78, "level": "ok", "verdict": "可以练，别加量",
                "delta": -3, "delta_text": "比近 28 天基准低 3",
                "para": "恢复度 78，比近 28 天基准低 3。",
                "parts": [{"name": "睡眠", "score": 72, "detail": "睡眠评分 72"}]},
  "load":      {"acute_7d": 812, "ctl": 96.6, "tsb": -34.0, "acwr": 1.34,
                "acwr_state": "负荷偏快", "label": "统一心率 TRIMP",
                "dates": ["…"], "ctl_series": [ … ], "atl_series": [ … ]},
  "sleep":     {"total_h": 6.68, "score": 72, "estimated": false, "debt_h": 6.2,
                "deep_min": 75, "rem_min": 58, "light_min": 268,
                "start": "2026-11-22 09:26", "end": "2026-11-22 16:40"},
  "body":      {"weight": 66.15, "date": "2026-11-11", "body_fat": 15.9,
                "muscle": 52.7, "bmi": 20.6, "avg7": 66.58, "delta_w": 0.86,
                "stale_days": 11, "series": [{"date": "…", "kg": 66.15}]},
  "vitals":    {"hrv": 73, "hrv_base": 72, "rhr": 53, "rhr_base": 51,
                "rhr_src": "garmin",
                "week": {"hrv": {"now": 79.6, "prev": 72.4, "delta": 7.1}},
                "spark": {"hrv": [ … ], "rhr": [ … ], "sleep_h": [ … ]}},
  "plan":      {"available": true, "source": "garmin",
                "today": {"date": "2026-11-24", "items": [
                   {"name": "W4 周二 2×10min@T", "km": 8, "minutes": null,
                    "sport": "跑步"}]},
                "week": [{"date": "2026-11-24", "dow": "周二", "rest": false,
                          "done": false, "missed": false, "trained": false,
                          "km": 8, "count": 1}]},
  "advice":    ["课表已完成 · 放松恢复", "优先补觉"],
  "flags":     [{"level": "warn", "text": "近 7 天睡眠缺口 6.2 小时，优先补觉"}],
  "recent":    [{"aid": "664867544", "date": "2026-11-22", "type": "running",
                "name": "西安市 - W3 周日 6km@E", "km": 6.01, "dur_s": 1902,
                "pace_s": 317, "hr": 150, "load": 76}],
  // 首屏「最近活动」的一周汇总：终点是 data_date（不是今天），km 按天对齐 dates
  "week_act":  {"dates": ["2026-11-16", "…", "2026-11-22"],
                "km": [3.02, 9.88, 11.01, 8.81, 9.27, 20.13, 6.01],
                "count": 10, "dur_s": 49186, "ascent": 1636},
  "nutrition": {"ok": true, "target_kcal": 2453, "protein_g": 132,
                "intake": {"kcal": 0, "protein_g": 0, "carb_g": 0, "fat_g": 0}},
  "meta": {"stats_days": 30, "total_days": 300, "elapsed_ms": 380}
}
```

## 3. 写接口

只有两条，都走 POST（都在 `server/api/__init__.py::handle_post` 与
`garmin_cn/serve.py::_native_post` 各接一次，实现共用 `garmin_cn` 里那份）：

| 路径 | 干什么 | 落盘 |
|---|---|---|
| `POST /api/v1/sync` | 推笔记 / 计划覆盖（OCC） | 是 |
| `POST /api/v1/plan/check` | 校验一天的课，**不写** | 否 |
| `POST /api/v1/sports` | 保存运动设置（心率 / FTP / 骑行模板） | 是 |
| `POST /api/v1/files/delete` | 删产物文件（只在本机） | 是 |
| `POST /api/v1/training/{preview,submit,check,recheck,auth}` | 高驰课表导入（只在本机） | 是（写高驰账号） |

### `POST /api/v1/plan/check`

```json
// 请求
{"date": "2026-11-24", "rest": false, "note": "腿紧",
 "items": [{"name": "间歇", "kind": "interval", "km": 8, "minutes": 50}]}
// 通过：200
{"ok": true, "day": {"date": "2026-11-24", "rest": false, "note": "腿紧",
                     "items": [{"name": "间歇", "kind": "interval", "km": 8.0,
                                "minutes": 50, "detail": "", "sport": "跑步",
                                "sport_key": "running", "note": "", "steps": []}]}}
// 不通过：400，error 就是要显示给用户的那句话
{"ok": false, "error": "单次里程 101 km 超过上限 100"}
```

为什么要有这条：编辑页需要「边填边知道哪里不对」，但**规则只能有一份**
（`planedit.clean_day`）。把「单次上限 100km、一天最多 5 节」抄到 TS 里，过
几个月必然和 Python 说的不是一回事，而用户看到的是「网页说能存，存了又报错」。
前端因此不写任何数值上限，失败文案原样显示。

### 计划课次过 wire 的字段

`POST /api/v1/sync` 的计划 op 里，`items` 按 `planedit.ITEM_KEYS` 全字段往返：
`name / detail / sport / sport_key / kind / km / minutes / note / steps`。

**少发一个字段等于用户改一次就丢一次数据**：早先只发 `name/km/minutes`，
客户端把 items 原样发回来时 `clean_item` 收不到 `kind`，于是「间歇」被静默改成
「轻松跑」，`detail`（比如 10×400m）也一起没了。`server/test_sync.py` 第 11 节
守着这条往返。

### `GET /api/v1/event`、`POST /api/v1/event/{goal,status}`

```json
// GET ?slug=qinling-43k-2026 —— 只读本机 data/events/<slug>/
{"ok": true, "today": "2026-11-25",
 "events": [{"slug": "…", "name": "…", "short": "秦岭 43K", "date": "2026-11-29",
             "days": 4, "status": "confirmed", "status_cn": "已中签"}],
 "slug": "…", "event": {"name": "…", "date": "…", "start_time": "08:00",
   "distance_km": 43.0, "ascent_m": 1500, "duration_h": null,
   "goal_s": 19800, "goal_text": "5:30:00", "has_course": true, "cps": 8,
   "cutoffs": 0, "gear_done": 0, "gear_total": 9},
 "rows": [{"idx": 1, "name": "补给 10 km", "km": 10.0, "cutoff": "",
           "arrive": "11-29 09:16", "margin_s": null, "margin_text": "—",
           "level": "none", "dropbag": false}],
 "fuel": {"totals": {"hours": 5.5, "carb_g": 413, "fluid_l": 2.8, "gels": 9},
          "rows": [{"idx": 1, "carb_g": 94, "carry_g": 47, "fluid_ml": 400, …}],
          "cfg": {"carb_g_h": 75, "fluid_ml_h": 500, "carry_ml": 1200}},
 "goal_range": {"lo_h": 1.9, "hi_h": 21.5}}

 "trips": [{"at": "2026-11-27T08:30", "label": "航班 CZ3xxx", "kind": "flight",
            "days": 2, "place": "西安", "manual": true, "booked": true}],
 "bookings": [{"kind": "flight", "label": "订机票", "due": "2026-09-30", "days": -56,
               "lead": 60, "booked": false, "auto": false, "overdue": true}],
 "gear": {"items": [{"idx": 0, "done": false, "text": "号码布 + 计时芯片"}],
          "done": 0, "total": 9},
 "docs": {"items": [{"title": "…", "kind_cn": "规则 / 关门 / 罚则", "body": "…"}],
          "files": [{"name": "course.pdf", "ext": "pdf", "size_text": "1.2 MB",
                     "url": "/event-file/<slug>/course.pdf"}]}}

// POST goal {"slug": "…", "goal_h": 5.5} → {"ok": true, "data": {"goal_text": "5:30:00"}}
// POST status {"slug": "…", "status": "confirmed"} → 已中签
// POST gear {"slug": "…", "idx": 0, "done": true} → {"done": 1, "total": 9}
// POST booking {"slug": "…", "kind": "flight", "done": true} → 已订
// POST doc {"slug": "…", "act": "add|edit|del", "kind": "rule", "title": "…",
//           "body": "…", "url": "…", "idx": 3} → 最新的 docs 载荷
// POST file {"slug": "…", "act": "del|rename", "name": "course.pdf", "new_name": "…"}
// POST attach {"slug": "…", "name": "规程.pdf", "data": "<base64>"}
//            → {"file": {"name": "规程.pdf", "size_text": "1.2 MB"}, "docs": {…}}
```

第二步（准备）的四块也在这一个 GET 里：行程、预订提醒、强制装备、赛事资料。
理由和余量一样：`trips()` / `bookings()` / `gear_progress()` / `docs()` 本来就是
一套逻辑（资料正文会被 `trips()` 反过来识别成行程），拆成四个接口只会让
「填了行程 → 提醒自动消失」这种联动在页面上断掉。

**勾选后必须重读整页**：合计（`gear.done/total`）、待订数、缺失项都在服务端算，
前端自己「减一」就会出现「页面 8/9、磁盘 7/9」。

### 资料与附件（第三步）

`docs.items` 里每条都带 **`idx`**——它在 `docs.json` 里的原始位置。删/改必须用它，
不能按「列表第几个」：没有 `title` 的坏条目会被跳过，`notes.md` 是追加进来的，
自己数出来的序号一会儿就和磁盘对不上，删错一条的代价是用户写的规程没了。
`locked: true` 的那条（notes.md）没有 `idx`，页面上不出现删除按钮。

附件上传走 base64（`POST /api/v1/event/attach`），上限 **20 MB**，请求体上限单独
放宽到 40 MB（base64 约 1.33 倍）。文件名清洗只有一处：`event.save_attachment`
（只留 basename、只允许白名单扩展名、重名加序号）——旧表单页与 SPA 都调它，
两份清洗逻辑迟早有一份忘了挡 `..`。

**余量与补给都在服务端算**（`event.plan_and_margin` / `fuel_plan`），页面只排版。
这不是偷懒：同一套算法还给 CLI（`run.bat event`）和教练上下文用，页面再算一遍
就会出现「App 说要 5:30，命令行说要 5:40」。

`cutoffs` 与 `cps` 是分开的：有 CP 表不等于有关门时间。两者都缺时页面要说不同
的话——「没有检查点表」和「有表但没填关门」是两件事。

`_cutoff_dt` 对非法格式返回 `None`（不是抛异常）：手改过的 `course.json` 写成
`"8:30"`、`"2026-12-20T08:30"` 都见过，一行写坏不该让整张表打不开。

只搬了「看」这一层。轨迹地图、赛事资料、GPX 导入、检查点表 OCR、附件上传仍在
旧页（`/event?slug=…&legacy=1`）；`?new=1` 新建流程也留在旧页（表单 + 上传）。
云端 501（赛事档案在本机 `data/events/`）。

### `GET /api/v1/account`、`POST /api/v1/account/{send,login,nickname,logout,delete}`

```json
// GET 200 —— 只读本机配置（外加一次 /v1/me 拿昵称）
{"ok": true, "logged_in": true, "label": "a@b.c", "hint": "tok-…30 位",
 "nickname": "小飞", "profile_error": "", "base": "https://…", "configured": true,
 "note": "令牌只存在这台手机里…"}

// POST send {"account": "a@b.c"} → {"ok": true, "data": {"dev_code": "123456",
//   "channel": "sms", "notice": "…"}}   ← 内测渠道会回显验证码
// POST login {"account": "…", "code": "…", "nickname": "…"} → {"ok": true, "data": {"label": "…"}}
// POST delete {"confirm": "1"} —— 没带 confirm 一律 400
```

**不返回令牌本身**，只给 `hint`（前四位 + 长度）。这是故意的：前端没有任何一处
需要它，而一个能被 JS 读到的令牌就是一次 XSS 的全部收获。

五条动作都会改这台机器上的账号状态（含注销，不可恢复），所以和小组同一条闸门：
**只许本机**。云端 501 并指向 `/app/account`（那边用会话 Cookie，是另一套）。

登录是两步：`send` 发码 → `login` 填码。`nickname` 只在服务端判定为**新账号**
时生效——登录接口分不清「他想改名」和「他随手填了一下」，改名走 `nickname`。

### `GET /api/v1/posture`、`POST /api/v1/posture/{assess,clear}`

```json
// GET 200 —— 只读本地（动作表是常量，判读记录在 posture.json）
{"ok": true, "moves": [{"id": "ohs_front", "name": "过头深蹲 · 正面",
  "group": "lower", "brief": "蹲到大腿水平，看膝盖有没有往里塌",
  "how": "…", "shot": "…",
  "checks": [{"id": "knee_valgus", "label": "膝内扣", "see": "…",
              "levels": {"ok": "膝盖在脚尖外侧或正上方",
                         "mild": "膝盖略向内，但仍在脚尖以内",
                         "clear": "膝盖明显越过脚的内侧边"}}]}],
 "groups": [{"id": "lower", "label": "下肢对齐"}],
 "current": [{"move": "ohs_front", "checks": {"knee_valgus": {"state": "clear",
   "evidence": "…"}}, "coverage": "3/4", "brief": {"text": "膝内扣明显", "level": "clear"}}],
 "plan": {"weak": [], "moves": [], "weeks": [], "unclear": 1, "empty": false},
 "trend": [], "history": [], "enabled": true, "configured": false}

// POST assess {"move": "plank", "image": "<base64>", "mime": "image/jpeg"}
// 200 {"ok": true, "data": {"result": {…}, "brief": {"text": "…", "level": "mild"}}}
// 400 {"ok": false, "error": "照片太大了（超过 6 MB），换一张或先裁剪"}
```

**判读为什么要三层降级**（`posture.assess`）：一次请求里模型要「看图 + 组织
JSON」，上游偶发只回半截或干脆回一段中文说明。第一版硬要 JSON，于是失败率很高，
用户看到的是「没有结果」或者「全是看不清」。现在：

1. `json_mode` + 完整判据 → 拿 JSON；
2. 同提示、不带 `json_mode` → 有的服务在多模态 + json_object 一起用时会回空；
3. 最短信提示，只要 `id=状态` 一行一项 → `_parse_lines` 抠。

任何一层拿到至少一项非 unclear 就返回，`via` 记着是哪一层成功的。三层都失败才
报错，错误里写清楚「换图 / 换模型 / 稍后再试」。

**判据只有一份**：`posture.CHECKS[..]["levels"]`（ok/mild/clear 三句话）既进提示
词，也会随接口下发。`brief()`（一句话结论 + 色档）也是只有一份——旧页、历史、
SPA 三处共用。

**照片在客户端压到 1280px**（`web/src/api/posture.compress`，canvas → JPEG 0.82）：
原图 base64 接近 10 MB，上游经常直接超时。服务端上限 6 MB，超过就明确说，不硬发。

**只在本机**：照片会发给用户自己配的模型服务商，结果存在那台手机的本机文件里。
云端 501 并指向「App 里打开 教练 → 力量」。

### `GET /api/v1/ai`、`POST /api/v1/ai/{advice,activity,meal}`

```json
// GET 200 —— 只读本地，毫秒级
{"ok": true, "enabled": true, "configured": false, "model": "deepseek-chat",
 "host": "api.deepseek.com", "simple": false, "today": "2026-11-24",
 "meal": {"ok": true, "has": false, "kcal": 0, "protein_g": 0, "items": []},
 "quick": [{"name": "米饭 一碗", "kcal": 230, "protein_g": 4.3}]}

// POST meal {"name": "两个鸡蛋", "kcal": 156} → 200 {"ok": true, "meal": {…}}
// POST advice {"force": false} → 200 {"ok": true, "data": {<aicoach 原样>}}
```

| 动作 | 干什么 | 会不会等模型 |
|---|---|---|
| `meal` | 手记一条（名称 + 热量已知） | **不会**，直接落盘 |
| `advice` | 今日建议 | 会（几秒，有缓存） |
| `activity` | 最近一次训练解读 | 会 |

这一页的重排就是为了把「等」关在自己那一块：旧 `/ai` 是整页骨架屏，先 await 建议
才拼 DOM，连「今天吃了什么」都在里面。现在首屏先到本地数据（开关/快捷食物/今日
合计），建议单独一条接口、单独一块 skeleton、单独的重试。

`advice` / `activity` 也是**两层返回**（外层 ok＝请求跑通，内层 data＝模型结果，
带 `kind`：off/config/auth/quota/rate/net/data/upstream…）——失败要能分「去设置」
还是「重试」。

快捷食物在 `nutrition.QUICK`（常见份量的粗略中位数），页面不抄热量。

### `GET /api/v1/ai/weight`、`POST /api/v1/ai/weight`

```json
// GET ?days=60 —— 只读本地，几十毫秒
{"ok": true, "date": "2026-11-24", "days": 47,
 "points": [{"date": "2026-09-25", "weight": 65.2}],
 "fat_points": [{"date": "2026-10-01", "fat": 16.1}],
 "delta_total": 1.0, "delta_per_week": 0.15,
 "latest": {"date": "2026-11-11", "weight": 66.2},
 "first": {"date": "2026-09-25", "weight": 65.2},
 "stale_days": 13,
 "target": {"target_kcal": 2359, "protein_g": 119, "carb_g": 340, "fat_g": 58,
            "goal_label": "减脂"}}

// POST {"days": 60, "force": false} → {"ok": true, "data": {<aicoach 原样>}}
```

序列与速率由 `aicoach.weight_series()` 算（纯本地），**复盘 `weight_review` 复用
同一份**——两边各算一遍的话，早晚出现「图上是这条线、文字说的是另一条」。

`stale_days > 0` 时页面必须写「已 N 天没称」：秤不一定会每天同步，把 11-11 的
体重说成「现在 66.2」是这类页面最常见的谎。

`_res` / `_nutrition` 是给复盘复用的中间结果，接口层剥掉（带下划线的字段不对外）。

### `GET /api/v1/ai/chat`、`POST /api/v1/ai/{chat,chat_clear}`

```json
// GET ?offset=0&limit=80
{"ok": true, "messages": [{"role": "user", "content": "今天该练什么", "ts": "…"}],
 "digest": {"text": "…", "upto": 12}, "total": 30, "offset": 10,
 "has_more": true, "hints": ["今天的心率区间怎么控制？", "…"]}

// POST chat {"text": "这周跑量快吗"} → {"ok": true, "data": {"reply": "…", "archived": false}}
// POST chat_clear → {"ok": true}
```

三条沿用旧页的约定：

1. **只发这一句**：整段历史在服务端（`data/ai_chat.json`），前端不回传 messages——
   回传会让上下文和摘要各算一遍。
2. **失败把那句撤回去**：模型没答上时不留孤立提问。
3. **归档部分只留一行提示**：原文还在服务端，气泡里不堆 30 条。

引导问题（`hints`）也在服务端（`native.CHAT_HINTS`）：它和教练的提示词是一套
话术，两边各写一份早晚会出现「页面问的问题教练答不上」。

### `GET /api/v1/training`、`POST /api/v1/training/{action}`

```json
// GET 200
{"ok": true, "authorized": false, "running": false, "error": "", "region": "国内",
 "can_refresh": false, "today": "2026-11-24", "max_date": "2027-02-22",
 "recent": [{"import_key": "…", "name": "W4 周二 3×10min@T", "date": "2026-11-25",
             "state": "verified", "state_text": "已核验"}]}

// POST preview → data
{"ok": true, "data": {"preview_id": "…", "date": "2026-11-25", "warnings": [],
 "courses": [{"name": "W4 周二 3×10min@T", "description": "…",
   "steps": [{"kind": "step", "label": "热身 · 15 分钟", "value": "110–150 bpm"},
             {"kind": "group", "label": "重复 3 组",
              "children": [{"kind": "step", "label": "训练 · 10 分钟",
                            "value": "4:10–4:25 /km"}]}]}]}}
```

**两层返回**：外层 `ok` 是「这次请求跑通了没有」，内层 `data` 是操作结果（可能
仍是失败的，比如「结果待核对」）。`api/client` 见到 `ok:false` 会直接抛，业务
状态混在外层的话页面就拿不到 `uncertain` 与逐条明细。

五个动作：`preview`（只生成，不碰高驰）、`submit`（真正写高驰账号）、`check`
（只读核对）、`recheck`（按 import_key 核对历史记录）、`auth`（桌面/浏览器授权）。

三条硬约束：

1. **只在本机**：导入会用本机存的高驰凭据往用户账号写课程，局域网访客即便拿到
   访问码也一律 403。
2. **课次文案只有一份**：`trainingui.step_rows()` 算「训练 · 0.8 km」「3:55–4:00
   /km」，旧页与 SPA 都从它渲染，页面不拼单位。
3. **云端 501**：服务器上没有高驰凭据，说清楚而不是假装成功。

### `GET /api/v1/privacy`

```json
{"ok": true, "title": "隐私说明", "lede": "…", "chip": "本地优先",
 "sections": [{"title": "收集哪些数据", "text": "**不收集。**…\n…"}]}
```

正文**只有一份**：`garmin_cn/privacytext.py`。旧页 `/privacy` 与 SPA 的
`/next/privacy` 都从这里渲染（`**粗体**` + 换行，两边各十行解析，不引 Markdown
库）。这是对外承诺，多一份抄写就多一份「两个说法」的风险。

这个接口在云端**直接读模块**，不起子进程：`privacytext` 是纯常量，不读
HOME/DB，和 `appapi` 不是一类东西。

### `GET /api/v1/files`、`POST /api/v1/files/delete`

```json
// GET 200（只在本机服务里有；云端 501）
{"ok": true, "items": [{"name": "card-2026-11-24.png", "title": "每日看板 2026-11-24",
  "group": "图", "kind": "图片", "size": 47104, "size_text": "46 KB",
  "mtime": 1795515870, "at": "11-24 14:57"}]}

// POST {"names": ["card-2026-11-24.png"]}
// 200 {"ok": true, "removed": ["card-2026-11-24.png"], "skipped": [], "freed": 47104}
```

列什么、怎么起标题、删哪些（`..`、子目录、`_` 开头的内部产物一律跳过）全在
`garmin_cn/outfiles.py` 一处——旧 `/files` 页、`/__files/delete`、SPA 三个入口
共用；列表和删除用的是同一个 `_visible()` 判断，不会出现「列得出来删不掉」。

**云端不提供**：产物只存在于那台手机的 `output/` 里，网页版回 501 并给出路，
而不是回空列表让人以为文件丢了。

### `GET/POST /api/v1/sports`

```json
// GET 200（形状由 garmin_cn/sports.settings_payload() 决定）
{"ok": true, "values": {"preferred_sport": "run", "run_max_hr": 190,
  "run_lthr": 175, "run_hr_zone_names": "", "bike_max_hr": 185,
  "bike_lthr": 168, "bike_ftp_w": 250, "bike_workout": "endurance",
  "bike_hr_zone_names": "", "note": "…说明文案…",
  "zone_hint": "热身,轻松,有氧,阈值,极限",
  "workouts": [{"key": "endurance", "label": "有氧耐力骑行"}, …]}}

// POST 请求体就是 {"values": <上面那份去掉 note/zone_hint/workouts>}
// 不通过：400 {"ok": false, "error": "阈值心率必须小于最大心率"}
```

键是**扁平的**（`run_max_hr` 而不是 `{"run": {"max_hr": …}}`）：网页表单本来就是
扁平的，中间多一层就多一层翻译，对不上就是「填了不生效」。校验全在
`garmin_cn/sports.save_settings`（上下限、阈值必须小于最大心率、区间名要五个），
旧表单页 `/__sports`、App 的 `/api/v1/sports`、云端的 `sports_save` 走的都是它。
`save_settings` 收到一个「一个已知字段都没有」的对象会直接报错——那是包错层的
形状，旧逻辑会把它一路写成 `null`，用户的 FTP 就没了。

## 4. 三条硬规矩

1. **数字只有一处算**。DTO 由 `garmin_cn/todayapi.py::build` 组装，它调
   `metrics.derive`。`server/api` 只做鉴权、子进程、缓存、序列化——
   不许在那里 import `metrics`，selftest 有断言拦着。
1.1 **`week_act` 的终点是 `data_date`**：旧首页那排柱子画的是「数据最后
   一天往前的 7 天」，按今天画会在没同步的日子里多出空柱，看着像这几天没练。

2. **文案只有一处写**。结论 / 相对基线 / 今日建议都在 `todayapi`，
   `ui.py` 里那三个函数和首页那段是转发调用。改文案只改 `todayapi`。
3. **数字缺失给 `null`，不给 0**。前端画「—」。0 会被当成真实值读走。

## 5. 改一处要动的四处

加字段（以「睡眠分期」为例）：

1. `garmin_cn/todayapi.py::build` 里加字段（顺便保证 JSON 安全：
   `_num` / `_int` / `_text`）
2. `web/src/api/types.ts` 加同名同类型的字段
3. `server/test_web.py` 的「接口有 X」列表加上字段名
4. 本文档 §2 的示例补一行

改字段名等于改协议：**旧字段保留一个版本**，前端跟着改完再删，否则
灰度期间老包会白屏。

## 6. 缓存与性能

- 每个用户 `today` 缓存 45 秒（`server/api/__init__.py::_TTL`），
  同步完成 / 改数据时调 `api.invalidate(uid)`。
- 每次未命中都起一个短命子进程（约 250~400ms）：因为 `garmin_cn.appapi`
  的 `HOME`/`DB` 是模块级常量，一个进程只能服务一个用户——和
  `web_render.py` 同一个理由，不是性能设计，是隔离设计。
- 首屏不等数据：SPA 先渲染骨架（本地实测 40ms 出结构），JSON 回来再填。
- 前端资产：`index-*.js` 约 237KB / gzip 75KB，CSS 8KB / gzip 2.5KB。
  不拆包（弱网下多一次往返更慢）。

## 7. 构建与部署

```bash
cd web && npm install && npm run build     # → server/web/spa/
python tools/gen_tokens.py                 # 校验设计令牌同步（门禁）
```

产物**不入库**。部署：

```bash
cd web && npm run build && cd ..
scp -r server/web/spa admin@39.106.174.153:/tmp/spa
ssh … 'sudo rm -rf /opt/runnercoach/web/spa && sudo mv /tmp/spa /opt/runnercoach/web/spa
       && sudo chown -R runnercoach:runnercoach /opt/runnercoach/web'
```

服务端模块（`server/api/`、`api_worker.py`、`spa.py`）必须同时 scp 并
`sudo install`，漏了就是 ImportError。
