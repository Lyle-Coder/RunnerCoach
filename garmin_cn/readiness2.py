# -*- coding: utf-8 -*-
"""恢复度 v2：个人敏感度加权 + 负荷比 / 睡眠债护栏（数据不够回退默认权重）。

为什么要第二版
--------------
`metrics.readiness` 是「所有人一套固定权重 35/30/20/15 + 固定量程」。同样
HRV 掉 15%，对甲是「今天该降量」，对乙可能毫无影响（乙每次掉 HRV 都照样
跑得很好）。v2 只做三件可解释的事：

1. **个人敏感度**：用这个人自己过去最多 90 天的数据，算每个分量「今天偏离
   基线」和「第二天恢复度」的相关性；相关性越强（低于基线后第二天确实更差）
   的维度权重越高；样本不足 14 对或没相关性就完全用默认权重（不猜）。
2. **负荷护栏**：急慢性负荷比（ACWR）偏高、训练状态（TSB）过低时扣分；
   赛前 7 天内（减量周）不因高负荷扣分。
3. **睡眠债护栏**：近 7 天累计睡眠缺口 ≥3 / 5 / 8 小时分别 −1 / −2 / −4。

输出**判断 + 最多 3 条依据 + 1 个动作**，每条依据都带具体数值；`version=r2`
写进结果（决策日志改公式前可拿历史 `decision_log` 双跑对比）。

边界
----
* 纯函数，不读库、不读配置（开关是 `is_enabled()` 这一处文件/环境变量）。
* 2026-12-24 双跑复核后默认开启（`is_enabled()` 缺省 True）：`metrics.derive`
  总会附带 `readiness_v2`，默认用它替换 `readiness`；需要回退时设
  `RC_READINESS_V2=0` 或 `data/readiness_v2.json` 写 `{"on": false}`。
* 不改 `metrics.readiness`（v1 留作对照与回退）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import metrics as M

V2_VERSION = "r2"

# 默认权重（与 v1 同口径：睡眠 35 / HRV 30 / 静息心率 20 / 电量 15）
DEFAULT_WEIGHTS = {"sleep": 0.35, "hrv": 0.30, "rhr": 0.20, "battery": 0.15}
COMP_NAME = {"sleep": "睡眠", "hrv": "HRV", "rhr": "静息心率", "battery": "身体电量"}

# 敏感度：样本门槛与相关系数门槛
SENS_MIN_N = 14
SENS_MAX_DAYS = 90
SENS_R = -0.25           # 只认「偏离越差 → 次日越差」的负相关
SENS_BOOST_MAX = 0.60    # 权重最多放大 0.8*0.60 = +48%

# 负荷 / 睡眠债护栏阈值。
# 睡眠债用「相对自己平时」的超出量：长期少睡的人 7 天缺口本来就大，按绝对值
# 扣分等于每天扣同一笔，那只是整体降档不是判断（2026-12-24 双跑实测：按绝对
# 阈值时 30 天里几乎天天扣 1~4 分）。超出自己近 28 天中位数 1 / 2 / 4 小时才扣。
ACWR_HIGH, ACWR_MID = 1.5, 1.35
TSB_LOW, TSB_MID = -35.0, -25.0
DEBT_HIGH, DEBT_MID, DEBT_LOW = 4.0, 2.0, 1.0
DEBT_ABS = (8.0, 5.0, 3.0)      # 历史不足 10 天时的绝对兜底阈值

STATE_NAME = "readiness_v2.json"


def _num(v):
    return M.num(v)


def _clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(v)))


# ---------------------------------------------------------------- 开关
def state_path(path: Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get("GARMIN_HOME")
    home = Path(env).expanduser() if env else Path(__file__).resolve().parent.parent
    return home / "data" / STATE_NAME


def is_enabled(path: Path | None = None) -> bool:
    """v2 是否接管今日恢复度：环境变量 > `data/readiness_v2.json` > **默认开**。

    2026-12-24 双跑复核（30 天：一致 8 / 变化 22 / 档位变 2 / 平均差 1.17，
    HRV 权重 30%→35%）后由用户确认，v2 成为默认口径。回退方式：
    环境变量 `RC_READINESS_V2=0`，或 `data/readiness_v2.json` 写 `{"on": false}`。
    """
    flag = str(os.environ.get("RC_READINESS_V2") or "").strip().lower()
    if flag in ("1", "true", "on", "yes"):
        return True
    if flag in ("0", "false", "off", "no"):
        return False
    try:
        raw = json.loads(state_path(path).read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "on" in raw:
            return bool(raw.get("on"))
    except Exception:                  # noqa: BLE001 - 缺文件/坏 JSON = 默认
        pass
    return True


def set_enabled(on: bool, path: Path | None = None) -> bool:
    """写开关文件（默认关）。改完下一 次 derive 即生效。"""
    p = state_path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"on": bool(on)}, ensure_ascii=False),
                     encoding="utf-8")
        return True
    except Exception:                  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 分量
def components(today: dict, history: list[dict],
               sleep_score: float | None = None) -> dict:
    """拆出四个分量：`{key: {"key","name","score","detail"}}`。

    打分规则与 `metrics.readiness` 逐条一致（基线及以上满分、低于基线按固定
    量程扣），只是把权重留到外面算——这样双跑能确认「差异只来自权重和护栏」。
    `sleep_score` 是补录小睡后的估算分（同 v1）。
    """
    out: dict = {}
    today = today or {}
    history = list(history or [])
    sleep_min = _num(today.get("sleep_total_min"))
    override = _num(sleep_score)
    sc = override if override is not None else _num(today.get("sleep_score"))
    if sc is not None:
        tag = "睡眠估算" if override is not None else "睡眠评分"
        out["sleep"] = {"key": "sleep", "name": COMP_NAME["sleep"],
                        "score": _clamp(sc), "detail": f"{tag} {sc:.0f}"}
    elif sleep_min:
        s = _clamp(sleep_min / M.SLEEP_NEED_MIN * 100)
        out["sleep"] = {"key": "sleep", "name": COMP_NAME["sleep"],
                        "score": s, "detail": f"睡眠 {sleep_min / 60:.1f} 小时"}

    hrv = _num(today.get("hrv_night"))
    hrv_base = M.baseline(history, "hrv_night")
    if hrv and hrv_base:
        dev = hrv / hrv_base - 1
        s = _clamp(100 + min(dev, 0) / 0.30 * 100)
        out["hrv"] = {"key": "hrv", "name": COMP_NAME["hrv"], "score": s,
                      "detail": f"{hrv:.0f} ms / 基线 {hrv_base:.0f}"}

    rhr = _num(today.get("resting_hr"))
    if rhr:
        src = str(today.get("rhr_src") or "") or M._rhr_source(today)
        pool = [r for r in history if not src or r.get("rhr_src") in (src, "")]
        if not any("rhr_src" in r for r in pool):
            # 外部直接传进来的历史行没标口径：统一用 _rhr_source 判一遍
            pool = [r for r in history
                    if not src or (str(r.get("rhr_src") or "")
                                   or M._rhr_source(r)) in (src, "")]
        rhr_base = M.baseline(pool or history, "resting_hr") \
            or M.baseline(history, "resting_hr")
        if rhr_base:
            delta = rhr - rhr_base
            s = _clamp(100 - max(delta, 0) / 6 * 100)
            out["rhr"] = {"key": "rhr", "name": COMP_NAME["rhr"], "score": s,
                          "detail": f"{rhr:.0f} bpm / 基线 {rhr_base:.0f}"}

    bb_now = _num(today.get("bb_now"))
    bb_high = _num(today.get("bb_high"))
    bb = bb_now if bb_now is not None else bb_high
    if bb:
        if bb_now is not None and bb_high is not None:
            detail = f"当前 {bb_now:.0f}%（日内最高 {bb_high:.0f}）"
        elif bb_now is not None:
            detail = f"当前 {bb_now:.0f}%"
        else:
            detail = f"最高 {bb:.0f}"
        out["battery"] = {"key": "battery", "name": COMP_NAME["battery"],
                          "score": _clamp(bb), "detail": detail}
    elif _num(today.get("recovery")) is not None:
        rec = _num(today.get("recovery"))
        out["battery"] = {"key": "battery", "name": "恢复程度",
                          "score": _clamp(rec), "detail": f"{rec:.0f}%"}
    return out


# ---------------------------------------------------------------- 敏感度
def _corr(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-9 or vy <= 1e-9:
        return None
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return cov / (vx * vy) ** 0.5


def sensitivity(history: list[dict], today: str = "",
                max_days: int = SENS_MAX_DAYS) -> dict:
    """个人敏感度：`{key: {"r": 相关系数 or None, "n": 样本对数, "weight": 权重}}`。

    用「第 i 天某分量的偏离（strain = 100 - 分量分）」对「第 i+1 天的 v1 恢复度」
    做 Pearson 相关。只有负相关（偏离越大、次日越差）且 |r| ≥ 0.25、样本 ≥14
    对时才提升权重；其余维度保持默认权重。返回里同时给 `weights`（已归一化）
    与 `weight_factors`（是否被提升）。
    """
    rows = [r for r in (history or []) if isinstance(r, dict)]
    rows = [r for r in rows if str(r.get("date") or "")[:10] < str(today or "9")[:10]]
    rows.sort(key=lambda r: str(r.get("date") or ""))
    rows = rows[-(max_days + 1):]
    pairs: dict = {k: [] for k in DEFAULT_WEIGHTS}
    v1: list = []
    for i in range(len(rows)):
        comps = components(rows[i], rows[:i + 1])
        sc = M.readiness(rows[i], rows[:i + 1]).get("score")
        v1.append(_num(sc))
        for k, c in comps.items():
            if k in pairs:
                pairs[k].append((i, 100.0 - float(c["score"])))
    stats: dict = {}
    for k, ps in pairs.items():
        xs, ys = [], []
        for i, strain in ps:
            if i + 1 < len(v1) and v1[i + 1] is not None:
                xs.append(strain)
                ys.append(v1[i + 1])
        r = _corr(xs, ys) if len(xs) >= SENS_MIN_N else None
        stats[k] = {"r": round(r, 3) if r is not None else None, "n": len(xs)}
    raw = {}
    for k, w0 in DEFAULT_WEIGHTS.items():
        r = stats[k]["r"]
        if r is not None and r <= SENS_R:
            raw[k] = w0 * (1 + 0.8 * min(abs(r), SENS_BOOST_MAX))
        else:
            raw[k] = w0
    tot = sum(raw.values()) or 1.0
    weights = {k: round(v / tot, 4) for k, v in raw.items()}
    for k in stats:
        stats[k]["weight"] = weights[k]
        stats[k]["boosted"] = weights[k] > DEFAULT_WEIGHTS[k] + 1e-4
    return {"weights": weights, "stats": stats,
            "n_days": len(rows), "fallback": not any(
                s.get("boosted") for s in stats.values())}


# ---------------------------------------------------------------- 护栏
def debt_baseline(history: list[dict], need_min: float | None = None) -> float | None:
    """自己平时的 7 天睡眠缺口（中位数）：`history` 不足 10 天返回 None。

    逐日滚动 7 天 `max(0, need - (sleep_total_min + nap_min))` 求和，
    取历史最近 28 天的中位数。只含主睡眠（不含手动小睡），只用来做「比平时
    多多少」的相对基准。

    `need_min` 是每日睡眠需求（分钟）：不传用 8 小时默认；调用方（`metrics.derive`）
    传画像里的「每天需要睡几小时」或佳明动态需求——**必须与当天 `sleep_debt` 用
    同一个需求**，否则「比平时多 X 小时」的两边基准不同（2026-12-24 统一）。
    """
    rows = [r for r in (history or []) if isinstance(r, dict)]
    rows.sort(key=lambda r: str(r.get("date") or ""))
    _need = float(need_min) if need_min else float(M.SLEEP_NEED_MIN)
    vals: list[float] = []
    for r in rows:
        v = _num(r.get("sleep_total_min"))
        if v is None:
            continue
        nap = _num(r.get("nap_min")) or 0.0
        vals.append(max(0.0, _need - (v + nap)))
    if len(vals) < 10:
        return None
    sums = [sum(vals[i - 6:i + 1]) for i in range(6, len(vals))]
    core = sums[-28:]
    if not core:
        return None
    core.sort()
    # 分钟 → 小时（调用方传的 sleep_debt_h 是小时，别拿分钟去减小时）
    return float(core[len(core) // 2]) / 60.0


def adjustments(load: dict | None = None, sleep_debt_h=None,
                race_days=None, debt_base: float | None = None
                ) -> tuple[int, list[str]]:
    """负荷比 / 训练状态 / 睡眠债的扣分（整数）+ 每条的说明。"""
    adj = 0.0
    notes: list[str] = []
    load = load or {}
    taper = race_days is not None and 0 <= int(race_days) <= 7
    acwr = _num(load.get("acwr"))
    if acwr is not None:
        if acwr >= ACWR_HIGH:
            adj -= 5
            notes.append(f"急慢性负荷比 {acwr:.2f}（偏高） −5")
        elif acwr >= ACWR_MID:
            adj -= 2
            notes.append(f"急慢性负荷比 {acwr:.2f}（略高） −2")
    tsb = _num(load.get("tsb"))
    if tsb is not None and not taper:
        if tsb <= TSB_LOW:
            adj -= 3
            notes.append(f"训练状态 {tsb:+.1f}（连续高负荷） −3")
        elif tsb <= TSB_MID:
            adj -= 1
            notes.append(f"训练状态 {tsb:+.1f}（偏疲劳） −1")
    if taper:
        notes.append("赛前减量周：不因高负荷扣分")
    debt = _num(sleep_debt_h)
    if debt is not None:
        if debt_base is not None:
            excess = debt - float(debt_base)
            if excess >= DEBT_HIGH:
                adj -= 4
                notes.append(f"7 天睡眠缺口 {debt:.1f} 小时（比平时多 {excess:.1f}） −4")
            elif excess >= DEBT_MID:
                adj -= 2
                notes.append(f"7 天睡眠缺口 {debt:.1f} 小时（比平时多 {excess:.1f}） −2")
            elif excess >= DEBT_LOW:
                adj -= 1
                notes.append(f"7 天睡眠缺口 {debt:.1f} 小时（比平时多 {excess:.1f}） −1")
        else:
            hi, mid, low = DEBT_ABS
            if debt >= hi:
                adj -= 4
                notes.append(f"7 天睡眠缺口 {debt:.1f} 小时 −4")
            elif debt >= mid:
                adj -= 2
                notes.append(f"7 天睡眠缺口 {debt:.1f} 小时 −2")
            elif debt >= low:
                adj -= 1
                notes.append(f"7 天睡眠缺口 {debt:.1f} 小时 −1")
    return int(round(adj)), notes


def _level(score: float) -> tuple[str, str]:
    if score >= 90:
        return "状态优秀", "#1D9E75"
    if score >= 75:
        return "良好", "#4E9F3D"
    if score >= 60:
        return "一般", "#C98A16"
    return "需要恢复", "#C2453F"


def _action(score: float) -> str:
    if score >= 85:
        return "可以按计划练"
    if score >= 70:
        return "可以练，别加量"
    if score >= 55:
        return "今天轻松活动就好"
    return "今天先休息"


# ---------------------------------------------------------------- 主函数
def readiness_v2(today: dict, history: list[dict], *,
                 sleep_score: float | None = None,
                 load: dict | None = None, sleep_debt_h=None,
                 race_days=None, max_days: int = SENS_MAX_DAYS,
                 sleep_need_min: float | None = None) -> dict:
    """恢复度 v2：判断 + 最多 3 条依据 + 1 个动作（纯函数）。

    返回结构与 v1 对齐（`score` / `level` / `color` / `parts`），另加
    `version` / `weights` / `sensitivity` / `adjust` / `reasons` / `action` /
    `fallback`，供双跑与页面解释。没有可算的分量时 `score=None`。
    """
    today = today or {}
    history = list(history or [])
    comps = components(today, history, sleep_score=sleep_score)
    sens = sensitivity(history, str(today.get("date") or "")[:10], max_days=max_days)
    weights = sens["weights"]
    keys = [k for k in ("sleep", "hrv", "rhr", "battery") if k in comps]
    if not keys:
        return {"version": V2_VERSION, "score": None, "level": "数据不足",
                "color": "#8A8F87", "parts": [], "base": None, "adjust": 0,
                "weights": weights, "sensitivity": sens["stats"],
                "reasons": [], "action": "先同步数据", "notes": [],
                "why": "今天没有可用的恢复度输入",
                "fallback": sens["fallback"], "weights_changed": False}
    wsum = sum(weights[k] for k in keys) or 1.0
    base = sum(weights[k] * comps[k]["score"] for k in keys) / wsum
    _dbase = debt_baseline(history, need_min=sleep_need_min)
    adj, notes = adjustments(load, sleep_debt_h, race_days, debt_base=_dbase)
    score = _clamp(round(base + adj))
    level, color = _level(score)

    # 依据：先列「拉低分数的分量」（按加权损失从大到小，最多 2 条），再列护栏/扣分
    neg = []
    for k in keys:
        s = float(comps[k]["score"])
        loss = (100.0 - s) * float(weights[k]) / wsum
        if s < 99:
            neg.append((loss, k, s))
    neg.sort(key=lambda x: -x[0])
    reasons: list[str] = []
    for _loss, k, s in neg[:2]:
        w = float(weights[k]) / wsum
        reasons.append(f"{comps[k]['name']} {s:.0f} 分（权重 {w:.0%}）"
                       f"：{comps[k]['detail']}")
    reasons.extend(notes[:2])
    if len(reasons) < 3 and float(score) >= 75:
        # 分数高、没有明显短板时，把最强项也说出来（让「为什么这么高」有据）；
        # 分数低时不拿「最好的一项」凑数（那会显得在给差状态找安慰）
        pos = sorted(((float(comps[k]["score"]) * weights[k], k) for k in keys),
                     reverse=True)
        if pos:
            _sc, k = pos[0]
            txt = (f"最好的一项 {comps[k]['name']} {float(comps[k]['score']):.0f}："
                   f"{comps[k]['detail']}")
            if txt not in reasons:
                reasons.append(txt)
    reasons = reasons[:3]

    changed = any(abs(weights[k] - DEFAULT_WEIGHTS[k]) > 1e-4 for k in DEFAULT_WEIGHTS)
    return {
        "version": V2_VERSION,
        "score": int(score),
        "level": level,
        "color": color,
        "base": round(float(base), 1),
        "adjust": int(adj),
        # weights 只列实际用到的分量并归一化（与 parts 的 weight 同口径，和=1）
        "weights": {k: round(float(weights[k]) / wsum, 4) for k in keys},
        "weights_all": weights,
        "weights_changed": changed,
        "sensitivity": sens["stats"],
        "sensitivity_n": sens["n_days"],
        "fallback": bool(sens["fallback"]),
        "debt_base": (round(_dbase, 1) if _dbase is not None else None),
        "parts": [{"name": comps[k]["name"], "score": round(comps[k]["score"]),
                   "weight": round(float(weights[k]) / wsum, 4),
                   "detail": comps[k]["detail"]} for k in keys],
        "reasons": reasons,
        "notes": notes,
        "action": _action(score),
        "why": "；".join(reasons) if reasons else "",
    }


def as_v1(r2: dict | None) -> dict | None:
    """把 v2 结果裁成 v1 的形状（score/level/color/parts），供统一渲染。"""
    if not isinstance(r2, dict) or r2.get("score") is None:
        return None
    return {
        "score": r2.get("score"),
        "level": r2.get("level"),
        "color": r2.get("color"),
        "parts": [{"name": p.get("name"), "score": p.get("score"),
                   "detail": p.get("detail")} for p in (r2.get("parts") or [])],
        "version": r2.get("version"),
        "action": r2.get("action"),
        "reasons": r2.get("reasons") or [],
    }


def compare(v1: dict | None, v2: dict | None) -> dict:
    """双跑对比一条：分数差、档位是否变、是否仅护栏/权重导致。"""
    s1 = (v1 or {}).get("score")
    s2 = (v2 or {}).get("score")
    if s1 is None or s2 is None:
        return {"delta": None, "level_changed": False,
                "same": s1 == s2, "parts": []}
    d = int(s2) - int(s1)
    l1, l2 = str((v1 or {}).get("level") or ""), str((v2 or {}).get("level") or "")
    causes = []
    if (v2 or {}).get("weights_changed"):
        # 只列**被提升**的分量（其余被归一化略降不算「个人权重改变」的理由）
        ch = [f"{COMP_NAME.get(k, k)} {float(v):.0%}（默认 "
              f"{DEFAULT_WEIGHTS.get(k, 0):.0%}）"
              for k, v in ((v2 or {}).get("weights_all") or {}).items()
              if float(v) > DEFAULT_WEIGHTS.get(k, 0) + 1e-4]
        if ch:
            causes.append("个人权重：" + "、".join(ch))
    if (v2 or {}).get("adjust"):
        causes.append("护栏扣分 " + str((v2 or {}).get("adjust")))
    return {"delta": d, "level_changed": bool(l1 and l2 and l1 != l2),
            "same": d == 0, "level_v1": l1, "level_v2": l2,
            "causes": causes, "reasons": (v2 or {}).get("reasons") or []}
