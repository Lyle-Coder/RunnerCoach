# Keep 接入（运动记录摘要）

Keep 没有面向个人的开放接口，走的是 App 私有 API `api.gotokeep.com`，和高驰
Training Hub 同一类做法：登录一次拿 token，之后带 `Authorization: Bearer` 取数据。

代码只有一处：`garmin_cn/keep.py`（`KeepCloud` + `parse` + `sync`）。

## 接口（**版本不一样，别顺手统一**）

| 用途 | 方法与路径 | 版本 |
| --- | --- | --- |
| 登录 | `POST /v1.1/users/login`（form: mobile/password/deviceId/platform=web） | v1.1 |
| 运动列表 | `GET /pd/v3/stats/detail?dateUnit=all&type=<kind>&lastDate=<ts>` | **v3** |
| 单条详情 | `GET /pd/v2/<kind>log/<runId>` | **v2** |

`kind` 用 `running` / `cycling` / `hiking`（实测这三条详情路由都在，其余如
`walkinglog`、`outdoorrunninglog` 是 404）。`stats` 里的 id 形如 `running_12345`，
取详情时只保留 `_` 后面那段。

判断「路由在不在」的办法：未登录请求。**401 = 路由在、要登录；404 = 没有这个路由**
（Spring 会回 `{"timestamp":…,"status":404,"path":…}`，那不是 Keep 的信封格式）。

## 2026-11-27 的事故：同步「成功」但永远 0 条

现象：手机上点同步，Toast 写着「同步完成：Keep 0 条」，历史页三个总数全是 0。

根因两条叠在一起：

1. 详情路径写成了 `/pd/v3/<kind>log/<id>`，v3 根本没有这条路由 → 每条记录都 404；
2. `activities()` 里 `except KeepError: continue` 把 404 吞了，于是
   「所有记录都失败」和「账号里确实没记录」长得一模一样。

修法：

- `LOG_API` 改回 `/pd/v2/{kind}log/{run_id}`；
- **一条都没拿到、又确实出过错 → 抛 `KeepError`**，不再回 0；
- 404 单独说人话（`接口不存在（HTTP 404）：<path>`），不把 Spring 错误体糊给用户；
- 详情字段兼容 `stats` 套一层、`distanceMeters`/`durationSeconds` 这类全称；
- 键名整个换掉时把真实键名带进错误（`running 字段对不上：startTime,duration…`），
  下一次改版能一眼看出改了什么。键在、值不能用（拉伸/瑜伽记录）照旧安静跳过。

## 首次连接补一年

只拉 30 天时，历史页「近 12 个月」是一片空白，用户会当成同步坏了。所以
`sync()` 里：**首次同步（没有 `last_sync_keep`）且 30 天一条都没有** → 再拉 365 天，
上限 120 条（`activities(days, cap=120)`）。详情是「一条一请求」，不设上限会把手机
拖在那儿转圈。

## 凭据

`data/keep_auth.json` 整块用 `secretstore` 加密（Windows DPAPI / 安卓 Keystore），
没有系统加密的平台上只存 token、不落密码。安卓每次同步都从 Keystore 把账密传进来，
token 还新鲜就复用（频繁登录容易触发风控），401 时自动重登一次。


## 2026-11-28：详情 400，改成「详情不行就用列表摘要」

真机第一次同步就报：「同步失败：Keep：没取到任何记录 · running 详情：Keep 接口
HTTP 400：…」，历史页一片空白。

排查要点：

- **400 不是 404**，说明路由在，是**参数/取值**不对。Spring 的 400 体里只有
  `message` 有用（「缺必填参数 X」「String 转不成 Long」），整块糊进 Toast 会被
  两行截断——现在优先只取 `message`，并把完整报文落 `data/keep_error.txt`。
- `stats.id` 形如 `abc_9223370441312156007_rn`，取 `_` 中间那段是**对的**
  （纯数字，Long 转得过去，不会因此 400）。所以大概率是 v2 日志路由要 `date`
  这类必填参数——11-27 只用「未登录」验过 401，那时参数绑定还没轮到。

改法（三重保险，都能单独生效）：

1. 详情请求带上 `date=<yyyyMMdd>`（取这条记录的 `startTime`）；
2. 第一次失败时**再试一次不带 date 的老形状**，成功哪种就记住哪种；
3. 两种都不行 → **关掉详情通道**（熔断，不再拿几百次请求撞坏路由），改从列表
   接口的 `stats` 里取 `distance`/`duration`/`startTime` 出摘要。
   少心率、卡路里，但「有记录」比「0 条」有用得多；`sync()` 会回一句
   `notice`：「N 条只有摘要（详情接口不可用…）」。

一条都没凑出来时，错误里带的是**真实键名**（`字段对不上：startTime,duration…`），
下一次改版一眼能看出是「字段改名」还是「路由换了」。

## 取不到数据时怎么查

1. 先看 Toast 的原文——现在会带原因，不再是「0 条」；
2. `接口不存在（HTTP 404）` → 路径版本又变了，按上表的方法重新探（401 还是 404）；
3. `字段对不上：<键名>` → 详情形状变了，按真实键名改 `parse()`；
4. `账号出了点问题，请重新登录`（errorCode 100010）→ token 失效，重登；
   `HTTP 400：<message>` → 看 `data/keep_error.txt` 的完整报文（缺哪个参数）；
5. 一切正常但 0 条 → 大概率这段时间真的没记录（只取有距离的：`dist >= 200`）。
