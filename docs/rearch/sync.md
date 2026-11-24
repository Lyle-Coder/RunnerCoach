# 同步层（M3）：本地优先

对应 `docs/理想架构.md` §3、`docs/rearch/plan.md` M3。这份写**协议与边界**：
断网时哪些能用、冲突怎么判、以后换 SQLite 要改哪里。

## 1. 一句话

页面只读本地库；写操作先落本地再进 outbox；联网后按顺序重放。服务端不推
状态，客户端来拉。

```
页面 ──读──> 本地库（IndexedDB / 以后的 SQLite）
  │                 ↑
  └──写──> 本地库 + outbox ──flush──> /api/v1/sync (POST)
                                          ↓
                                    plan_overrides.json / coach_notes
```

## 2. 断网时哪些能用

| 能力 | 断网 | 说明 |
|---|---|---|
| 看今日（数字、负荷、身体、计划、最近） | ✅ | 读最后一次 `/api/v1/today` 的快照，顶部写「缓存 HH:MM」 |
| 看历史（35 天 + 活动） | ✅ | 本地 `days` / `acts` |
| 看本周计划 | ✅ | 本地 `plan` |
| 写笔记 | ✅ | 落本地 + outbox，显示「待同步」 |
| 改计划（休息 / 备注） | ✅ | 同上 |
| 同步到别的设备 / App | ❌ | 等联网 |
| 教练对话、小组 | ❌ | 还没搬进 SPA（仍走服务端页面） |

**今日的分数离线时不会重算**：恢复度是 `metrics.derive` 的结论，客户端不
复刻那套算法（复刻就是第二份实现，早晚对不上）。所以离线看到的是「最后一次
算出来的」，日期与时刻都写在页面上。

## 3. 协议

### `GET /api/v1/sync?cursor=N&window=35`

```json
{
  "ok": true,
  "cursor": 42,
  "server_time": 1763967600,
  "window": {"from": "2026-10-21", "to": "2026-11-24", "days": 35},
  "days": [{"date": "2026-11-24", "sleep_total_min": 401, "hrv_night": 73, "…": "…"}],
  "acts": [{"activity_id": "664867544", "date": "2026-11-22", "distance_m": 6005, "…": "…"}],
  "plan": {
    "available": true,
    "source": "garmin",
    "week": [{"date": "2026-11-24", "rest": false, "done": false, "items": [ … ], "rev": 0}],
    "overrides": [{"date": "2026-11-25", "rest": true, "note": "腿不舒服", "rev": 7}],
    "rev": 7
  },
  "notes": [{"date": "2026-11-24", "text": "…", "at": "2026-11-24 15:09", "rev": 3}],
  "deleted_notes": [{"date": "2026-11-20", "rev": 5}]
}
```

- **设备数据整窗口给**（35 天 ≈ 31 KB）。不做增量：少一类「差几行」的 bug，
  几十 KB 在这个量级不值得省。
- `notes` / `deleted_notes` 只给 `rev > cursor` 的。
- `plan.overrides` 单独给：用户可能改**下周**的课，而 `week` 只装本周。

### `POST /api/v1/sync`

```json
{"cursor": 42,
 "ops": [{"id": "c-lx3-9f2", "kind": "note", "key": "2026-11-24",
          "payload": {"text": "今天轻松跑"}, "base_rev": 3}]}
```

回：

```json
{"ok": true, "cursor": 43,
 "applied": [{"id": "c-lx3-9f2", "rev": 4}],
 "conflicts": [{"id": "c-ab1-77", "kind": "note", "key": "2026-11-24",
                "rev": 4, "deleted": false, "text": "服务端那份", "at": "…"}],
 "errors": [{"id": "c-bad-1", "error": "日期不合法：2026-13-99"}],
 "pull": { "…同 GET 的结构，推完顺手把最新状态带回来…" }}
```

## 4. 合并语义：只有两种

| kind | 语义 | 冲突判定 |
|---|---|---|
| `note` | 按日期一条，后来的覆盖 | `base_rev` ≠ 服务端当前 rev |
| `plan` | 按日期整条替换，或 `{deleted:true}` 撤销回数据源 | 同上 |

三条不那么显然的决定：

1. **不用时间戳定胜负**。手机时钟不可信（差几小时很常见），拿它排序会出现
   「改完又被旧值盖回去」。rev 由服务端 `changes.id` 单调发号。
2. **冲突不自动裁决**。两边都是用户自己改的（手机 + 电脑），程序替人挑一个
   等于悄悄丢一半。界面并排显示「我的 / 服务器的」，两个按钮。
3. **删除也占一个 rev**（`tombstones` 表）。否则客户端永远删不掉一条笔记——
   它只知道「没收到新的」，不知道「被删了」。

还有一条：**推是幂等的**。`applied` 表按 op id 去重，弱网下「发出去了、响应
没回来」的重试不会被判成冲突。

## 5. 本地库

适配器接口在 `web/src/store/db.ts`：`put / get / all / del / clear` 五个方法，
故意**不做查询和索引**——几十天数据全量读进内存再过滤，比维护一套查询 DSL
便宜。当前实现是 IndexedDB；没有 IndexedDB（隐私模式、老 WebView）时退回内存
实现，页面照用，只是关掉就没。

| store | 主键 | 内容 |
|---|---|---|
| `days` | date | 日汇总（睡眠 / HRV / 静息 / 步数 / 体重…） |
| `acts` | activity_id | 活动列表 |
| `plan` | date | 本周课表（含 overrides 合并结果） |
| `notes` | date | 每日笔记 |
| `outbox` | id | 未推送的改动（含冲突 / 失败态） |
| `meta` | k | 游标、上次同步时刻 |
| `today` | date | 最后一次 `/api/v1/today` 的快照 |

M5 换 Capacitor SQLite 时：写一个 `SQLiteStore implements LocalStore`，把
`localStore()` 的实现换掉，页面与引擎一行不用改。

## 6. 状态与可见性

顶部常驻一条状态条，只有四种话：

- `已同步 15:23`（绿）
- `2 条待同步`（黄）＋「立即同步」
- `N 个冲突`（红）＋ 展开对比
- `离线 · 改动先存在本机`（灰）

失败也说出来：`localStore()` 打不开、`/api/v1/sync` 500、`/api/v1/today` 超时，
都会落到状态条的 `error` 上，不会变成白屏或无尽转圈。

## 7. 改一处要动的地方

加一种可同步的记录（比如「训练感受」）：

1. `server/api/sync.py`：`_apply_one` 里加分支 + `_server_state` 加取值
2. `web/src/store/types.ts`：加 `OpKind` 与记录类型
3. `web/src/sync/engine.ts`：加 `saveXxx()`（写本地 + enqueue）
4. 页面：调 `saveXxx`
5. `server/test_sync.py` + `server/test_web.py`：各加一条
6. 本文档 §3/§4

**不要**在页面里直接 fetch：那样就绕过了 outbox，断网时改动会丢。

## 8. 这次没做（有意）

- **改课次内容**（加一节 5km、改配速）：App 里有完整校验与交互，搬一份就多
  一份要维护的规则。网页只做「今天休不休息 + 备注」。
- **多设备实时提醒**：SSE 在 M4。
- **冲突的自动合并**（按字段 LWW）：一条笔记/一天计划只有一个整体，字段级
  合并没有意义，反而更难解释。
- **离线改计划目标 / 赛事**：仍走服务端页面，等 M4 一起搬。
