"""SQLite 存储：日汇总、活动、教练点评。"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

from .fetch import SOURCE_HEALTH_DDL
from .memory import MEMORY_DDL

DAILY_COLS = [
    "date", "steps", "step_goal", "distance_m", "calories_total", "calories_active",
    "floors", "resting_hr", "min_hr", "max_hr", "avg_stress", "max_stress",
    "bb_high", "bb_low", "bb_charged", "bb_drained", "recovery",
    "spo2_avg", "resp_avg", "intensity_mod", "intensity_vig",
    "sleep_score", "sleep_total_min", "deep_min", "light_min", "rem_min", "awake_min",
    "nap_min", "naps", "sleep_need_min",
    "sleep_start", "sleep_end", "hrv_night", "hrv_weekly", "hrv_status",
    "fitness_age", "vo2max", "synced_at", "raw",
]

ACT_COLS = [
    "activity_id", "date", "start_ts", "type", "name", "duration_s", "distance_m",
    "avg_hr", "max_hr", "calories", "load", "aerobic_te", "anaerobic_te",
    "pace_s_km", "ascent", "source", "raw",
]

# 明细 row_metrics 会回写到 activities 的这些列（列表接口可能有旧口径，
# 明细原生值优先）。row_metrics 本身另存一份 JSON，供 avg_speed_mps 等
# 没有独立列的字段在读取时合并。
ACTIVITY_METRIC_COLS = (
    "avg_hr", "max_hr", "ascent", "load", "calories",
    "pace_s_km", "aerobic_te", "anaerobic_te",
)

# 结构版本。1 = 2026-11 之前的库（没有版本号，只能靠逐列探测认），
# 2 = 起用 PRAGMA user_version 记账。以后改表就 +1，并在这里写清楚改了什么：
#   2: 引入 user_version（补齐既有的 nap/体重/电量/source 列）
#   3: 加 recovery（高驰「恢复程度」百分比；佳明没有这个字段，保持 NULL）
#   4: 修 3 的疏漏——3 只抬了版本号没真加列，这里补上并重新记账
#   5: 加 explore_grid / explore_seen（探索徽章的 500 m 网格账本）
#   6: 加 source_health（数据健康账本：每个源每天一行，由 garmin_cn/fetch.py 写）
#   7: 加 user_profile / decision_log / decision_feedback（记忆层三张表，见 memory.py）
#   8: 加 activities.row_metrics（明细原生指标回写到活动行，统一历史预览与分享口径）
SCHEMA_VERSION = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily (
    date TEXT PRIMARY KEY,
    steps INTEGER, step_goal INTEGER, distance_m REAL,
    calories_total INTEGER, calories_active INTEGER, floors INTEGER,
    resting_hr INTEGER, min_hr INTEGER, max_hr INTEGER,
    avg_stress INTEGER, max_stress INTEGER,
    bb_high INTEGER, bb_low INTEGER, bb_charged INTEGER, bb_drained INTEGER,
    recovery INTEGER,
    spo2_avg REAL, resp_avg REAL,
    intensity_mod INTEGER, intensity_vig INTEGER,
    sleep_score INTEGER, sleep_total_min INTEGER, deep_min INTEGER,
    light_min INTEGER, rem_min INTEGER, awake_min INTEGER,
    nap_min INTEGER, naps INTEGER, sleep_need_min INTEGER,
    sleep_start TEXT, sleep_end TEXT,
    hrv_night REAL, hrv_weekly REAL, hrv_status TEXT,
    fitness_age INTEGER, vo2max REAL,
    weight_kg REAL, body_fat_pct REAL, muscle_kg REAL, water_pct REAL,
    synced_at TEXT, raw TEXT
);
CREATE TABLE IF NOT EXISTS activities (
    activity_id TEXT PRIMARY KEY,
    date TEXT, start_ts TEXT, type TEXT, name TEXT,
    duration_s REAL, distance_m REAL, avg_hr REAL, max_hr REAL,
    calories REAL, load REAL, aerobic_te REAL, anaerobic_te REAL,
    pace_s_km REAL, ascent REAL, source TEXT, raw TEXT,
    row_metrics TEXT
);
CREATE INDEX IF NOT EXISTS idx_act_date ON activities(date);
CREATE TABLE IF NOT EXISTS coach_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT, created_at TEXT, source TEXT, text TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS activity_detail (
    activity_id TEXT PRIMARY KEY,
    fetched_at TEXT,
    cad_avg REAL, cad_max REAL, stride_cm REAL,
    payload TEXT
);
-- 官方成绩：手表记的是「按表起停」，组委会记的是枪声/净成绩，
-- 两者能差半分钟到一分钟。PB 与复盘要以组委会成绩为准，所以单独存一份。
CREATE TABLE IF NOT EXISTS race_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT, event TEXT, bib TEXT, activity_id TEXT,
    gun_s REAL, net_s REAL, distance_km REAL, target_s REAL,
    note TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_race_date ON race_results(date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_race_key ON race_results(date, event);
-- 组上报队列：断网时先落这里，下次前台补传。
-- 同组只保留最新一批——上报发的是「最近 N 天全量」，新的那批包含旧的，
-- 留着旧批次只会让同一批数字发两遍。
CREATE TABLE IF NOT EXISTS group_outbox (
    group_id INTEGER PRIMARY KEY,
    payload  TEXT NOT NULL,
    tries    INTEGER NOT NULL DEFAULT 0,
    next_at  INTEGER NOT NULL DEFAULT 0
);
-- 探索徽章的 500 m 网格账本。只在本机算，只把「本周新增几格」这个数字
-- 上报给小组——格子 ID 不出手机（见 docs/用户组设计.md 11.5）。
CREATE TABLE IF NOT EXISTS explore_grid (
    cell       TEXT PRIMARY KEY,      -- "纬度格:经度格"
    first_seen TEXT NOT NULL,         -- 第一次跑进这一格的日期
    first_act  TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS explore_seen (
    activity_id TEXT PRIMARY KEY      -- 已经扫过轨迹的活动，避免重复计算
);
-- 疼痛记录：跑完顺手记一笔（1–5 分 + 部位）。
-- 只在本机存，不随小组上报——疼痛是身体隐私，和探索格子同一档。
CREATE TABLE IF NOT EXISTS pain (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id TEXT NOT NULL DEFAULT '',
    date        TEXT NOT NULL,
    km          REAL,                      -- 痛在哪个公里段；全程痛就留空
    score       INTEGER NOT NULL,          -- 1 隐痛 … 5 疼得跑不动
    site        TEXT NOT NULL DEFAULT '',  -- 膝 / 胫骨 / 跟腱 / 足底 / 髋 / 腰 / 肩背 / 其他
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_pain_date ON pain(date);
CREATE INDEX IF NOT EXISTS idx_pain_act ON pain(activity_id);
"""

