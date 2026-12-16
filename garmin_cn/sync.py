"""同步：把 /gc-api/ 原始返回解析成扁平日记录并落库。"""
from __future__ import annotations

import datetime as dt
import json
import threading
from typing import Any

from .client import GarminCNClient, SessionExpired
from .metrics import daterange, num
from .store import Store


def _g(d: Any, *keys, default=None):
    """安全取值，支持 a.b.c 形式的多层 key。"""
    cur = d
    for k in keys:
        if isinstance(cur, dict):
            cur = cur.get(k)
        else:
            return default
        if cur is None:
            return default
    return cur


def _ts_local(ms) -> str | None:
    v = num(ms)
    if not v:
        return None
    try:
        return dt.datetime.fromtimestamp(v / 1000).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return None


def parse_sleep(payload: dict | None) -> dict:
    dto = _g(payload, "dailySleepDTO") or payload or {}
    scores = _g(dto, "sleepScores", "overall", "value")
    total = num(_g(dto, "sleepTimeSeconds"))
    # 小睡：napTimeSeconds 是当天全部小睡之和；dailyNapDTOS 是每一段的明细
    # （起止、napFeedback 时机评价、napSource 自动/手动）。注意它**不包含**在
    # sleepTimeSeconds 里，日间小睡要单独累加才反映真实睡眠总量。
    nap_sec = num(_g(dto, "napTimeSeconds"))
    naps = _g(dto, "dailyNapDTOS") or []
    # 佳明的动态睡眠需求（分钟）：基线 480，按训练负荷/睡眠史/HRV/小睡逐日调整
    # （actual 420~540 都出现过）。比固定 8 小时更能反映「今晚该睡多少」。
    need = num(_g(dto, "sleepNeed", "actual"))
    return {
        "sleep_total_min": round(total / 60) if total else None,
        "sleep_score": round(num(scores)) if scores is not None else None,
        "deep_min": round(num(_g(dto, "deepSleepSeconds"), 0) / 60) or None,
        "light_min": round(num(_g(dto, "lightSleepSeconds"), 0) / 60) or None,
        "rem_min": round(num(_g(dto, "remSleepSeconds"), 0) / 60) or None,
        "awake_min": round(num(_g(dto, "awakeSleepSeconds"), 0) / 60) or None,
        "nap_min": round(nap_sec / 60) if nap_sec else None,
        "naps": len(naps) or None,
        "sleep_need_min": round(need) if need else None,
        "sleep_start": _ts_local(_g(dto, "sleepStartTimestampLocal")),
        "sleep_end": _ts_local(_g(dto, "sleepEndTimestampLocal")),
    }


def parse_hrv(payload: dict | None) -> dict:
    s = _g(payload, "hrvSummary") or payload or {}
    return {
        "hrv_night": num(_g(s, "lastNightAvg")),
        "hrv_weekly": num(_g(s, "weeklyAvg")),
        "hrv_status": _g(s, "status"),
    }


