# 华为 Health Kit 接入（只做运动记录）

> 结论先说：跑步/骑行/健走/力量这类**运动记录**，个人开发者可以申请；
> 睡眠、连续心率、血氧、血压、体温属于**高阶数据**，只对企业开发者开放。
> 所以 RunnerCoach 的华为接入范围定为「运动记录」，不碰日常体征。

## 1. 能拿到什么

| 数据 | 个人开发者 | 说明 |
|---|---|---|
| 运动记录概要 | ✅ | 类型、开始/结束时间、距离、卡路里、平均/最大心率 |
| 运动记录详情 | ⚠️ 视审批 | 配速、步频、海拔、跑姿、功率；卡片里批了才请求，没批就不请求 |
| 运动中的心率 | ⚠️ 视审批 | 记录内的运动心率随详情走，不是全天连续心率 |
| 日常步数/热量/距离 | ✅ | 基础数据，可按需再开 |
| 睡眠、连续心率、血氧、血压、体温 | ❌ | 高阶数据，仅企业开发者 |
| GPS 轨迹明细 | ❌ | `location.read` 个人开发者拿不到 |

> **2026-12-09 实际提交的勾选是 3 项**（以 AGC 截图为准）：锻炼记录概要（读）、
> 锻炼记录详情数据（读）、运动能力（读）。位置明细、日常活动、健康数据全未勾。
>
> 材料清单里必须**每一项权限各占一行**：华为的驳回原因第一条就是「说明的权限少于
> 所申请的权限」。只写概要、勾了详情和运动能力 → 会被驳回。
>
> 代码默认只请求 `activityrecord.read`。审批下来后按卡片里实际授予的权限设
> `HW_HEALTH_SCOPES`，例如 `activityrecord.read,activity.read`。
> 反过来，没批却让授权请求带上，会回 `1001502014`，**整条授权都失败**。
>
> `运动能力`（VO2max 类指标）目前代码还没读——要么下一版真的把它用进跑力评估，
> 要么下次变更权限时取消勾选，避免「申请了不用」在抽查里说不清。

官方口径（2026-12）：
- 个人开发者应用必须已上架**华为应用市场**，否则不开放 Health Service Kit 数据；
- 测试期有 **100 个用户**上限，个人开发者不能申请「验证」解除；
- 申请审核约 10–15 个工作日；
- 支持地区仅中国境内（不含中国香港、中国澳门、中国台湾）。

### 关于「测试用户名单」

华为**没有**可以手动填的白名单：测试期名额 = **前 100 个实际完成授权的用户**，
自动计数。开发者自己用华为账号授权一次就占第 1 个名额，不需要把任何账号加进名单。
唯一能查的地方是 HarmonyOS 开发者中心（不是 AGC）：

```
https://developer.huawei.com/consumer/cn/hdc-console/#/home/
→ 左侧「应用服务」→ Health Service Kit → 看状态与已用人数
```

状态必须是「**已开通测试**」；「待审核」阶段接口一律无权限。开通后还要等 24 小时缓存。
超过 100 人调用会报 `The number of beta users exceeds the maximum`。

## 2. AGC 配置步骤

