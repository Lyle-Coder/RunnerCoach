"""Shared sport taxonomy, display units and athlete-specific settings."""
from __future__ import annotations

import json
import math
import os
import threading
import uuid
from pathlib import Path

# 这三个集合的唯一一份在 `kernel/constants.py`：内核和上层都要用，
# 放在内核里，依赖方向就只有「上层 → 内核」一条。
from kernel.constants import BIKE_TYPES, RUN_TYPES, SWIM_TYPES  # noqa: F401
HOME = Path(os.environ.get("GARMIN_HOME") or Path(__file__).resolve().parent.parent)
_CONFIG_LOCK = threading.Lock()


def number(value, default=None):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


def family(kind) -> str:
    kind = str(kind or "").lower().strip()
    if kind in RUN_TYPES or kind in ("run", "跑步"):
        return "run"
    if kind in BIKE_TYPES or kind in ("bike", "ride", "骑行"):
        return "bike"
    if kind in SWIM_TYPES:
        return "swim"
    return kind


def allowed_types(selector) -> set | None:
    key = str(selector or "").lower().strip()
    if key in ("", "all", "全部"):
        return None
    if family(key) == "run" and key in ("run", "跑步"):
        return set(RUN_TYPES)
    if key in ("bike", "ride", "骑行"):
        return set(BIKE_TYPES)
    return {x.strip() for x in key.split(",") if x.strip()}