def parse_bb(payload: Any, tz_hours: int = 8) -> dict:
    """身体电量：从数值序列里取最高/最低/当前值，另外读 charged/drained。

    `bodyBatteryValuesArray` 是 [[毫秒时间戳, 电量], ...]，按时间升序。
    序列最后一点就是「此刻还剩多少」——这是看板最该显示的那个数，
    daily summary 里只有全天最高/最低，看不出现在还剩多少。
    """
    # 日接口有时把一天的记录包成 [ {...} ]（reports/daily 那种口径），先拆开
    if isinstance(payload, list):
        payload = next((x for x in payload if isinstance(x, dict)), None)
    if not isinstance(payload, dict):
        return {}
    vals, pts = [], []
    arr = payload.get("bodyBatteryValuesArray") or []
    for item in arr:
        if isinstance(item, list) and len(item) >= 2:
            v = num(item[1])
            ts = num(item[0])
            if v is not None:
                vals.append(v)
                if ts:
                    pts.append([int(ts), int(v)])
        elif isinstance(item, dict):
            v = num(item.get("value") or item.get("bodyBatteryLevel"))
            ts = num(item.get("timestamp") or item.get("startTimestampGMT"))
            if v is not None:
                vals.append(v)
                if ts:
                    pts.append([int(ts), int(v)])
    if not pts and vals:
        # 没有时间戳就只留一条，别让下游以为有曲线
        pts = []
    now = vals[-1] if vals else num(payload.get("bodyBatteryMostRecentValue"))
    now_at = ""
    if pts:
        now_at = dt.datetime.fromtimestamp(pts[-1][0] / 1000,
                                           dt.timezone(dt.timedelta(hours=tz_hours))
                                           ).strftime("%H:%M")
    out = {
        "bb_high": round(max(vals)) if vals else num(payload.get("bodyBatteryHighestValue")),
        "bb_low": round(min(vals)) if vals else num(payload.get("bodyBatteryLowestValue")),
        "bb_charged": num(payload.get("charged") or payload.get("bodyBatteryChargedValue")),
        "bb_drained": num(payload.get("drained") or payload.get("bodyBatteryDrainedValue")),
        "bb_now": round(now) if now is not None else None,
        "bb_now_at": now_at,
        "bb_series": json.dumps(pts, separators=(",", ":")) if pts else None,
    }
    return out


# 「分析窗口」之外的老数据不拉睡眠/HRV。
#
# 为什么可以砍：日汇总（daily_summary）本身就带步数、距离、静息心率、压力、
# 身体电量、血氧、呼吸与强度分钟，趋势图要的都在里面；睡眠和 HRV 是**两次
# 额外请求**，而它们只参与「恢复度」这类近 90 天的判断。补历史时一天 2 个
# 请求变 1 个，整段直接快一倍。
#
# 窗口取 120 天：恢复度用近 7 天、ACWR 用 28 天、CTL/TSB 衰减到 90 天左右，
# 留 30 天余量。
#
# **但年报要看全年**：以前只有这一条路，补过历史的人前半年睡眠全空，
# 年报的「身体」屏只剩一条半年的线（用户原话：「好像只有半年数据」）。
# 现在 `sync(deep=True)` 关掉这个降级，补 1–8 月这种「为了年报」的区间
# 必须带 deep，否则拉回来的仍只有日汇总。已经降级过的老日子要一次性
# 回填走 `tools/restore_backfill.py`（`_settled()` 认它稳定，普通同步不回头）。
LIGHT_AFTER_DAYS = 120

# 增量同步最多回看几天。今天的看板/结论只用最近几周，更早的日期数据不会再变，
# 缺了也不影响判断；每次打开都为了补几个空洞把 30 天重拉一遍，代价是几十个
# 请求、好几秒钟——用户只会觉得「更新变慢了」。补历史走补历史那条路。
INCREMENTAL_DAYS = 10

# 远期课表多久全量补一次。日常只拉近 3 个月的日历（3 次请求），
# 这个周期负责把 140 天之外的远期课补回来，别天天为它们多等 4 次往返。
PLAN_FULL_EVERY_DAYS = 7
# 上一次「全量拉计划」的时间。老版本升级上来时这个键是空的，
# 必须先全量一次——否则第一次日常同步会把已有的远期课表覆盖成 3 个月。
PLAN_FULL_AT_META = "plan_full_at"


def parse_daily(payload: dict | None, date: str) -> dict:
    p = payload or {}
    return {
        "date": date,
        "steps": num(_g(p, "totalSteps")),
        "step_goal": num(_g(p, "dailyStepGoal")),
        "distance_m": num(_g(p, "totalDistanceMeters")),
        "calories_total": num(_g(p, "totalKilocalories")),
        "calories_active": num(_g(p, "activeKilocalories")),
        "floors": num(_g(p, "floorsAscended")),
        "resting_hr": num(_g(p, "restingHeartRate")),
        "min_hr": num(_g(p, "minHeartRate")),
        "max_hr": num(_g(p, "maxHeartRate")),
        "avg_stress": num(_g(p, "averageStressLevel")),
        "max_stress": num(_g(p, "maxStressLevel")),
        "bb_high": num(_g(p, "bodyBatteryHighestValue")),
        "bb_low": num(_g(p, "bodyBatteryLowestValue")),
        "bb_charged": num(_g(p, "bodyBatteryChargedValue")),
        "bb_drained": num(_g(p, "bodyBatteryDrainedValue")),
        "spo2_avg": num(_g(p, "averageSpo2") or _g(p, "latestSpo2")),
        "resp_avg": num(_g(p, "avgWakingRespirationValue")),
        "intensity_mod": num(_g(p, "moderateIntensityMinutes")),
        "intensity_vig": num(_g(p, "vigorousIntensityMinutes")),
        "raw": json.dumps(p, ensure_ascii=False)[:200000] if p else None,
    }