1. 用华为开发者账号登录 [AppGallery Connect](https://developer.huawei.com/consumer/cn/service/josp/agc/index.html)。
2. 创建项目与应用：
   - 包名：`mm.runnercoach.app`（必须与 APK 一致）
   - 应用类型：Android
   - 上传签名证书，填 SHA256 指纹
3. 开通 **Health Service Kit（运动健康服务）**：
   - **注意：它不在 AGC 的「API管理」里**。API管理只有华为账号、推送、应用内消息这些 HMS Core 能力。
   - 入口一：AGC 左侧「开发与服务」→ 选择项目/应用 →「项目设置」→「开放能力管理」→「运动健康服务」→ 申请。
   - 入口二：华为开发者联盟「管理中心」→ 右上角「自定义桌面」添加「Health Service Kit」卡片 → 点进去「申请 Health Service Kit 服务」。
   - 勾选「锻炼记录 > 锻炼记录概要（读）」
   - 「锻炼记录详情数据（读）」在这档经常是灰的：能勾就勾，灰着就只交概要，别硬凑
   - 需要日常步数时再加「日常活动（读）」
   - **不要勾**位置明细、睡眠、心率、血氧——个人资质会被驳回
4. 配置 OAuth：
   - Redirect URI：`https://runnercoach.cn/app/huawei/callback`
   - 记下 `Client ID` 和 `Client Secret`
5. 把应用上架华为应用市场（个人开发者申请数据权限的硬前提）。

## 3. 服务器配置

在 `/etc/runnercoach/env` 加：

```bash
HW_HEALTH_CLIENT_ID=你的ClientID
HW_HEALTH_CLIENT_SECRET=你的ClientSecret
HW_HEALTH_REDIRECT_URI=https://runnercoach.cn/app/huawei/callback
```

改完：

```bash
sudo systemctl restart runnercoach
```

`HW_HEALTH_CLIENT_SECRET` 只放服务器，**不要**写进 APK、网页 JS 或仓库。

## 4. 代码结构

| 文件 | 作用 |
|---|---|
| `garmin_cn/hwhealth.py` | OAuth、token 续期、`activityRecords` 拉取、字段归一化 |
| `garmin_cn/hwhealthui.py` | 网页连接页（授权/同步/断开） |
| `garmin_cn/appapi.py` | `hwhealth_*` 接口，纳入 `data_source()` / `sync_all()` |
| `server/web_hwhealth.py` | 网页版按用户目录跑的子进程（避免多用户串号） |
| `server/webapp.py` | `/app/huawei`、`/app/huawei/start`、`/app/huawei/callback`、`/app/huawei/sync`、`/app/huawei/logout` |
| `deploy/env.example` | `HW_HEALTH_*` 配置模板 |

授权流程：

```
用户点「连接华为账号」
  → /app/huawei/start（POST）
  → 303 到 oauth-login.cloud.huawei.com/oauth2/v3/authorize
  → 用户同意「锻炼记录」权限
  → 302 回 /app/huawei/callback?code=...&state=...
  → 子进程校验 state（落盘，跨进程可用）
  → code 换 access_token / refresh_token（0600 落盘）
  → 回到 /app/huawei，显示「已连接」
```

## 5. 数据字段映射

华为 `ActivityRecord` → `activities` 表：

| 华为字段 | 本地字段 | 备注 |
|---|---|---|
| `id` | `activity_id` | 直接做主键 |
| `startTime` / `endTime` | `date` / `start_ts` / `duration_s` | 毫秒时间戳，按 `timeZone` 转本地 |
| `activityType` / `desc` | `type` | 55/56/57 跑步，13 骑行，90/44 健走，78 力量 |
| `activitySummary.dataSummary[distance]` | `distance_m` | 米 |
| `...calories.burnt.total` | `calories` | kcal |
| `...exercise_heart_rate.statistics` | `avg_hr` / `max_hr` | 记录内运动心率 |
| `activitySummary.paceSummary.avgPace` | `pace_s_km` | 秒/公里 |
| `activitySummary.dataSummary[altitude]` | `ascent` | 有就取，没有留空 |
| 原始 JSON | `raw` | 截断 100KB，排障用 |

## 6. 验证

离线测试（不联网、不用真实账号）：

```bash
python -m unittest discover -s tools -p "test_hwhealth*.py" -v
```

预期 21 个用例全过，覆盖：
- 授权 URL 的 `client_id` / `redirect_uri` / scope；
- code 换 token、refresh 续期、错误不落盘；
- 运动记录解析（跑步/骑行/健走/力量、距离、心率、配速）；
- 分页、去重、空数据、401；
- appapi 跨进程 state、未授权时 `need_login`；
- 网页子进程的 status/start。

拿到 AGC 凭据后的真机联调：

1. 配好 `HW_HEALTH_*`，重启服务；
2. 网页登录 → 我的 → 数据源 → 华为健康 → 去授权；
3. 用有华为手表/手环记录的账号完成授权；
4. 回页面点「立即同步最近 30 天」；
5. 看 `/app/history` 是否出现 `source=huawei_health` 的活动；
6. 查库：

```sql
SELECT activity_id, date, type, distance_m, avg_hr, pace_s_km
FROM activities WHERE source='huawei_health' ORDER BY date DESC LIMIT 10;
```

## 7. 已知限制

- **没有日常体征**：睡眠、连续心率、血氧要企业资质，当前不做。
- **没有 GPS 轨迹**：位置明细是个人开发者拿不到的 scope，回放/地图只能用记录摘要。
- **100 用户上限**：个人开发者测试期限制，解除需要企业账号。
- **应用市场审核**：不上架华为应用市场，个人开发者申请会被驳回。
- **token 只在服务器**：网页版授权；Android App 暂未加原生入口，华为用户可先用网页版连接。

## 8. 隐私文案

建议在授权页/隐私说明里写：

> 连接华为健康后，RunnerCoach 只读取你的运动记录（跑步、骑行、健走、力量等），
> 包括距离、时长、配速、步频、海拔和运动中的心率，用于生成训练分析和历史记录。
> 不读取睡眠、全天连续心率、血氧、血压等日常体征。你可以随时在「我的 → 华为健康」
> 断开，断开后不再拉取新记录。

## 9. RunnerCoach 固定信息（填表直接抄）

| 项目 | 值 |
|---|---|
| 应用名称 | RunnerCoach |
| Android 包名 | `mm.runnercoach.app` |
| 签名证书 DN | `CN=RunnerCoach, OU=Personal, O=RunnerCoach, C=CN` |
| 签名 SHA-256 | `b49a774ac81426b99a2132ebca7e533ff839ce6f6bea6b8ec4e11e775a5172d4` |
| 隐私政策 | `https://runnercoach.cn/app/privacy` |
| App 备案号 | `陕ICP备2026035445号-2A` |
| 网站备案号 | `陕ICP备2026035445号-1` |
| OAuth 回调地址 | `https://runnercoach.cn/app/huawei/callback` |
| OAuth Client ID | `120191947`（AGC「OAuth 2.0 客户端 ID」显示的就是这个 APP ID） |
| OAuth Client Secret | 以 AGC 该页「Client Secret」为准（点复制），**不是** `agconnect-services.json` 里的项目级 `client.client_secret` |
| 申请的数据权限 | 锻炼记录概要（读）；详情（读）视审批是否可勾 |

> SHA-256 要用**当前发布的 release APK** 再核一遍：
> `apksigner verify --print-certs RunnerCoach.apk`。
> 如果换过 keystore，以新 APK 的指纹为准；AGC 里填错会报签名校验失败。

## 10. 申请材料模板（可直接粘贴）

### 10.1 应用介绍

> RunnerCoach 是一款面向中长跑爱好者的训练记录与复盘工具。用户可以把佳明、
> 高驰、华为等设备的运动记录汇总到一处，查看训练负荷、配速趋势、历史活动和
> 训练建议。应用不提供医疗诊断，也不销售健康数据。

### 10.2 申请权限与使用场景

**锻炼记录概要（读）**

> 用于读取用户授权范围内华为手表/手环产生的运动记录概要，包括运动类型、
> 开始/结束时间、距离、卡路里、平均/最大心率。用途是把华为设备上的跑步、
> 骑行、健走、力量记录同步到 RunnerCoach，参与训练负荷计算、周/月统计和
> 历史活动列表。不读取与运动记录无关的日常数据。

**锻炼记录详情数据（读）**  ← 只在卡片里确实能勾时才写这段，没勾就别写

> 用于读取上述运动记录关联的详情采样，包括配速、步频、海拔、跑姿、功率、
> 阻力等，以及记录内的运动心率统计。用途是生成配速曲线、分圈分析、爬升统计
> 和训练复盘。不读取全天连续心率、睡眠、血氧、血压、体温，也不读取 GPS
> 位置明细。

### 10.3 数据存储与共享说明

> 运动记录经 TLS 传输到 RunnerCoach 服务器（中国境内），按用户隔离存储，
> 仅用于该用户本人的训练分析。OAuth token 以 0600 权限落盘，不写入日志、
> 不返回给前端。不向第三方出售、共享或用于广告；用户可在「我的 → 华为健康」
> 随时断开，断开后不再拉取新记录。

### 10.4 个人开发者信息 / 测试期

> 个人开发者，应用已上架华为应用市场。本次申请仅用于 RunnerCoach 的跑步
> 训练记录同步功能开发与测试。测试结束时间：2027-06-30。测试期用户数不超过
> 华为规定的 100 人上限。

### 10.5 应用截图建议

准备 3–5 张 1080×1920 截图，画面里要能看出「华为数据用在哪」：

1. 「我的 → 数据源」里「华为健康」已连接的状态；
2. 华为健康授权页（显示只勾选运动记录）；
3. 同步后的活动列表，其中一条来自华为设备；
4. 该活动的配速/心率/爬升详情；
5. 周/月训练统计。

截图里不要出现真实姓名、手机号、完整账号、GPS 起终点。

## 11. 上架华为应用市场清单

Health Kit 个人开发者的硬前提是**应用已上架华为应用市场**。上架前准备：

- [ ] 华为开发者账号实名认证（个人：身份证 + 人脸；企业：营业执照 + 对公打款）
- [ ] 软著证书或电子版权认证（`dist/copyright/` 里那套材料）
- [ ] App 备案号：`陕ICP备2026035445号-2A`
- [ ] 隐私政策 URL：`https://runnercoach.cn/app/privacy`
- [ ] 应用图标（512×512）与 3–5 张截图
- [ ] 一句话简介、详细描述、分类（健康健美 / 运动）
- [ ] 审核用测试账号（如果登录必须收验证码，提前准备一个能收码的账号）
- [ ] release APK（用 `keys/runnercoach.jks` 签名，和 AGC 指纹一致）

上架路径：AGC → 我的应用 → 选择 RunnerCoach → 分发 → 上架申请 → 填应用信息 →
上传 APK → 提交审核。个人开发者审核一般 1–7 个工作日。

## 12. 时间线

| 步骤 | 预计 |
|---|---|
| 开发者实名认证 | 1–3 个工作日 |
| 应用市场上架审核 | 1–7 个工作日 |
| Health Kit 测试权限审核 | 10–15 个工作日 |
| 开通后缓存生效 | 24 小时 |
| 合计 | 约 3–5 周 |

审核通过后，在 AGC「项目设置 → 常规 → 应用」拿到 `Client ID` /
`Client Secret`，填进服务器 `HW_HEALTH_*`，重启服务即可联调。

## 13. 常见驳回原因

- 应用还没上架华为应用市场（个人开发者最常见）；
- 申请了睡眠、连续心率、血氧、位置明细等高阶/未开放权限；
- 权限说明缺失，或说明与勾选的权限对不上；
- 隐私政策打不开，或没写清楚华为数据怎么用、怎么删；
- 必填页签没填完，个人开发者没写所在机构/测试结束时间；
- 截图里看不出数据使用场景，或暴露了真实个人信息；
- AGC 签名指纹和实际上传 APK 不一致。