def config() -> dict:
    try:
        value = json.loads((HOME / "config.json").read_text("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def profile(kind, cfg=None) -> dict:
    cfg = config() if cfg is None else cfg
    profiles = cfg.get("sport_profiles") or {}
    value = (profiles.get(family(kind)) or {}) if isinstance(profiles, dict) else {}
    return value if isinstance(value, dict) else {}


def preferred(res=None) -> str:
    key = (res or {}).get("preferred_sport") or config().get("preferred_sport") or "run"
    return "bike" if family(key) == "bike" else "run"


def merged_row(row, detail=None) -> dict:
    """活动行 + 明细原生指标的合并口径（历史预览 / 分享 / 看板唯一入口）。

    优先级：activities.row_metrics（已从明细回写） < 本次 detail.row_metrics。
    明细里的 avg_speed_mps / pace_s_km 是原生均值，列表接口的均值可能被总用时
    或不同设备口径带偏；两边都先经过这里，速度就不会再分成两套。
    """
    out = dict(row or {})
    persisted = out.pop("row_metrics", None)
    if isinstance(persisted, str):
        try:
            persisted = json.loads(persisted)
        except (ValueError, TypeError):
            persisted = None
    if isinstance(persisted, dict):
        out.update({k: v for k, v in persisted.items() if v is not None})
    if isinstance(detail, dict):
        rm = detail.get("row_metrics")
        if isinstance(rm, dict):
            out.update({k: v for k, v in rm.items() if v is not None})
    return out


def pace_seconds(row) -> float | None:
    row = merged_row(row)
    if family(row.get("type")) == "bike":
        # A detail card may carry a more authoritative native average.
        speed = number(row.get("avg_speed_mps"))
        if speed is not None:
            return 1000 / speed if speed > 0 else None
        # Historical COROS rows retain the original list response. Re-read its
        # native units without requiring a full history re-sync or DB rewrite.
        raw = row.get("raw") or {}
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError):
                raw = {}
        if isinstance(raw, dict) and (row.get("source") == "coros" or "labelId" in raw):
            from .coros import average_speed_mps
            speed = average_speed_mps(raw)
            if speed is not None and speed > 0:
                return 1000 / speed
    pace = number(row.get("pace_s_km"))
    dist, dur = number(row.get("distance_m"), 0), number(row.get("duration_s"), 0)
    return pace if pace and pace > 0 else (dur * 1000 / dist if dist > 0 and dur > 0 else None)


def metric(row) -> dict:
    kind = family(row.get("type"))
    pace = pace_seconds(row)
    if kind == "bike":
        return {"label": "均速", "value": f"{3600 / pace:.1f}" if pace else "—", "unit": "km/h"}
    if kind == "swim":
        pace = pace / 10 if pace else None
    if kind in ("run", "swim", "walking", "hiking"):
        return {"label": "配速", "value": f"{int(round(pace)) // 60}′{int(round(pace)) % 60:02d}″" if pace else "—",
                "unit": "/100m" if kind == "swim" else "/km"}
    minutes = (number(row.get("duration_s"), 0) or 0) / 60
    return {"label": "时长", "value": f"{minutes:.0f}", "unit": "分钟"}


def metric_text(row, label=False) -> str:
    m = metric(row)
    return (m["label"] + " " if label else "") + m["value"] + (" " if m["unit"] == "km/h" else "") + m["unit"]


def item_family(item) -> str:
    return family(item.get("sport_key") or item.get("type") or item.get("sport"))


def trained_family(items: list, activities: list) -> bool | None:
    """当天的记录里有没有**和课表同类型**的那一条。

    返回：
      - `True`  有同类型的记录（这门课开始了，只是没练够）；
      - `False` 记录的类型都认识、但没有一条对得上（练的是别的项目）；
      - `None`  判断不了——记录里根本没有类型信息。

    为什么需要它：`completion()` 判的是「这门课做完没有」（类型 + 90% 的量），
    只有 True/False。界面还需要第三种状态——**练了，但练的是别的项目**。
    线上实例：课表 6 km 跑步，当天只骑了 4.2 km 通勤，界面标「已练」，
    用户以为这门课算做了一半。

    `None` 这一档是必须的：佳明日历里的 activity 项只有名字（`sport_key`
    是 null），拿它去比类型会把「真的跑了」也判成「没练」。所以调用方要传
    **本地库的活动行**（有 type），日历项只在没有本地记录时兜底。
    """
    keys = {item_family(x) for x in (items or []) if not x.get("rest")}
    keys.discard("")
    if not keys:
        return None
    unknown = False
    for a in activities or []:
        if not a.get("sport_key") and not a.get("type") and not a.get("sport"):
            unknown = True
            continue
        if item_family(a) in keys:
            return True
    return None if unknown else False


def completion(items: list, activities: list) -> bool:
    """Every scheduled sport must have matching evidence; time cannot replace distance.

    Items without a sport cannot be matched safely. A record must reach 90% of the
    aggregate distance target, or the time target when no distance was specified.
    """
    targets = {}
    for item in items:
        if item.get("rest"):
            continue
        key = item_family(item)
        if not key:
            return False
        bucket = targets.setdefault(key, [0.0, 0.0])
        bucket[0] += number(item.get("km"), 0) or 0
        bucket[1] += number(item.get("minutes"), 0) or 0
    if not targets:
        return False
    for key, (km, minutes) in targets.items():
        rows = [a for a in activities if family(a.get("type") or a.get("sport_key")) == key]
        distance = sum(number(a.get("distance_m"), 0) or 0 for a in rows) / 1000
        duration = sum(number(a.get("duration_s"), 0) or 0 for a in rows) / 60
        if km > 0:
            if distance < km * .9:
                return False
        elif minutes > 0:
            if duration < minutes * .9:
                return False
        elif duration < 5:
            return False
    return True


# 说明文案：旧表单页（`ui.sports_page`）和 SPA 页都从这里取。两处各写一份的
# 结局是「网页说设置 FTP 会算 TSS，App 里却没这句话」——同口径比排版重要。
NOTE = ("跑步与骑行共用睡眠、心率变异性（HRV）和体重数据。App 用各项目的最大心率"
        "估算训练负荷，骑行课表会参考阈值心率。各心率区间的时长以设备记录为准。"
        "设置 FTP 后，App 会按当前数值计算历史骑行的强度系数（IF）和训练压力分数"
        "（TSS）。每日汇总中的最大摄氧量（VO₂max）目前只有一个数值，供一般参考。")

# 没填过区间名时的占位（只是提示，保存时不落盘）
ZONE_HINT = "热身,轻松,有氧,阈值,极限"
WORKOUTS = (("endurance", "有氧耐力骑行"), ("recovery", "轻松恢复骑行"),
            ("intervals", "功率间歇"))


def settings_payload() -> dict:
    """表单值的唯一一份形状：GET 回它、POST 收它、`save_settings` 吃它。

    键是**扁平的**（`run_max_hr`，不是 `{"run": {"max_hr": …}}`）。网页表单本来
    就是扁平的，中间多一层嵌套等于多一层翻译；那层一旦和 `save_settings` 里的
    键名对不上，表现出来的就是「填了不生效」，最难查。

    没设置的项给 `None`（不是 0）：页面据此显示「未设置」，而不是假装设成了 0。
    """
    def _out(v):
        # 190.0 显示成「190」：表单里带小数点看着像精度，其实只是 JSON 的 float
        return int(v) if isinstance(v, float) and v.is_integer() else v

    cfg = config()
    out: dict = {"preferred_sport": preferred()}
    for key in ("run", "bike"):
        p = profile(key, cfg)
        for field in ("max_hr", "lthr"):
            out[f"{key}_{field}"] = _out(p.get(field))
        if key == "bike":
            out["bike_ftp_w"] = _out(p.get("ftp_w"))
            out["bike_workout"] = p.get("workout") or "endurance"
        out[f"{key}_hr_zone_names"] = ",".join(p.get("hr_zone_names") or [])
    # 文案与选项一起下发：页面不抄第二份（抄了就会和旧表单页说的不是一回事）
    out["note"] = NOTE
    out["zone_hint"] = ZONE_HINT
    out["workouts"] = [{"key": k, "label": v} for k, v in WORKOUTS]
    return out


def save_settings(values: dict) -> None:
    """Validate the complete form before atomically preserving unrelated settings.

    第一句是防「静默清空」的：只收到一个 `{"values": {...}}` 这种包错层的对象时，
    每个字段都取不到值，旧逻辑会把它们一路写成 `null` ——页面显示「已保存」，
    用户的 FTP 却没了。宁可报错。
    """
    known = {"preferred_sport", "run_max_hr", "run_lthr", "run_hr_zone_names",
             "bike_max_hr", "bike_lthr", "bike_ftp_w", "bike_hr_zone_names",
             "bike_workout"}
    if not (set(values or {}) & known):
        raise ValueError("没收到运动设置的字段，请求形状不对")
    preferred_key = values.get("preferred_sport", "run")
    if preferred_key not in ("run", "bike"):
        raise ValueError("请选择跑步或骑行")
    updates = {}
    for key in ("run", "bike"):
        fields = {}
        for field, low, high in (("max_hr", 80, 240), ("lthr", 60, 230), ("ftp_w", 30, 1000)):
            if key == "run" and field == "ftp_w":
                continue
            raw = values.get(f"{key}_{field}", "")
            v = number(raw)
            if str(raw or "").strip() and (v is None or not low <= v <= high):
                # 报错要人能看懂：以前是「run max_hr 要在 80–240 之间」，
                # 英文 key 出现在用户面前，等于让他去猜哪个框填错了。
                _kind = "跑步" if key == "run" else "骑行"
                _label = {"max_hr": "最大心率", "lthr": "阈值心率",
                          "ftp_w": "FTP"}[field]
                raise ValueError(f"{_kind}{_label}要在 {low}–{high} 之间")
            fields[field] = v
        if fields.get("lthr") and fields.get("max_hr") and fields["lthr"] >= fields["max_hr"]:
            raise ValueError("阈值心率必须小于最大心率")
        names = str(values.get(f"{key}_hr_zone_names") or "").strip()
        parts = [x.strip() for x in names.replace("，", ",").split(",")]
        if names and (len(parts) != 5 or any(not x or len(x) > 4 for x in parts)):
            raise ValueError("心率区间名称需填写 5 个，以逗号分隔，每个最多 4 字")
        fields["hr_zone_names"] = parts if names else None
        if key == "bike":
            workout = values.get("bike_workout", "endurance")
            if workout not in ("endurance", "recovery", "intervals"):
                raise ValueError("请选择有效的骑行训练模板")
            fields["workout"] = workout
        updates[key] = fields
    with _CONFIG_LOCK:
        cfg = config()
        profiles = cfg.get("sport_profiles")
        profiles = profiles if isinstance(profiles, dict) else {}
        for key, fields in updates.items():
            profiles[key] = {**profile(key, cfg), **fields}
        cfg.update(preferred_sport=preferred_key, sport_profiles=profiles)
        path = HOME / "config.json"
        temporary = path.with_name(f".config-{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