# 数据健康账本（source_health）：DDL 只有一份，放在 fetch.py — 渲染 / 同步子进程
# 直接调 fetch 时也会按它建表；这里拼进来保证 Store 建库时表就在。
SCHEMA = SCHEMA + SOURCE_HEALTH_DDL
# 记忆层三张表（user_profile / decision_log / decision_feedback）：DDL 只有一份，
# 放在 memory.py；单独调用 memory 时也会按它建表，这里拼进来保证 Store 建库时就在。
SCHEMA = SCHEMA + MEMORY_DDL


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # timeout=20：同步在后台线程写、看板/计划同时在读，5 秒默认值不够。
        # 真机日志里成片的 `OperationalError: database is locked` 就是这个问题
        # （coros_sync 与 plan:local 抢同一把写锁）。SQLite 会自己重试，
        # 不用上 WAL——WAL 会在主库旁多出 -wal/-shm，导出数据包时容易漏。
        self.conn = sqlite3.connect(str(self.path), timeout=20)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout = 20000")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """结构升级：缺列就补，最后把结构版本记进 `PRAGMA user_version`。

        以前只有逐列探测、没有版本号：能补列，但没人知道这个库升到哪一步，
        以后要改表就只能继续 PRAGMA 全表扫。从 1.0 起 user_version 是账本，
        新增列/表直接按版本分支写，别再堆 if。

        幂等：跑过就 return，老库（user_version = 0）先补齐再记账。
        """
        cur = int(self.conn.execute("PRAGMA user_version").fetchone()[0] or 0)
        if cur >= SCHEMA_VERSION:
            return
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(daily)")}
        for c in ("nap_min", "naps", "sleep_need_min"):
            if c not in have:
                self.conn.execute(f"ALTER TABLE daily ADD COLUMN {c} INTEGER")
        # 体重 / 体成分由 body 表按日回填（见 body.fill_daily），不参与 sync 的 upsert：
        # DAILY_COLS 里刻意没有这四列，否则每天同步会用 None 把体重抹掉。
        for c in ("weight_kg", "muscle_kg"):
            if c not in have:
                self.conn.execute(f"ALTER TABLE daily ADD COLUMN {c} REAL")
        for c in ("body_fat_pct", "water_pct"):
            if c not in have:
                self.conn.execute(f"ALTER TABLE daily ADD COLUMN {c} REAL")
        # 身体电量「当前值」与当日曲线：daily summary 里的 bb_high 是全天最高，
        # 一天里只有早上那一次值，看板上它永远不动。这三列由 live.py 每次出图前
        # 实时回填（不放进 DAILY_COLS，避免 sync 的 upsert 用 None 抹掉）。
        if "bb_now" not in have:
            self.conn.execute("ALTER TABLE daily ADD COLUMN bb_now INTEGER")
        if "bb_now_at" not in have:
            self.conn.execute("ALTER TABLE daily ADD COLUMN bb_now_at TEXT")
        if "bb_series" not in have:
            self.conn.execute("ALTER TABLE daily ADD COLUMN bb_series TEXT")
        # 高驰的「恢复程度」：0-100 的实时恢复百分比，用途等价于佳明的身体电量。
        # 佳明没有这个字段，保持 NULL；upsert merge 模式下不会互相抹掉。
        if "recovery" not in have:
            self.conn.execute("ALTER TABLE daily ADD COLUMN recovery INTEGER")
        # 活动数据源（garmin/coros）：出图时按它决定抓哪家的明细，别弹错登录框。
        # 旧库行保持 NULL，读取端按 garmin 处理（那些行本来就是佳明同步下来的）。
        have_act = {r[1] for r in self.conn.execute("PRAGMA table_info(activities)")}
        if "source" not in have_act:
            self.conn.execute("ALTER TABLE activities ADD COLUMN source TEXT")
        if "row_metrics" not in have_act:
            self.conn.execute("ALTER TABLE activities ADD COLUMN row_metrics TEXT")
        if cur < 8:
            self._backfill_activity_row_metrics()
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self.conn.commit()

    def _apply_row_metrics(self, activity_id: str, rm) -> None:
        """把一份明细 row_metrics 回写到 activities（JSON + 已建列）。

        写入路径和历史迁移共用，避免「打开详情后写一份、老库迁移只写半份」。
        """
        if isinstance(rm, str):
            try:
                rm = json.loads(rm)
            except (ValueError, TypeError):
                rm = None
        if not isinstance(rm, dict):
            return
        clean = {k: v for k, v in rm.items() if v is not None}
        if not clean:
            return
        sets, vals = [], []
        for col in ACTIVITY_METRIC_COLS:
            if clean.get(col) is not None:
                sets.append(f"{col}=?")
                vals.append(clean[col])
        sets.append("row_metrics=?")
        vals.append(json.dumps(clean, ensure_ascii=False))
        vals.append(str(activity_id))
        self.conn.execute(
            f"UPDATE activities SET {','.join(sets)} WHERE activity_id=?", vals
        )

    def _backfill_activity_row_metrics(self) -> None:
        """老库：把 activity_detail.payload 里的 row_metrics 回填到 activities 行。

        历史预览、看板、照片海报都从 activities 行读，回填后无需逐条查明细即可
        与活动卡分享保持一致。优先用 JSON1（只取一小段），不可用时再逐个解析。
        """
        sub = ("SELECT json_extract(d.payload, '$.row_metrics') FROM activity_detail d "
               "WHERE d.activity_id = activities.activity_id")
        sets = [f"row_metrics = ({sub})"]
        for col in ACTIVITY_METRIC_COLS:
            sets.append(
                f"{col} = COALESCE((SELECT json_extract(d.payload, '$.row_metrics.{col}') "
                "FROM activity_detail d WHERE d.activity_id = activities.activity_id), "
                f"{col})"
            )
        try:
            self.conn.execute(
                "UPDATE activities SET " + ", ".join(sets) +
                " WHERE row_metrics IS NULL AND EXISTS ("
                " SELECT 1 FROM activity_detail d"
                " WHERE d.activity_id = activities.activity_id)"
            )
            return
        except Exception:
            pass
        try:
            rows = self.conn.execute(
                "SELECT d.activity_id, d.payload FROM activity_detail d "
                "JOIN activities a ON a.activity_id = d.activity_id "
                "WHERE a.row_metrics IS NULL"
            ).fetchall()
            for r in rows:
                try:
                    pay = json.loads(r["payload"] or "{}")
                except Exception:
                    continue
                rm = pay.get("row_metrics") if isinstance(pay, dict) else None
                if isinstance(rm, dict) and rm:
                    self._apply_row_metrics(str(r["activity_id"]), rm)
        except Exception:
            pass

    # ---------- 写入 ----------
    def upsert_daily(self, row: dict, merge: bool = False,
                     commit: bool = True) -> None:
        """`merge=True` 只更新非 None 的列（高驰/佳明双源共用 daily 表时，
        一边缺的字段不能把另一边写过的值抹成 NULL）。Garmin 全量同步仍走
        默认的整行覆盖，保证同源重拉时删掉的字段也会被清掉。

        **高驰优先**：如果这天已经写过高驰的数据（raw 里带 rhr），佳明的整行
        覆盖会降级成「只填空值」。原因是两条同步链路语义不同——高驰走 merge、
        佳明走整行覆盖，谁后跑谁说了算；用户先同步高驰再同步佳明时，静息心率
        会被佳明的值顶掉，看起来像「用错了数据源」。既然高驰是这位用户的主
        设备，就以它为准。
        """
        data = {k: row.get(k) for k in DAILY_COLS}
        if isinstance(data.get("raw"), (dict, list)):
            data["raw"] = json.dumps(data["raw"], ensure_ascii=False)
        fill_only = False
        if not merge and self._day_from_coros(str(data.get("date") or "")):
            # 已有高驰数据：只补它没给的列，**不覆盖**它给过的
            merge = fill_only = True
        if merge:
            cols = [c for c in DAILY_COLS if data.get(c) is not None]
            if not cols:
                return
            cols = list(dict.fromkeys(["date"] + cols))
            if fill_only:
                # COALESCE 顺序反过来才是「现有值优先」：
                # COALESCE(当前, 新来) —— 有值就留着，空的才填。
                sets = [f"{c}=COALESCE({c}, excluded.{c})" for c in cols if c != "date"]
            else:
                sets = [f"{c}=COALESCE(excluded.{c}, {c})" for c in cols if c != "date"]
            ph = ",".join("?" * len(cols))
            self.conn.execute(
                f"INSERT INTO daily ({','.join(cols)}) VALUES ({ph}) "
                f"ON CONFLICT(date) DO UPDATE SET {','.join(sets)}",
                [data[c] for c in cols],
            )
            if commit:
                self.conn.commit()
            return
        cols = ",".join(DAILY_COLS)
        ph = ",".join("?" * len(DAILY_COLS))
        updates = ",".join(f"{c}=excluded.{c}" for c in DAILY_COLS if c != "date")
        self.conn.execute(
            f"INSERT INTO daily ({cols}) VALUES ({ph}) "
            f"ON CONFLICT(date) DO UPDATE SET {updates}",
            [data[c] for c in DAILY_COLS],
        )
        if commit:
            self.conn.commit()

    def upsert_dailies(self, rows: list[dict], merge: bool = False) -> None:
        """批量写日汇总：一条事务提交一次。

        手机上每行 commit 都是一次 fsync；高驰一次区间 90 天、佳明补历史
        一天一行，逐行提交会把纯 I/O 的时间拖成分钟级。
        """
        try:
            for r in rows or []:
                self.upsert_daily(r, merge=merge, commit=False)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def set_weight(self, date: str, kg: float, body_fat: float | None = None,
                   fill_only: bool = True) -> None:
        """只写体重（+体脂）这一列。

        为什么要单独一个口：`DAILY_COLS` **刻意不含** weight_kg/body_fat_pct
        ——日汇总接口根本不给这几列，整行覆盖会把 App 同步来的体重抹成 NULL。
        所以体重只能走这条窄通道：只碰这两列，能选「只填空值」。
        """
        day = str(date or "")[:10]
        if not day or not kg:
            return
        cols = ["date", "weight_kg"]
        vals: list = [day, float(kg)]
        sets = ["weight_kg=%s" % ("COALESCE(weight_kg, excluded.weight_kg)"
                                  if fill_only else "excluded.weight_kg")]
        if body_fat is not None:
            cols.append("body_fat_pct")
            vals.append(float(body_fat))
            sets.append("body_fat_pct=%s" % (
                "COALESCE(body_fat_pct, excluded.body_fat_pct)"
                if fill_only else "excluded.body_fat_pct"))
        ph = ",".join("?" * len(cols))
        try:
            self.conn.execute(
                f"INSERT INTO daily ({','.join(cols)}) VALUES ({ph}) "
                f"ON CONFLICT(date) DO UPDATE SET {','.join(sets)}", vals)
            self.conn.commit()
        except sqlite3.OperationalError:
            # 老库没有 weight_kg 列（_ensure 会补，但这里兜一次）
            self.conn.rollback()
            raise

    def _day_from_coros(self, day: str) -> bool:
        """这一天在库里是不是高驰写的（高驰的 raw 里必然有 rhr 键）。"""
        if not day:
            return False
        try:
            cur = self.conn.execute(
                "SELECT raw FROM daily WHERE date=?", (day,)).fetchone()
        except Exception:      # noqa: BLE001 - 老库没这张表时不该让同步挂掉
            return False
        if not cur:
            return False
        return '"rhr"' in str(cur["raw"] or "")
    def upsert_activity(self, row: dict, commit: bool = True) -> None:
        data = {k: row.get(k) for k in ACT_COLS}
        data["activity_id"] = str(data["activity_id"])
        if isinstance(data.get("raw"), (dict, list)):
            data["raw"] = json.dumps(data["raw"], ensure_ascii=False)
        cols = ",".join(ACT_COLS)
        ph = ",".join("?" * len(ACT_COLS))
        updates = []
        for c in ACT_COLS:
            if c == "activity_id":
                continue
            if c in ACTIVITY_METRIC_COLS:
                # 已缓存明细的指标以 row_metrics 为准，列表增量重拉不能把
                # 回写过的原生均值/最大心率又盖回旧口径。
                updates.append(
                    f"{c}=CASE WHEN row_metrics IS NOT NULL THEN {c}"
                    f" ELSE excluded.{c} END"
                )
            else:
                updates.append(f"{c}=excluded.{c}")
        self.conn.execute(
            f"INSERT INTO activities ({cols}) VALUES ({ph}) "
            f"ON CONFLICT(activity_id) DO UPDATE SET {','.join(updates)}",
            [data[c] for c in ACT_COLS],
        )
        if commit:
            self.conn.commit()

    def upsert_activities(self, rows: list[dict]) -> None:
        """批量写活动：一条事务提交一次（逐行 commit 在高驰 400 条/次时会拖死）。"""
        try:
            for r in rows or []:
                self.upsert_activity(r, commit=False)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def add_note(self, text: str, date: str | None = None, source: str = "agent") -> None:
        self.conn.execute(
            "INSERT INTO coach_notes (date, created_at, source, text) VALUES (?,?,?,?)",
            (date or time.strftime("%Y-%m-%d"), time.strftime("%Y-%m-%d %H:%M"), source, text),
        )
        self.conn.commit()

    # ---------- 赛事成绩 ----------
    def add_race_result(self, date: str, event: str, net_s: float | None = None,
                        gun_s: float | None = None, distance_km: float | None = None,
                        bib: str = "", activity_id: str = "", target_s: float | None = None,
                        note: str = "") -> int:
        """录入一场比赛的官方成绩。同一日期重复录入会覆盖，避免复盘时读到旧值。"""
        self.conn.execute(
            "INSERT INTO race_results (date, event, bib, activity_id, gun_s, net_s,"
            " distance_km, target_s, note, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(date, event) DO UPDATE SET"
            " bib=excluded.bib, activity_id=excluded.activity_id, gun_s=excluded.gun_s,"
            " net_s=excluded.net_s, distance_km=excluded.distance_km,"
            " target_s=excluded.target_s, note=excluded.note",
            (date, event, bib, activity_id, gun_s, net_s, distance_km, target_s,
             note, time.strftime("%Y-%m-%d %H:%M")),
        )
        self.conn.commit()
        row = self.conn.execute(
            "SELECT id FROM race_results WHERE date=? AND event=?", (date, event)
        ).fetchone()
        return int(row["id"]) if row else 0

    def race_result(self, date: str, event: str | None = None) -> dict | None:
        if event:
            row = self.conn.execute(
                "SELECT * FROM race_results WHERE date=? AND event=?", (date, event)
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM race_results WHERE date=? ORDER BY id DESC LIMIT 1", (date,)
            ).fetchone()
        return dict(row) if row else None

    def race_results(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM race_results ORDER BY date DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def personal_bests(self) -> list[dict]:
        """按赛事名取每场最好成绩（净成绩优先，其次枪声）。"""
        best: dict[str, dict] = {}
        for r in self.race_results(limit=200):
            key = r.get("event") or ""
            t = r.get("net_s") or r.get("gun_s")
            if not t:
                continue
            if key not in best or t < (best[key].get("net_s") or best[key].get("gun_s") or 1e9):
                best[key] = r
        return sorted(best.values(), key=lambda x: x.get("net_s") or x.get("gun_s") or 1e9)

    def save_detail(self, activity_id: str, payload: dict, fetched_at: str | None = None) -> None:
        sm = payload.get("summary") or {}
        self.conn.execute(
            "INSERT INTO activity_detail (activity_id, fetched_at, cad_avg, cad_max, stride_cm, payload)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(activity_id) DO UPDATE SET"
            " fetched_at=excluded.fetched_at, cad_avg=excluded.cad_avg, cad_max=excluded.cad_max,"
            " stride_cm=excluded.stride_cm, payload=excluded.payload",
            (
                str(activity_id),
                fetched_at or time.strftime("%Y-%m-%d %H:%M:%S"),
                sm.get("cad_avg"), sm.get("cad_max"), sm.get("stride_avg"),
                json.dumps(payload, ensure_ascii=False),
            ),
        )
        # 明细 summary 的 row_metrics 是设备原生口径（平均速度、最大心率等）。
        # 落明细时整包回写 activities.row_metrics 和对应列；之后历史预览/
        # 看板/分享都先经 sports.merged_row，口径只有一份。
        rm = payload.get("row_metrics") or {}
        if isinstance(rm, dict) and rm:
            self._apply_row_metrics(activity_id, rm)
        self.conn.commit()

    def get_detail(self, activity_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT payload FROM activity_detail WHERE activity_id=?", (str(activity_id),)
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def get_activity(self, activity_id: str | None = None, date: str | None = None) -> dict | None:
        if activity_id:
            row = self.conn.execute(
                "SELECT * FROM activities WHERE activity_id=?", (str(activity_id),)
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM activities WHERE date=? ORDER BY duration_s DESC LIMIT 1", (date,)
            ).fetchone()
        return self._activity_effective(row) if row else None

    # ---------- 疼痛记录 ----------
    def save_pain(self, date: str, score: int, site: str = "", km: float | None = None,
                  note: str = "", activity_id: str = "") -> int:
        """记一笔疼痛。分数夹在 1–5，`date` 为空时用今天。"""
        import time as _t

        day = str(date or "")[:10] or _t.strftime("%Y-%m-%d")
        try:
            sc = int(score)
        except (TypeError, ValueError):
            raise ValueError("疼痛分数必须是 1–5 的整数")
        sc = max(1, min(5, sc))
        cur = self.conn.execute(
            "INSERT INTO pain (activity_id,date,km,score,site,note,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (str(activity_id or ""), day,
             float(km) if km not in (None, "") else None, sc,
             str(site or "")[:12], str(note or "")[:200],
             _t.strftime("%Y-%m-%d %H:%M")))
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def pains(self, start: str | None = None, end: str | None = None,
              activity_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM pain WHERE 1=1"
        args: list = []
        if start:
            sql += " AND date>=?"
            args.append(start)
        if end:
            sql += " AND date<=?"
            args.append(end)
        if activity_id:
            sql += " AND activity_id=?"
            args.append(str(activity_id))
        sql += " ORDER BY date DESC, id DESC"
        return [dict(r) for r in self.conn.execute(sql, args)]

    def pain_days(self, start: str, end: str) -> dict[str, int]:
        """日期 → 当天最高分。月历角标只要这一个数字。"""
        out: dict[str, int] = {}
        for r in self.conn.execute(
                "SELECT date, MAX(score) AS s FROM pain WHERE date>=? AND date<=? "
                "GROUP BY date", (start, end)):
            out[str(r["date"])] = int(r["s"] or 0)
        return out

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        self.conn.commit()

    # ---------- 读取 ----------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def day(self, date: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM daily WHERE date=?", (date,)).fetchone()
        return dict(row) if row else None

    def days(self, start: str, end: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM daily WHERE date BETWEEN ? AND ? ORDER BY date", (start, end)
        ).fetchall()
        return [dict(r) for r in rows]

    def recent_days(self, n: int = 30, end: str | None = None) -> list[dict]:
        end = end or time.strftime("%Y-%m-%d")
        rows = self.conn.execute(
            "SELECT * FROM daily WHERE date<=? ORDER BY date DESC LIMIT ?", (end, n)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    @staticmethod
    def _activity_effective(row) -> dict:
        """活动行 + 已落库的明细 row_metrics。

        所有 `Store.activities()` / `get_activity()` 的调用方拿到的都是同一份
        有效指标，历史预览与分享不会再一边用列表均值一边用明细均值。
        """
        try:
            from .sports import merged_row

            return merged_row(dict(row))
        except Exception:
            return dict(row)

    def activities(self, start: str, end: str, *, dedupe: bool = True) -> list[dict]:
        """区间内的活动。

        `dedupe` 默认开着：同一次跑步可能被佳明和高驰各记一条，列表、跑量、
        训练负荷都不该算两次。判定规则见 `dedupe.py`（只跨源判、同源永不合并）。
        """
        rows = self.conn.execute(
            "SELECT * FROM activities WHERE date BETWEEN ? AND ? ORDER BY date DESC, start_ts DESC",
            (start, end),
        ).fetchall()
        out = [self._activity_effective(r) for r in rows]
        if dedupe and len(out) > 1:
            from . import dedupe as DD

            out = DD.dedupe(out)
        return out

    def latest_note(self) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM coach_notes ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def note_for(self, date: str) -> dict | None:
        """指定日期最新的一条点评。

        以前看板取的是「库里最后一条」，翻历史日期时会看到别的日子的点评——
        看 11-03 的看板却显示今天的结论，比没有点评更容易误导。
        """
        row = self.conn.execute(
            "SELECT * FROM coach_notes WHERE date = ? ORDER BY id DESC LIMIT 1",
            (date,),
        ).fetchone()
        return dict(row) if row else None

    def notes(self, limit: int = 5) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM coach_notes ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        d = self.conn.execute(
            "SELECT COUNT(*) c, MIN(date) a, MAX(date) b FROM daily"
        ).fetchone()
        # 活动数按去重后算，但单源时直接 COUNT(*)：
        # 为了一个数字扫全表 + 去重，会让每次切页都白白多花几十到几百毫秒
        src_n = self.conn.execute(
            "SELECT COUNT(DISTINCT COALESCE(source,'garmin')) FROM activities"
        ).fetchone()[0]
        a = (self.conn.execute("SELECT COUNT(*) c FROM activities").fetchone()["c"]
             if src_n <= 1 else len(self.activities("0000-01-01", "9999-12-31")))
        return {
            "days": d["c"], "first": d["a"], "last": d["b"],
            "activities": a,
            "path": str(self.path),
        }
