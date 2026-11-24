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
                "pace_s": 317, "hr": 150}],
  "nutrition": {"ok": true, "target_kcal": 2453, "protein_g": 132,
                "intake": {"kcal": 0, "protein_g": 0, "carb_g": 0, "fat_g": 0}},
  "meta": {"stats_days": 30, "elapsed_ms": 380}
}
```

## 3. 三条硬规矩

1. **数字只有一处算**。DTO 由 `garmin_cn/todayapi.py::build` 组装，它调
   `metrics.derive`。`server/api` 只做鉴权、子进程、缓存、序列化——
   不许在那里 import `metrics`，selftest 有断言拦着。
2. **文案只有一处写**。结论 / 相对基线 / 今日建议都在 `todayapi`，
   `ui.py` 里那三个函数和首页那段是转发调用。改文案只改 `todayapi`。
3. **数字缺失给 `null`，不给 0**。前端画「—」。0 会被当成真实值读走。

## 4. 改一处要动的四处

加字段（以「睡眠分期」为例）：

1. `garmin_cn/todayapi.py::build` 里加字段（顺便保证 JSON 安全：
   `_num` / `_int` / `_text`）
2. `web/src/api/types.ts` 加同名同类型的字段
3. `server/test_web.py` 的「接口有 X」列表加上字段名
4. 本文档 §2 的示例补一行

改字段名等于改协议：**旧字段保留一个版本**，前端跟着改完再删，否则
灰度期间老包会白屏。

## 5. 缓存与性能

- 每个用户 `today` 缓存 45 秒（`server/api/__init__.py::_TTL`），
  同步完成 / 改数据时调 `api.invalidate(uid)`。
- 每次未命中都起一个短命子进程（约 250~400ms）：因为 `garmin_cn.appapi`
  的 `HOME`/`DB` 是模块级常量，一个进程只能服务一个用户——和
  `web_render.py` 同一个理由，不是性能设计，是隔离设计。
- 首屏不等数据：SPA 先渲染骨架（本地实测 40ms 出结构），JSON 回来再填。
- 前端资产：`index-*.js` 约 237KB / gzip 75KB，CSS 8KB / gzip 2.5KB。
  不拆包（弱网下多一次往返更慢）。

## 6. 构建与部署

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