def parse_activity(a: dict) -> dict:
    dist = num(a.get("distance"))
    dur = num(a.get("duration"))
    pace = None
    if dist and dur and dist > 0:
        pace = round(dur / (dist / 1000)) if dist > 1000 else None
    return {
        "activity_id": a.get("activityId"),
        "date": (a.get("startTimeLocal") or "")[:10] or None,
        "start_ts": a.get("startTimeLocal"),
        "type": _g(a, "activityType", "typeKey") or a.get("activityType"),
        "name": a.get("activityName"),
        "duration_s": dur,
        "distance_m": dist,
        "avg_hr": num(a.get("averageHR")),
        "max_hr": num(a.get("maxHR")),
        "calories": num(a.get("calories")),
        "load": num(a.get("activityTrainingLoad")),
        "aerobic_te": num(a.get("aerobicTrainingEffect")),
        "anaerobic_te": num(a.get("anaerobicTrainingEffect")),
        "pace_s_km": pace,
        "ascent": num(a.get("elevationGain")),
        "source": "garmin",
        "raw": json.dumps(a, ensure_ascii=False)[:100000],
    }


class SyncService:
    def __init__(self, client: GarminCNClient, store: Store):
        self.client = client
        self.store = store
        self.errors: list[str] = []
        # 活动列表这一趟顺手记下的两件事：见过的最早活动、以及列表是否
        # 已经翻到底。补历史靠它判断「账号从哪天开始有记录」，不用额外请求。
        self.earliest_activity: str | None = None
        self.activities_exhausted = False
        # 这条通道能不能保证「一次拿到全部字段」。网页会话可以，官方 API
        # 不一定（它的端点覆盖面和会话不一样）。拿不全时写库必须用 merge：
        # `upsert_daily` 默认**整行覆盖**，少一个字段就会把那天已有的值
        # 抹成 NULL——线上「配了 key 之后睡眠/HRV/静息心率全空」就是这么来的。
        self.partial = bool(getattr(client, "partial", False))

    def _fetch_day(self, date: str, extras: bool = False,
                   hrv: dict | None = None, light: bool = False):
        """只做网络拉取与解析、**不写库**：返回 (row, bb_row)。

        `sync_day` 与并发补历史共用它——补历史（bulk）时 8 年要按天发几千个
        请求，单个 1.5s 的往返串行下来就是一个多小时；拆出纯拉取才能安全地
        用线程池并发，落库仍统一在主线程做。
        """
        row = {"date": date, "synced_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
        bb_row: dict | None = None

        try:
            daily = self.client.daily_summary(date)
        except SessionExpired:
            raise
        if daily:
            row.update(parse_daily(daily, date))
        else:
            # 日汇总一条都没拿到（通道不支持 / 接口抽风 / 会话被顶）。
            # **这条不能写库**：`upsert_daily` 是整行覆盖，空行落下去会把这一天
            # 已有的睡眠、HRV、静息心率、身体电量全抹成 NULL——线上表现就是
            # 「首页的 HRV、睡眠、心率突然都没了」，而且从此再也补不回来。
            self.errors.append(f"{date}: 日汇总为空，跳过写库")
            return None, None

        try:
            if light:
                # 老日期只补日汇总：睡眠/HRV 不参与那段时间的任何判断
                return row, None
            sleep = self.client.sleep(date)
            if sleep:
                row.update(parse_sleep(sleep))
            if hrv is None:
                hrv = self.client.hrv(date)
            if hrv:
                row.update(parse_hrv(hrv))
            if extras:
                stress = self.client.stress(date)
                if isinstance(stress, dict):
                    row["avg_stress"] = row.get("avg_stress") or num(stress.get("avgStressLevel"))
                    row["max_stress"] = row.get("max_stress") or num(stress.get("maxStressLevel"))
                bb = parse_bb(self.client.body_battery_day(date))
                bb_row = bb
                if bb.get("bb_high") and not row.get("bb_high"):
                    row.update({k: v for k, v in bb.items() if v is not None})
        except SessionExpired:
            raise
        except Exception as e:
            self.errors.append(f"{date}: {type(e).__name__} {e}")
        return row, bb_row

    def _save_day(self, row: dict, bb_row: dict | None = None,
                  commit: bool = True) -> None:
        self.store.upsert_daily(row, merge=self.partial, commit=commit)
        # bb_now / bb_series 不在 DAILY_COLS 里（upsert 会忽略），单独回写一次：
        # 否则「此刻电量」永远只能看 daily summary 里那个早上的数。
        if bb_row:
            from . import live
            live.save_bb(self.store, row.get("date") or "", bb_row)

    def sync_day(self, date: str, extras: bool = False,
                 hrv: dict | None = None, light: bool = False) -> dict:
        """拉一天。`hrv` 可传入区间接口预取的当日 HRV，省掉每段一次请求。

        `light=True` 只拉日汇总（1 次请求），跳过睡眠与 HRV——补历史时对
        分析窗口之外的老日期用这个，请求数减半。
        """
        row, bb_row = self._fetch_day(date, extras=extras, hrv=hrv, light=light)
        if row is None:
            # 保留原返回值形状：没拉到日汇总时调用方拿到的仍是带日期的空壳
            return {"date": date,
                    "synced_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
        self._save_day(row, bb_row)
        return row

    def sync_activities(self, limit: int = 60, max_pages: int = 1,
                        oldest: str | None = None) -> int:
        """分页拉活动列表。默认只取第一页（最近 60 条），与旧行为一致。

        补历史时必须翻页：佳明活动列表按时间倒序，`start` 是偏移量，
        一次 `sync(days=365)` 若还只取 60 条，日汇总补齐了、活动却仍是
        最近两个月。翻到「本页最早活动早于区间起点」或不足一页就停，
        免得为了补一年把账号里十年的活动全拉一遍。
        """
        total = 0
        pages = max(1, min(20, int(max_pages or 1)))
        for page in range(pages):
            try:
                items = self.client.activities(limit=limit, start=page * limit)
            except SessionExpired:
                raise
            except Exception as e:
                self.errors.append(f"activities: {type(e).__name__} {e}")
                return total
            if not items:
                self.activities_exhausted = True
                return total
            reached = False
            n = 0
            rows = []
            for a in items:
                if not isinstance(a, dict) or not a.get("activityId"):
                    continue
                day = (a.get("startTimeLocal") or "")[:10]
                if day and (self.earliest_activity is None
                            or day < self.earliest_activity):
                    self.earliest_activity = day
                if oldest and day and day < oldest:
                    reached = True
                rows.append(parse_activity(a))
                n += 1
                total += 1
            if rows:
                if hasattr(self.store, "upsert_activities"):
                    self.store.upsert_activities(rows)
                else:
                    for r in rows:
                        self.store.upsert_activity(r)
            # 不满一页 = 列表到底了，这时 earliest_activity 才是真的第一条
            if n == 0 or len(items) < limit:
                self.activities_exhausted = True
                return total
            if reached:
                return total
        return total

    def sync(self, days: int = 30, end: str | None = None, extras: bool = False,
             progress=None, force: bool = False, activity_pages: int = 1,
             bulk: bool = False, incremental: bool = True,
             deep: bool = False) -> dict:
        """同步最近 N 天（或截止到 `end` 往前 N 天）。

        增量是默认行为：**已经稳定的一天不会再拉一遍**。判定标准是
        「库里已有这天的数据，且上次同步发生在这天之后」——过去的日汇总、
        睡眠、HRV 不会变，重复拉只浪费时间。只有今天和数据不全的日子会重拉。
        首装/补历史用 `force=True` 全量重拉。

        `deep=True` 连分析窗口（`LIGHT_AFTER_DAYS`）之外的日期也拉睡眠 / HRV。
        年报、身体趋势这类「全年」口径必须用它；日常同步与省请求的补历史不带。
        """
        end = end or dt.date.today().isoformat()
        dates = daterange(end, days)
        today = dt.date.today().isoformat()

        if force:
            todo = list(dates)
        elif deep:
            # 深补只补「真缺恢复数据」的日子：`_settled()` 只看日汇总那三个
            # 字段，补历史时被降级成 light 的老日子它照样判稳定，于是睡眠
            # 空缺永远补不上。这里把它们翻出来重拉，已经有睡眠的不重复请求。
            todo = [d for d in dates
                    if d >= today or not self._settled(d) or self._lack_restore(d)]
        else:
            todo = [d for d in dates if d >= today or not self._settled(d)]
            # 增量只看最近 10 天：更早的空洞（那天没戴表、当时没拉到）每次
            # 打开都重拉一遍，`sync(30)` 就是 30 天 ×（日汇总+睡眠）六十多个
            # 请求，用户只感觉到「更新变慢了」。真补老数据走补历史 / 补最近 7 天。
            #
            # **补历史必须关掉这个上限**（`incremental=False`）：那段区间是
            # 调用方明确要的，砍成 10 天会让游标跳过 50 天、那些天永远补不上
            # ——线上就出过这个事故。
            if incremental and len(todo) > INCREMENTAL_DAYS:
                todo = todo[-INCREMENTAL_DAYS:]
        skipped = len(dates) - len(todo)

        # HRV 有区间接口：30 段逐日拉 = 30 次请求，一次区间 = 1 次。
        # 先把整段拿下来，逐日回填时直接用；接口口径不符就回落到逐日。
        # 补历史时：分析窗口之外的日期只拉日汇总（1 次请求/天）；
        # `deep=True` 关掉这个降级——年报要全年睡眠与 HRV。
        cutoff = (dt.date.today() - dt.timedelta(days=LIGHT_AFTER_DAYS)).isoformat()
        light_from = cutoff if (bulk and not deep) else None

        hrv_map: dict[str, dict] = {}
        hrv_days = [d for d in todo if not light_from or d >= light_from]
        if len(hrv_days) >= 4:
            try:
                hrv_map = self._hrv_range(hrv_days[0], hrv_days[-1])
            except Exception as e:
                self.errors.append(f"hrv range: {type(e).__name__} {e}")

        ok = 0
        # 补历史（bulk）一次要按天拉上百天：单个往返 ~1.5s，串行下来一个
        # 180 天的段要四五分钟，8 年就是一个多小时（用户报的「双源同步
        # 一小时」就是这个）。日与日之间没有依赖，用 4 个线程并发拉取，
        # 落库集中在主线程（SQLite 连接不跨线程）。日常增量 todo 通常就
        # 一两天，仍走原来的串行路径，行为不变。
        #
        # **只能并发无状态通道**：官方 API 的 `ApiClient` 每次请求自带完整
        # Bearer 头、现建 opener，没有共享可变状态。浏览器会话通道的 `Net`
        # 却共用一个 CookieJar、限速时钟 `_last` 和 session.json 落盘——跨线程
        # 会互相踩限速、还可能把会话文件写坏（半截 Cookie 更糟）。会话通道
        # 保持串行，正确性优先。判定复用 `supports_plan`：只有 ApiClient 是 False。
        _parallel = getattr(self.client, "supports_plan", True) is False
        if _parallel:
            # 先暖一次 token：24h token 有「过期前 10 分钟」的刷新窗口，若
            # 恰好在并发补历史的几分钟里撞上，多线程会同时写同一个 key 文件
            # （write_text 非原子）。主线程先取一次，缓存有效后各线程只读不写。
            try:
                self.client._token_or_raise()
            except Exception:      # noqa: BLE001 - 暖失败就让它走请求内的正常刷新
                pass
        if bulk and len(todo) >= 6 and _parallel:
            from concurrent.futures import ThreadPoolExecutor

            pool = ThreadPoolExecutor(max_workers=min(4, len(todo)))
            futs = []
            for d in todo:
                futs.append((d, pool.submit(
                    self._fetch_day, d, extras,
                    (hrv_map.get(d, {}) if hrv_map else None),
                    bool(light_from and d < light_from))))
            try:
                for i, (d, fut) in enumerate(futs, 1):
                    # 区间接口拿到过数据就信它：区间里没有的日期 = 那天真的没测到，
                    # 不必再逐日补一次（只会拿到空结果，白花一次请求）。
                    # 区间整体失败（空 dict）才回落到逐日。
                    row, bb_row = fut.result()
                    if row is not None:
                        self._save_day(row, bb_row, commit=False)
                    ok += 1
                    if progress:
                        progress(i, len(todo), d)
                self.store.conn.commit()
            except Exception:
                try:
                    self.store.conn.rollback()
                except Exception:
                    pass
                try:
                    pool.shutdown(wait=False, cancel_futures=True)
                except Exception:
                    pass
                raise
            pool.shutdown(wait=True)
        else:
            for i, d in enumerate(todo, 1):
                self.sync_day(d, extras=extras,
                              hrv=hrv_map.get(d, {}) if hrv_map else None,
                              light=bool(light_from and d < light_from))
                ok += 1
                if progress:
                    progress(i, len(todo), d)
        # 日常增量往往只有今天一天：活动列表拉最近 20 条就够覆盖，
        # 60 条的响应体大两三倍、解析也慢。补历史仍按一页 60 条翻。
        near = len(todo) <= 7
        acts = self.sync_activities(
            limit=20 if near else 60, max_pages=activity_pages, oldest=dates[0])
        plan = self.sync_plan(end, full=bool(bulk or force))
        # 官方 API（个人 API key）**没有日历代办**（`garmin_api.supports_plan`
        # 是 False，Training/Calendar 只给企业版），于是这条通道上 `sync_plan`
        # 只能回 `{"skipped": "no-calendar"}`：活动天天更新，课表却停在**上一次
        # 手动点「刷新计划」**那天。配了 API key 的用户看到的正是「同步过了，
        # 计划还是半年前的」。这里换会话通道补一次——没登录态时 `A.plan` 自己
        # 退回本地课表，不联网也不卡。
        if isinstance(plan, dict) and plan.get("skipped") == "no-calendar":
            try:
                from . import appapi as _A      # 延迟导入：appapi 会 import 本模块
                plan = _A.plan(True)
            except Exception as e:      # noqa: BLE001 - 计划是附带品，不能拖垮同步
                self.errors.append(f"plan/session: {type(e).__name__} {e}")
        self.store.set_meta("last_sync", dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        self.store.set_meta("last_sync_end", end)
        return {
            "range": f"{dates[0]} ~ {dates[-1]}",
            "days": len(dates),          # 区间天数（界面口径不变）
            "fetched": ok,               # 本次真正拉取的天数
            "skipped": skipped,          # 命中的已有缓存
            "activities": acts,
            "earliest_activity": self.earliest_activity,
            "list_exhausted": self.activities_exhausted,
            "plan": plan,
            "requests": getattr(self.client.net, "count", 0),
            "errors": self.errors[:10],
        }

    def _settled(self, date: str) -> bool:
        """这一天还会不会变：库里要有数据，且上次同步是在这天结束之后做的。"""
        try:
            row = self.store.day(date)
        except Exception:
            return False
        if not row:
            return False
        synced = (row.get("synced_at") or "")[:10]
        if not synced or synced <= date:      # 当天同步的不算数：数据还没长齐
            return False
        if any(row.get(k) is not None
               for k in ("steps", "sleep_total_min", "resting_hr")):
            return True
        # 一条数据都没有：多半那天没戴表。7 天内再试（数据可能晚到），更早的
        # 就是没有——以前它被当成「没同步过」，每次打开都重拉一遍，白花请求。
        return date < (dt.date.today() - dt.timedelta(days=7)).isoformat()

    def _lack_restore(self, date: str) -> bool:
        """这天有日汇总、却没有睡眠分 —— 深补要回头拉它。

        只有 `deep=True` 会问：补历史时 120 天以前的日期被降级成 light，
        只写日汇总，睡眠/HRV 整段留空；`_settled()` 看到日汇总就认为稳定，
        普通同步再也不会回来看一眼。年报要整年的身体曲线，得靠这个把它们
        捞回来。已经有睡眠分的不算缺，重复跑是幂等的。
        """
        try:
            row = self.store.day(date)
        except Exception:        # noqa: BLE001
            return False
        if not row:
            return False
        has_day = any(row.get(k) is not None
                      for k in ("steps", "resting_hr", "calories_total"))
        return bool(has_day) and row.get("sleep_score") is None

    def _hrv_range(self, start: str, end: str) -> dict[str, dict]:
        """一次请求取整段 HRV，返回 {日期: 当日 HRV 对象}。

        国区返回口径有两种（`{"hrvSummaries": [...]}` 或直接列表），
        认不出结构就返回空 dict，调用方自动回落逐日拉，不影响正确性。
        """
        data = self.client.hrv_range(start, end)
        items = None
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, list):
                    items = v
                    break
        elif isinstance(data, list):
            items = data
        out: dict[str, dict] = {}
        for it in items or []:
            if not isinstance(it, dict):
                continue
            day = str(it.get("calendarDate") or it.get("date") or "")[:10]
            if day:
                out[day] = it
        return out

    def sync_plan(self, today: str | None = None, *, full: bool = False) -> dict:
        """刷新训练计划快照（日历按月拉，一个月一次请求）。

        日常只拉近 3 个月：140 天要 7 次请求，多出来的 4 次拉的是更远期的
        课表，每天内容几乎不变，白白占掉同步时间的大头。首次、补历史、
        以及 plan.json 超过 `PLAN_FULL_EVERY_DAYS` 天没全量时，才补齐远期。
        """
        from .plan import NEAR_SPAN_DAYS, fetch

        # 个人 API 那条通道没有日历代办（Training/Calendar 只给企业版）。
        # 不是「拉失败」，是「这条通道不提供」——直接跳过，`plan.json`
        # 保持上一份由浏览器会话拉到的内容，别写成「课表不可用」。
        if getattr(self.client, "supports_plan", True) is False:
            return {"skipped": "no-calendar"}

        out = self.store.path.parent / "plan.json"
        if not full:
            full = self._plan_full_due()
        # 本周已经练过的本地记录：日历里的 activity 项常常只有标题、没有距离
        # 和时长，光靠它判不出「这门课完成没有」，一整周都会被画成「未练」。
        acts: list[dict] = []
        try:
            _d = dt.date.fromisoformat(today or dt.date.today().isoformat())
            acts = self.store.activities(
                (_d - dt.timedelta(days=_d.weekday())).isoformat(),
                _d.isoformat(), dedupe=False)
        except Exception:
            acts = []
        try:
            data = fetch(self.client, today, out_path=out,
                         span=None if full else NEAR_SPAN_DAYS,
                         activities=acts)
        except Exception as e:
            self.errors.append(f"plan: {type(e).__name__} {e}")
            return {"available": False, "reason": str(e)}
        if full:
            self.store.set_meta(
                PLAN_FULL_AT_META, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        return data

    def _plan_full_due(self) -> bool:
        """该不该把 140 天的远期课表整段补一次。

        没记录、记录坏了、超过周期都算「该补」——宁可多发 4 个请求，
        也不能因为少拉几个月让页面上远期课表凭空消失。
        """
        try:
            raw = self.store.get_meta(PLAN_FULL_AT_META) or ""
        except Exception:
            return True
        try:
            at = dt.datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return True
        return (dt.datetime.now() - at).days >= PLAN_FULL_EVERY_DAYS
