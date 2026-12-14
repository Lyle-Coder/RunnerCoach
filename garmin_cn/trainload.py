"""训练负荷 → 属性：把真实跑步数据换算成模型数值。

这一层是「日常跑步如何影响模型」的唯一入口。口径与
`preview/rankrun/model.html` 的公式**逐项对齐**，所以在模拟器里拖滑块的
结果，和拿真实数据算出来的结果，是同一套东西。

三层，和设计文档第四节一致：

    负荷   TL   = 跑量 × 强度系数 × 地形系数
    收益   gain = 1 − e^(−TL/55)                     ← 饱和
    属性   attr = 100 × gain × 配方(强度分布)          ← 每条线配方不同

强度系数不靠猜：逐点心率按 LTHR 切三段（轻松 / 阈值 / 间歇），按**时间**
加权。没有心率的活动按「整段都算轻松」处理——宁可低估，也不瞎估
（低估会让人想多跑，高估会让人以为练够了）。

不只跑步。**骑行和力量也算训练**，但折算系数不同：

    骑行  1 小时 ≈ 跑步 9 km 的有氧刺激            × 0.70 专项折扣
    其他  1 小时 ≈ 跑步 7 km（球类/游泳/划船）      × 0.45 专项折扣
    力量  按「40 分钟一堂课 = 1 单位」计，走**独立通道**

为什么骑行要打折：它对心肺的刺激是够的，但没有跑步的离心冲击负荷，对
「跑步经济性 / 下坡耐受 / 抗掉速」的转化只有七成左右。折扣不是惩罚，
是不想让一次 40 分钟的骑行看起来像 10 km 跑。

力量更特殊，它**不进有氧负荷**：练力量不会让马拉松配速变快，但会让
冲刺、跑姿维持、抗疲劳变好。所以它是一个并列的加性通道（见 `STR_*`），
而不是换算成公里塞进 CTL——那样 40 分钟深蹲会被算成 5 km，耐力和爆发
一起虚高，两头都不对。

多周累积用**训练冲量模型**（Banister 的 CTL/ATL），不是逐周线性累加：

    CTL_t = CTL_{t-1} + (TL_t − CTL_{t-1}) / 42     ← 42 天，长期体能（日均）
    ATL_t = ATL_{t-1} + (TL_t − ATL_{t-1}) / 7      ← 7 天，近期疲劳（日均）
    ACWR  = ATL / CTL

⚠️ 单位坑：CTL/ATL 是**日均**负荷，而 `gain = 1 − e^(−TL/55)` 的 55 是按
**周负荷**标定的（model.html 里 D 就是周跑量）。直接把日均喂进去，属性会被
压小 7 倍（实测 178 次跑步只算出耐力 10 分）。所以进公式前先 ×7。

**停训怎么掉**：42 天常数直接衰减是不对的——停两周就掉 28%，现实里没人
这样掉。运动科学的实测是（Mujika & Padilla 2000、Coyle 1984）：

    停 2 周   −3~6%      血浆容量略降，VO2max 基本稳住
    停 4 周   −6~10%     线粒体酶活性开始掉（半衰期 ~12 天）
    停 6 周   −10~14%
    停 3 月   −20~25%    毛细血管密度才明显下降
    停半年    接近训练前，但结构性适应仍留一部分

所以用「7 天窗口缓冲 + 慢指数 + 地板」拟合（`keep_*` 函数），并且**神经
通道比有氧通道掉得慢**：力量 8–12 周才明显掉，有氧 4 周就开始掉。这也是
现实里「停训后耐力先没了、冲刺还在」的原因。

用法：

    python -m garmin_cn.trainload                 # 人看的
    python -m garmin_cn.trainload --json          # 给页面用的
    python -m garmin_cn.trainload --weeks 20      # 看更长的历史
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

# ---- 与 model.html 一致的常量。改这里必须同步改模拟器，否则两边对不上 ----
K_EASY, K_THR, K_IT = 1.0, 1.4, 1.9      # 强度系数
SAT = 55.0                                # gain = 1 − e^(−TL/55)
CTL_DAYS = 42.0                           # 长期体能时间常数
ATL_DAYS = 7.0                            # 近期疲劳
# 太短的活动是热身/测试（本机就有 0.1 km / 2 分钟的记录），
# 计进跑量会把「每公里强度」放大到离谱，所以单独挡掉。
MIN_KM = 0.6
MIN_SEC = 180
HISTORY_WEEKS = 16                        # 至少留 4 个 42 天常数才收敛
# 逐点心率只读最近这么多天。更老的详情对 42 天常数已无影响，
# 但每一场都要开一次 SQLite——三千条历史会把这层拖到几十秒。
DETAIL_DAYS = 150

# ---- 交叉训练折算。改这里必须同步改 model.html 的说明 ----
BIKE_EQ_KM_H = 9.0      # 骑行 1 小时 ≈ 跑步 9 km 的有氧刺激
BIKE_XFER = 0.70        # 但只有七成能转化到跑步专项
CROSS_EQ_KM_H = 7.0     # 球类 / 游泳 / 划船 1 小时 ≈ 7 km
CROSS_XFER = 0.45
MIN_XC_MIN = 12         # 12 分钟以内算通勤/热身，不计

# ---- 力量通道。单位：40 分钟一堂中等强度课 = 1.0 ----
STR_UNIT_MIN = 40.0
STR_SAT = 9.0           # 力量负荷饱和常数（约 5 周的量吃满）
STR_MIN = 8             # 8 分钟以内不算
# 力量对四条线的加性上限（有氧底子越好，转化越充分）
STR_BURST = 22.0
STR_STABLE = 9.0
STR_FADE = 3.0

# ---- 停训衰减。见模块 docstring 里的实测表 ----
KEEP_BAND = 0.55        # 周负荷 ≥ 能力 55% → 视为维持
TAPER_BAND = 0.15       # 15%–55% → 减量期，能力基本保持
TAPER_DAYS = 120.0      # 减量期向低负荷靠拢的时间常数
REG_AERO = 42.0         # 复训后有氧回满的时间常数
REG_NEURO = 28.0        # 神经/力量恢复更快（肌肉记忆）
DET_AERO_MAX = 0.44     # 完全停训最多掉 44%
DET_AERO_TAU = 110.0
DET_NEURO_MAX = 0.30    # 神经通道最多掉 30%，且慢一倍
DET_NEURO_TAU = 220.0
DET_SETTLE = 7          # 7 天滚动窗口自带缓冲，这几天不罚
RISK_BASE = 0.03        # 再怎么养着，也有一点基础风险

_RUN_TYPES = {"running", "trail_running", "treadmill_running", "track_running",
              "indoor_running", "obstacle_run", "ultra_run", "virtual_run"}
_BIKE_TYPES = {"cycling", "indoor_cycling", "road_biking", "mountain_biking",
               "gravel_cycling", "cyclocross", "e_bike_fitness", "virtual_ride"}
# 力量：健身房类都算。`indoor_cardio` 是高驰 400/401 的兜底类型，实测就是器械/力量。
_STR_TYPES = {"strength_training", "indoor_cardio", "indoor_climbing"}

# 其他项目：**(1 小时等效几公里跑, 转化率)**。
# 转化率是「这项能力有多少能用在马拉松上」，不是强度——篮球比慢跑累得多，
# 但它对跑姿和配速感的贡献不到一半。瑜伽几乎不转化，但也不该当零（恢复性训练
# 对连贯性有作用），所以给一个很低的值而不是删掉。
_CROSS_TYPES: dict[str, tuple[float, float]] = {
    "hiking": (7.0, 0.65),            # 负重走，对越野跑转化最好
    "swimming": (7.0, 0.45), "lap_swimming": (7.0, 0.45),
    "open_water_swimming": (7.0, 0.45),
    "rowing": (7.5, 0.45), "indoor_rowing": (7.5, 0.45), "kayaking": (6.5, 0.40),
    "basketball": (7.0, 0.45), "soccer": (7.5, 0.45), "tennis": (6.0, 0.40),
    "badminton": (6.0, 0.40), "boxing": (7.0, 0.40),
    "hiit": (7.5, 0.45), "elliptical_trainer": (8.0, 0.50),
    "stair_climbing": (7.0, 0.45), "floor_climbing": (5.0, 0.35),
    "skiing": (6.0, 0.35), "cross_country_skiing": (9.0, 0.45),
    "walking": (3.0, 0.30),
    "yoga": (2.0, 0.15), "pilates": (3.0, 0.20),
}


def _zone(hr: float, lthr: float, hrmax: float, mult: float = 1.0) -> str | None:
    """心率落在哪一段。优先用 LTHR（实测阈值心率比最大心率可靠）。

    切点：LTHR 的 89% 以下 = 轻松；89%–100% = 阈值；超过 = 间歇。
    LTHR 175 / HRmax 190 的人，轻松 <156、阈值 156–176、间歇 >176。

    `mult` 是「同一个心率在别的项目里相当于几成强度」：骑行的阈值心率普遍
    比跑步低 5–10 bpm，所以要传 0.95，否则骑到吐血也只算轻松。
    """
    if not hr or hr <= 0:
        return None
    base = lthr if lthr and lthr > 0 else (hrmax * 0.90 if hrmax else 0)
    if not base:
        return None
    r = hr / (base * mult)
    if r < 0.89:
        return "easy"
    if r <= 1.005:
        return "thr"
    return "it"


def _keep(off: int, top: float, tau: float) -> float:
    """停训第 off 天的**保留率**。1.0 = 没掉，0.6 = 只剩六成。

    形状是 `1 − top·(1 − e^(−off/τ))`：前 7 天由滚动窗口兜着不罚，之后
    先慢后快地掉，最后停在 `1 − top` 的地板上（结构性适应不会掉光）。
    """
    o = max(0, off - DET_SETTLE)
    if o <= 0:
        return 1.0
    return 1.0 - top * (1.0 - math.exp(-o / tau))


def _keep_rate(off: int, top: float, tau: float) -> float:
    """第 off 天相对第 off−1 天掉了多少（0.004 = 掉了 0.4%）。

    衰减写成「每天乘 (1 − rate)」而不是「直接贴到曲线上」，这样即使中途
    恢复过几次，累积衰减也不会被一次算重。
    """
    a, b = _keep(max(0, off - 1), top, tau), _keep(off, top, tau)
    return 0.0 if a <= 0 else max(0.0, (a - b) / a)


def _regain(keep: float, reg: float) -> float:
    """复训后往上捞。掉得少就回得快，掉得多就回得慢。

    固定时间常数会让「掉 1%」也要 42 天才回满，一年攒几次就永远回不到 1.0；
    而「掉 30%」如果用同样快的时间常数，又等于把停训曲线抹掉了。
    所以按损失比例缩放：擦破皮几天就好，骨折要几个月。
    """
    loss = max(0.0, 1.0 - keep)
    if loss < 0.002:
        return 1.0
    span = reg * (0.15 + 0.85 * min(1.0, loss / 0.44))
    return keep + loss / max(2.0, span)


def _split_from_points(points: list, lthr: float, hrmax: float) -> dict | None:
    """逐点采样 → 三段的时间占比。断档和暂停（dt 太大）跳过。"""
    out = {"easy": 0.0, "thr": 0.0, "it": 0.0}
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        try:
            gap = float(b.get("t") or 0) - float(a.get("t") or 0)
        except (TypeError, ValueError):
            continue
        if gap <= 0 or gap > 30:          # 暂停 / 长时间断档
            continue
        z = _zone(a.get("hr"), lthr, hrmax)
        if z:
            out[z] += gap
    total = sum(out.values())
    if total < 60:                        # 有效心率不足 1 分钟，不算数
        return None
    return {k: v / total for k, v in out.items()}


class Snapshot:
    """一次结算的结果。字段都直接给页面用。"""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def settle(weeks: int = HISTORY_WEEKS, today: dt.date | None = None,
           cfg: dict | None = None, *, rows: list | None = None,
           detail=None) -> Snapshot:
    """读本地活动库，算出当前模型数值。全程不联网。

    `rows` / `detail` 只给测试用（`selftest` 里造各种用户，不碰真库）。
    """
    from . import sports

    today = today or dt.date.today()
    weeks = max(4, min(52, int(weeks)))
    # 至少回看 900 天：停训超过两年的人如果只读 154 天，历史整段掉出窗口，
    # 属性直接归零——那是 bug，不是「掉到地板」。
    look = max(weeks * 7 + 42, 900)
    start = today - dt.timedelta(days=look)

    prof = (cfg or sports.config()).get("sport_profiles", {}).get("run", {})
    hrmax = float(prof.get("max_hr") or 0)
    lthr = float(prof.get("lthr") or 0)

    if rows is None:
        from .appapi import DB
        from .store import Store

        store = Store(DB)
        rows = store.activities(start.isoformat(), today.isoformat())
        detail = store.get_detail
    use_detail = detail is not None
    # 逐点心率只读最近 150 天的：老数据对 42 天常数的 CTL 已经没有影响，
    # 但每一场都要开一次 SQLite，三千条历史会把结算拖到几十秒。
    detail_from = (today - dt.timedelta(days=DETAIL_DAYS)).isoformat()

    notes: list[str] = []
    daily_tl: dict[str, float] = {}
    daily_km: dict[str, float] = {}          # 只记跑步，风险/跑量口径不受影响
    daily_rtl: dict[str, float] = {}         # 只记跑步的负荷，受伤风险只看冲击负荷
    daily_str: dict[str, float] = {}         # 力量单位（40 分钟一堂 = 1）
    daily_xc: dict[str, float] = {}          # 交叉训练分钟
    win: list[tuple[str, float, dict]] = []  # (日期, 秒, 三段占比)，最后再汇总
    no_hr = 0
    short = 0
    skipped_kind = 0
    used: list[dict] = []
    detail_ok = 0
    n_run = n_bike = n_cross = n_str = 0
    str_units = 0.0

    for r in rows:
        typ = str(r.get("type") or "")
        day = str(r.get("date") or "")[:10]
        if not day or day > today.isoformat():   # 手工导入写错年份的常见形态
            continue
        try:
            sec = float(r.get("duration_s") or 0)
        except (TypeError, ValueError):
            sec = 0.0
        minute = sec / 60.0

        # ---------- 力量：独立通道，不进 TL ----------
        if typ in _STR_TYPES:
            if minute < STR_MIN:
                short += 1
                continue
            # 强度系数用平均心率相对 LTHR：0.5 → 0.75 折，0.65 → 0.99 折
            hr = r.get("avg_hr")
            r_hr = (hr / lthr) if (hr and lthr) else 0.55
            k_str = min(1.5, max(0.6, 0.75 + (r_hr - 0.5) * 1.6))
            unit = minute / STR_UNIT_MIN * k_str
            daily_str[day] = daily_str.get(day, 0.0) + unit
            str_units += unit
            n_str += 1
            used.append({"date": day, "km": 0.0, "tl": round(unit, 1),
                         "kind": "str", "k_int": round(k_str, 2),
                         "hr": hr, "ascent": 0,
                         "name": str(r.get("name") or "")[:24]})
            continue

        # ---------- 骑行 / 其他交叉：折算成等效公里进 TL ----------
        if typ in _BIKE_TYPES or typ in _CROSS_TYPES:
            if minute < MIN_XC_MIN:
                short += 1
                continue
            hours = minute / 60.0
            if typ in _BIKE_TYPES:
                eq, xfer, mult = BIKE_EQ_KM_H * hours, BIKE_XFER, 0.95
            else:
                per_h, xfer = _CROSS_TYPES[typ]
                eq, mult = per_h * hours, 0.90
            z = _zone(r.get("avg_hr"), lthr, hrmax, mult)
            k_int = {"easy": K_EASY, "thr": K_THR, "it": K_IT}.get(z, K_EASY)
            km_eq = eq * xfer
            tl = km_eq * k_int
            daily_tl[day] = daily_tl.get(day, 0.0) + tl
            daily_xc[day] = daily_xc.get(day, 0.0) + minute
            if typ in _BIKE_TYPES:
                n_bike += 1
            else:
                n_cross += 1
            used.append({"date": day, "km": 0.0, "tl": round(tl, 1),
                         "kind": "xc", "k_int": round(k_int, 2),
                         "hr": r.get("avg_hr"), "ascent": 0,
                         "name": str(r.get("name") or "")[:24]})
            continue

        # ---------- 跑步：原有路径 ----------
        if typ not in _RUN_TYPES:
            skipped_kind += 1
            continue
        km = (r.get("distance_m") or 0) / 1000.0
        if km < MIN_KM or sec < MIN_SEC:
            short += 1
            continue
        n_run += 1

        split = None
        if use_detail and day >= detail_from:
            try:
                payload = detail(r.get("activity_id")) or {}
                split = _split_from_points((payload.get("series") or {}).get("points") or [],
                                           lthr, hrmax)
                if split:
                    detail_ok += 1
            except Exception:                   # noqa: BLE001 详情坏了不该整轮失败
                split = None

        if not split:
            # 退化路径：只有平均心率 → 整段算一个区间；连心率都没有 → 全轻松
            z = _zone(r.get("avg_hr"), lthr, hrmax)
            if z:
                split = {"easy": 0.0, "thr": 0.0, "it": 0.0}
                split[z] = 1.0
            else:
                split = {"easy": 1.0, "thr": 0.0, "it": 0.0}
                no_hr += 1

        k_int = K_EASY * split["easy"] + K_THR * split["thr"] + K_IT * split["it"]
        # 地形：每 100 m 爬升 ≈ 0.8 km 平地（ITRA 的努力当量是 1.0 km，
        # 这里留点余量，因为下坡也有一段免费的）。早先写成 /1000，等于
        # 「每公里爬 50 m 只多 4%」——100 km 爬 5000 m 的越野和 104 km 平路
        # 同价，那对越野跑者是不公平的。
        per_km = (r.get("ascent") or 0) / max(0.1, km)
        k_ter = 1 + per_km / 100.0 * 0.8
        tl = km * k_int * k_ter

        daily_tl[day] = daily_tl.get(day, 0.0) + tl
        daily_km[day] = daily_km.get(day, 0.0) + km
        daily_rtl[day] = daily_rtl.get(day, 0.0) + tl
        used.append({"date": day, "km": round(km, 2), "tl": round(tl, 1),
                     "kind": "run", "k_int": round(k_int, 2),
                     "hr": r.get("avg_hr"),
                     "ascent": r.get("ascent") or 0,
                     "name": str(r.get("name") or "")[:24]})

        win.append((day, sec, split))

    if not used:
        if rows:
            notes.append(f"最近 {look // 30} 个月没有可用训练记录"
                         f"（跑步要 ≥0.6 km 且 ≥3 分钟，力量要 ≥8 分钟，"
                         f"骑行要 ≥12 分钟），模型按起点算")
        else:
            notes.append("还没有训练记录。跑起来之后，这里会自动有数值")

    # ---- 逐日推进 ----
    # ctl 仍是原来的日均 EMA（口径不变，ACWR 和报告全都不动），只在停训期
    # **冻结**——衰减已经全部交给 keep_*，两边都算一次就会变成「停两周掉三成」，
    # 那是 42 天常数的错觉，不是生理。
    ctl = atl = 0.0
    keep_aero = keep_neuro = 1.0
    off = 0                     # 连续「停训」天数（够不上减量线）
    tl_hist: dict[str, float] = {}
    d = start
    while d <= today:
        key = d.isoformat()
        tl = daily_tl.get(key, 0.0)
        tl_hist[key] = tl
        atl += (tl - atl) / ATL_DAYS
        # 最近 7 天滚动负荷：休息日不会被当成停训，也自带一周宽限
        wk7 = sum(tl_hist.get((d - dt.timedelta(days=i)).isoformat(), 0.0)
                  for i in range(7))
        cap = ctl * 7.0
        ratio = (wk7 / cap) if cap > 1.0 else 0.0

        # ctl 的目标取「最近 7 天窗口 / 7」而不是当天：稳态下两者相等，
        # 但按天推进会让「休息日」变成 −2.4% 的惩罚，完全停训的头一周
        # 会先按 42 天常数掉 7%，再被停训曲线接管——那不是生理，是取样假象。
        if cap <= 1.0 or ratio >= KEEP_BAND:
            ctl += (wk7 / 7.0 - ctl) / CTL_DAYS
            keep_aero = _regain(keep_aero, REG_AERO)
            keep_neuro = _regain(keep_neuro, REG_NEURO)
            off = 0
        elif ratio >= TAPER_BAND:
            # 减量期：赛前 taper 就是这个区间，能力基本保持
            ctl += (wk7 / 7.0 - ctl) / TAPER_DAYS
            keep_aero = _regain(keep_aero, REG_AERO)
            keep_neuro = _regain(keep_neuro, REG_NEURO)
            off = 0
        else:
            off += 1
            deficit = max(0.0, min(1.0, 1.0 - ratio / KEEP_BAND))
            keep_aero *= 1.0 - _keep_rate(off, DET_AERO_MAX, DET_AERO_TAU) * deficit
            keep_neuro *= 1.0 - _keep_rate(off, DET_NEURO_MAX, DET_NEURO_TAU) * deficit
        d += dt.timedelta(days=1)

    acwr = (atl / ctl) if ctl > 0.05 else 0.0
    ctl_w = ctl * 7.0
    aero_w = ctl_w * keep_aero
    neuro_w = ctl_w * keep_neuro

    # ---- 力量：指数核加权，不是硬窗口 ----
    # 用 42 天硬窗口的话，停训第 43 天力量会凭空归零；实际力量 8–12 周才
    # 明显掉。90 天核意味着「上个月练的」仍算七成。
    str_ctl = 0.0
    for k, v in daily_str.items():
        age = (today - dt.date.fromisoformat(k)).days
        str_ctl += v * math.exp(-max(0, age) / 90.0)
    lo42 = (today - dt.timedelta(days=42)).isoformat()
    n_str_42 = sum(1 for k in daily_str if k >= lo42)
    n_xc_42 = sum(1 for x in used if x["kind"] == "xc" and x["date"] >= lo42)
    xc_km_42 = 0.0
    for x in used:
        if x["kind"] == "xc" and x["date"] >= lo42:
            xc_km_42 += x["tl"] / max(0.5, x["k_int"])

    # ---- 强度分布（按时间加权，窗口锚定在**最后一个训练日**） ----
    # 锚在「今天」会出问题：停训三周后窗口里只剩零星几次，配方漂成「全轻松」，
    # 耐力反而往上跳。训练配方应该冻结在最后一次训练时的样子。
    last_day = max((d for d in daily_tl if daily_tl[d] > 0), default="")
    anchor = dt.date.fromisoformat(last_day) if last_day else today
    hi_day = (anchor - dt.timedelta(days=28)).isoformat()
    win_easy = win_thr = win_it = 0.0
    for day, sec, sp in win:
        if day < hi_day or day > last_day:
            continue
        win_easy += sp["easy"] * sec
        win_thr += sp["thr"] * sec
        win_it += sp["it"] * sec
    tot = win_easy + win_thr + win_it
    if tot > 0:
        share = {"easy": win_easy / tot, "thr": win_thr / tot, "it": win_it / tot}
    else:
        share = {"easy": 1.0, "thr": 0.0, "it": 0.0}

    # ---- 连续训练周数：稳定性的配方要用它（与 model.html 的 cont 一致） ----
    wk = today - dt.timedelta(days=today.weekday())
    week_tl: dict[str, float] = {}
    for i in range(52):
        lo = wk - dt.timedelta(days=7 * i)
        hi = lo + dt.timedelta(days=7)
        week_tl[lo.isoformat()] = sum(v for k, v in daily_tl.items()
                                      if lo.isoformat() <= k < hi.isoformat())
    cont_weeks = 0                     # 展示用：连着第几周
    for i in range(52):
        lo = (wk - dt.timedelta(days=7 * i)).isoformat()
        if week_tl[lo] < 5:
            break
        cont_weeks += 1
    # 进公式的 cont 用「最近 84 天有几天在训练」，不取「连续几周」——
    # 按周分桶会在每个周一掉一个台阶（稳定性每周断崖 1.8 点），而按天
    # 覆盖是连续的。48 天 = 每周 4 天，达到就算满分。
    lo84 = (today - dt.timedelta(days=84)).isoformat()
    active_days = sum(1 for k, v in daily_tl.items() if v > 0 and k >= lo84)
    # 地板 0.25：三个月不练，稳定性该掉，但不该掉到「从没跑过」的水平。
    # 身体记得怎么跑，只是没法在 35 km 处维持住。
    cont = 0.25 + 0.75 * min(1.0, active_days / 48.0)

    # ---- 属性：有氧 / 神经两条通道分开算，再叠力量 ----
    gain = 1 - math.exp(-aero_w / SAT) if aero_w > 0 else 0.0
    a = _attrs(aero_w, neuro_w, share, cont, str_ctl)
    end, pow_, sta, fad = a["endur"], a["burst"], a["stable"], a["fade"]
    bal = a["balance"]
    power = a["power"]

    # 本周跑量与受伤风险
    monday = today - dt.timedelta(days=today.weekday())
    week_km = sum(v for k, v in daily_km.items() if k >= monday.isoformat())
    # 风险看的是**负荷涨得多快**，不是跑了多少。老口径按绝对跑量算，
    # 让一个稳定跑了三年、每周 90 km 的人背着 40% 的受伤风险——那等于
    # 惩罚「练得多」，和红线 4 直接冲突。现在用「本周 / 前一周」的负荷增幅，
    # 绝对跑量只在每周 100 km 以上再加一点点。
    this7 = sum(v for k, v in daily_rtl.items()
                if k > (today - dt.timedelta(days=7)).isoformat())
    prev7 = sum(v for k, v in daily_rtl.items()
                if (today - dt.timedelta(days=14)).isoformat() < k
                <= (today - dt.timedelta(days=7)).isoformat())
    risk = _risk(this7, prev7, cont)

    # ---- 每周明细，给页面画曲线 ----
    weekly = []
    for i in range(weeks - 1, -1, -1):
        lo = monday - dt.timedelta(days=7 * i)
        hi = lo + dt.timedelta(days=7)
        kms = [v for k, v in daily_km.items() if lo.isoformat() <= k < hi.isoformat()]
        tls = [daily_tl.get((lo + dt.timedelta(days=n)).isoformat(), 0.0) for n in range(7)]
        sts = [daily_str.get((lo + dt.timedelta(days=n)).isoformat(), 0.0) for n in range(7)]
        xcs = [daily_xc.get((lo + dt.timedelta(days=n)).isoformat(), 0.0) for n in range(7)]
        weekly.append({"start": lo.isoformat(), "km": round(sum(kms), 1),
                       "tl": round(sum(tls), 1),
                       "str": round(sum(sts), 1), "xc": round(sum(xcs)),
                       "days": sum(1 for k in daily_km
                                   if lo.isoformat() <= k < hi.isoformat())})

    attrs = {"endur": round(end, 1), "burst": round(pow_, 1),
             "stable": round(sta, 1), "fade": round(fad, 1)}

    if used:
        notes += _advice(ctl_w, acwr, share, cont_weeks, risk, week_km,
                         off_days=off, keep=keep_aero, n_str=n_str_42,
                         n_xc=n_xc_42, str_load=str_ctl, n_run=n_run)

    return Snapshot(
        as_of=today.isoformat(), weeks=weeks,
        ctl=round(ctl, 1), ctl_week=round(ctl_w, 1), atl=round(atl, 1),
        acwr=round(acwr, 2),
        gain=round(gain, 3), shares={k: round(v, 3) for k, v in share.items()},
        attrs=attrs, power=round(power, 1), balance=round(bal, 3),
        risk=round(risk, 3), cont_weeks=cont_weeks,
        week_km=round(week_km, 1), weekly=weekly,
        activities=len(used), details=detail_ok,
        skipped_short=short, no_hr=no_hr,
        lthr=lthr, hrmax=hrmax, notes=notes,
        # ---- 新口径：停训与交叉训练 ----
        off_days=off, keep_aero=round(keep_aero, 3),
        keep_neuro=round(keep_neuro, 3),
        aero_w=round(aero_w, 1), neuro_w=round(neuro_w, 1),
        str_load=round(str_ctl, 2),
        str_gain=round(a["str_gain"], 3),
        n_str=n_str_42, n_str_all=n_str, n_run=n_run,
        n_bike=n_bike, n_cross=n_cross,
        xc_km=round(xc_km_42, 1),
    )


def _attrs(ctl_week: float, neuro_week: float, share: dict, cont: float,
           str_load: float = 0.0) -> dict:
    """负荷 + 强度分布 + 连续性 + 力量 → 四维属性。**纯函数**，不碰数据库也不联网。

    `ctl_week` 是有氧能力（已经乘过停训保留率），`neuro_week` 是神经肌肉能力
    （掉得慢，所以停训后往往比 `ctl_week` 高）。这样「停训后耐力先没了、
    冲刺还在」这件事在数值上是自然发生的，不需要额外规则。

    有氧那四条线仍然与 `preview/rankrun/model.html` 的 `model()` 逐项一致：
    同一组系数、同一个饱和常数。改这里必须同步改模拟器，否则「拖滑块」和
    「真实数据」会对不上。力量是并列的**加性**通道，model.html 里也有一份。
    """
    gain = 1 - math.exp(-ctl_week / SAT) if ctl_week > 0 else 0.0
    gain_n = 1 - math.exp(-neuro_week / SAT) if neuro_week > 0 else 0.0
    z2 = float(share.get("easy") or 0)
    thr = float(share.get("thr") or 0)
    it = float(share.get("it") or 0)

    # 力量：单独饱和。没有有氧底子时转化打折（力量不会凭空变成马拉松能力）
    sg = (1 - math.exp(-str_load / STR_SAT)) if str_load > 0 else 0.0
    support = 0.45 + 0.55 * gain        # 有氧越扎实，力量越能落到跑姿上

    end = 100 * gain * (0.72 * z2 + 0.34 * thr + 0.10 * it)
    pow_ = 100 * gain_n * (0.05 * z2 + 0.36 * thr + 0.86 * it) + STR_BURST * sg * support
    sta = 100 * (0.62 * gain_n + 0.38 * gain) * (0.15 + 0.22 * cont + 0.10 * z2) \
        + STR_STABLE * sg * support
    fad = 100 * gain * (0.18 + 0.45 * thr + 0.25 * it) + STR_FADE * sg * support

    end, pow_, sta, fad = (min(100.0, max(0.0, v)) for v in (end, pow_, sta, fad))
    mx, mn = max(end, pow_, sta, fad), min(end, pow_, sta, fad)
    bal = 1 - 0.25 * (mx - mn) / 100
    power = (end * 0.30 + pow_ * 0.25 + sta * 0.20 + fad * 0.25) * bal
    return {"endur": round(end, 1), "burst": round(pow_, 1),
            "stable": round(sta, 1), "fade": round(fad, 1),
            "balance": round(bal, 3), "power": round(power, 1),
            "gain": round(gain, 3), "str_gain": round(sg, 3)}


def _advice(ctl_week, acwr, share, cont_weeks, risk, week_km,
            off_days: int = 0, keep: float = 1.0,
            n_str: int = 0, n_xc: int = 0, str_load: float = 0.0,
            n_run: int = 1) -> list[str]:
    """把数字翻译成一句话。原则：只说「发生了什么」，不命令。

    ⚠️ 传进来的是**周负荷**（ctl_week），不是日均。早先这里收的是日均，
    `ctl > 20` 实际要求「每周 140」，结果「全是轻松跑」「不练力量」两条建议
    从来没出现过——不是没触发，是判据写错了量纲。
    """
    out = []
    if ctl_week < 7:
        # 分清「什么都没练」和「只练了力量」：后者已经能算出爆发，别让人以为白练
        if str_load >= 3:
            return ["有力量记录，但还没有有氧训练：爆发已经算出来了，"
                    "耐力和跑力要等跑量起来"]
        return ["有氧数据还太少（不到两周的量），模型先按起点算；"
                "再跑三四次就会稳定下来"]
    if off_days >= DET_SETTLE:
        out.append(f"已停训 {off_days} 天，有氧保留 {keep * 100:.0f}%"
                   f"（前两周几乎不掉，之后按 110 天的常数缓慢回落）")
    elif acwr > 1.5 and ctl_week >= 25:
        # 冷启动时 CTL 从 0 爬，前几周 ACWR 天然偏高，这时候报警只会吓退新人
        out.append(f"近 7 天负荷是 42 天均值的 {acwr:.1f} 倍，冲得太急，"
                   f"吸收会打折（上限 {int(_absorb(max(0, acwr - 1)) * 100)}%）")
    elif acwr < 0.8 and week_km > 0:
        out.append("最近一周负荷明显低于自己的长期水平，状态会慢慢回落（不是惩罚，是生理）")
    if share["it"] > 0.18:
        out.append(f"间歇占比 {share['it'] * 100:.0f}%，偏高；"
                   f"爆发长得快，但耐力那条线会落后")
    if share["easy"] > 0.95 and ctl_week > 20:
        out.append("几乎全是轻松跑：耐力涨得动，爆发和掉速基本不动")
    if cont_weeks >= 12:
        out.append(f"已连续训练 {cont_weeks} 周，稳定性吃满（cont=1.0）")
    if risk > 0.32:
        out.append(f"本周 {week_km:.0f} km，受伤风险 {risk * 100:.0f}%，"
                   f"加量建议压在 10% 以内")
    if n_str >= 4:
        out.append(f"最近 6 周力量课 {n_str} 次（走独立通道，直接抬爆发和稳定，不占跑量）")
    elif n_str == 0 and ctl_week > 20:
        out.append("最近没有力量课：爆发那条线只能靠间歇撑，涨得很慢")
    if n_run == 0 and n_xc > 0:
        out.append("还没有跑步记录：耐力是按骑行/交叉折算的，"
                   "跑量起来之后才准")
    elif n_xc >= 3:
        out.append(f"另有 {n_xc} 次骑行/交叉训练按转化率折算进有氧负荷"
                   f"（骑行七折、球类四成半——无冲击负荷，练不到跑步经济性）")
    return out


def _risk(this7: float, prev7: float, cont: float) -> float:
    """受伤风险。与 model.html 的 riskOfTL() 同一组系数。

    只看**负荷增幅**：稳定的高跑量不是风险，突然的跳量才是。老口径按绝对
    跑量算，让「每周稳定 90 km 的老手」和「从 20 km 暴涨到 90 km 的新手」
    背一样的风险，这是最得罪人的误判。

    绝对量还有一点点权重（每周 100 km 以上才启动），因为超长距离本身会
    积累微损伤；连续性 `cont` 高的人吸收能力更好，打七折。
    """
    if this7 <= 0:
        return 0.0                   # 这一周压根没跑，就没有跑步受伤风险（骑行不算冲击负荷）
    base = max(prev7, 20.0)          # 地板：上周太少时按 20 km 等效，否则「休息一周后复跑」会被判死刑
    acwr = this7 / base
    load = min(1.0, max(0.0, (acwr - 1.0) / 0.55))     # 涨 55% 封顶
    vol = min(1.0, max(0.0, (this7 - 100.0) / 80.0))
    raw = 0.78 * load + 0.22 * vol
    return min(0.95, RISK_BASE + 0.52 * raw * (1 - 0.35 * min(1.0, cont)))


def _absorb(growth: float) -> float:
    """过载吸收率，与 model.html 的 absorb() 同一组阈值。"""
    if growth <= 0.10:
        return 1.00
    if growth <= 0.20:
        return 0.85
    if growth <= 0.30:
        return 0.70
    return 0.50


def render(s: Snapshot) -> str:
    """人看的版本。CLI 与调试用。"""
    a = s.attrs
    src = (f"· 结算日 {s.as_of} · 用 {s.activities} 次训练"
           f"（跑步 {s.n_run} / 力量 {s.n_str_all} / 骑行 {s.n_bike}"
           f" / 其他 {s.n_cross}）")
    lines = [
        src,
        f"  {s.details} 次跑步有逐点心率，{s.no_hr} 次无心率，"
        f"{s.skipped_short} 段热身已忽略",
        f"· 长期负荷 CTL {s.ctl}/天（≈每周 {s.ctl_week}）· 近期 ATL {s.atl} · ACWR {s.acwr}",
        f"· 强度分布 轻松 {s.shares['easy'] * 100:.0f}% / 阈值 {s.shares['thr'] * 100:.0f}%"
        f" / 间歇 {s.shares['it'] * 100:.0f}%（最近 28 天，按时间）",
        f"· 连续训练 {s.cont_weeks} 周（cont {min(1.0, s.cont_weeks / 12):.2f}）",
        f"· 有氧保留 {s.keep_aero * 100:.0f}% · 神经保留 {s.keep_neuro * 100:.0f}%"
        f" · 停训 {s.off_days} 天",
        f"· 力量负荷 {s.str_load}（饱和 {s.str_gain * 100:.0f}%）"
        f" · 交叉折算 {s.xc_km} km",
        "",
        f"  耐力 {a['endur']:>5.1f}   爆发 {a['burst']:>5.1f}"
        f"   稳定 {a['stable']:>5.1f}   掉速 {a['fade']:>5.1f}",
        f"  跑力 {s.power:.1f} · 均衡度 {s.balance * 100:.0f}%"
        f" · 本周 {s.week_km:.0f} km · 风险 {s.risk * 100:.0f}%",
        "",
        "  最近 8 周：",
    ]
    for w in s.weekly[-8:]:
        bar = "▇" * max(0, min(28, int(w["km"] / 4)))
        extra = []
        if w.get("str"):
            extra.append(f"力量{w['str']:.1f}")
        if w.get("xc"):
            extra.append(f"交叉{w['xc']:.0f}′")
        lines.append(f"    {w['start']}  {w['km']:>5.1f} km  TL{w['tl']:>6.1f}  {bar}"
                     + ("  " + " ".join(extra) if extra else ""))
    if s.notes:
        lines.append("")
        lines += ["  · " + n for n in s.notes]
    return "\n".join(lines)


def by_week_json(s: Snapshot) -> dict:
    """给页面内联用：字段短、只保留画图需要的。"""
    return {
        "asOf": s.as_of,
        "ctl": s.ctl, "ctlWeek": s.ctl_week, "atl": s.atl, "acwr": s.acwr,
        "gain": s.gain,
        "shares": s.shares, "attrs": s.attrs, "power": s.power,
        "balance": s.balance, "risk": s.risk,
        "contWeeks": s.cont_weeks, "weekKm": s.week_km,
        "weekly": [{"s": w["start"], "km": w["km"], "tl": w["tl"],
                    "str": w.get("str", 0), "xc": w.get("xc", 0)}
                   for w in s.weekly],
        "notes": s.notes,
        # 停训 / 交叉训练口径
        "offDays": s.off_days, "keepAero": s.keep_aero,
        "keepNeuro": s.keep_neuro,
        "aeroWeek": s.aero_w, "neuroWeek": s.neuro_w,
        "strLoad": s.str_load, "strGain": s.str_gain,
        "nRun": s.n_run, "nStr": s.n_str, "nStrAll": s.n_str_all,
        "nBike": s.n_bike, "nCross": s.n_cross,
        "nXc": s.n_bike + s.n_cross, "xcKm": s.xc_km,
        "source": {"acts": s.activities, "details": s.details,
                   "noHr": s.no_hr, "skipped": s.skipped_short,
                   "lthr": s.lthr, "hrmax": s.hrmax},
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="真实训练 → 模型数值")
    ap.add_argument("--weeks", type=int, default=HISTORY_WEEKS)
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--out", default="", help="写到文件（配合 --json）")
    a = ap.parse_args(argv)

    s = settle(weeks=a.weeks)
    if a.json:
        txt = json.dumps(by_week_json(s), ensure_ascii=False, indent=1)
        if a.out:
            Path(a.out).write_text(txt, encoding="utf-8")
            print(f"写入 {a.out}")
        else:
            print(txt)
    else:
        print(render(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
