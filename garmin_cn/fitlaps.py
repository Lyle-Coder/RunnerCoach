# -*- coding: utf-8 -*-
"""从官方 API key 下载原始 FIT，读佳明自己记的分圈（含强度/步骤语义）。

为什么要有它
------------
佳明官方个人 API 的数据面**没有 `/splits`**（404）；以前分圈只能靠网页
登录态（`JWT_WEB` 几小时就过期，续签失败就要人重新登录），断签后退回
「按 1 km 从时序切」的圈——4×10min 的间歇课就成了 17 个整公里圈，全靠
用户重登才能恢复。

实测（2026-12-15，个人 API key）：`/download-service/files/activity/{id}`
返回 200，zip 里是**原始 FIT**。FIT 的 `lap` 消息自带佳明记的每圈距离、
计时、心率、步频、爬升与强度（WARMUP/ACTIVE/RECOVERY/COOLDOWN），结构化
课还带 `workout_step` 消息。这条通道只要长期 key（token 24h 自动续），
不需要登录态、不需要人机验证，分圈从此与网页会话解耦。

合并规则与 `kernel.interval.merge_steps` 一致：结构化课的手表可能按 1 km
自动圈记，但每圈强度相同的连续段归成一段（一圈 = 一个训练步骤）。普通
跑步（全部 ACTIVE、没有 workout_step）保持 1 km 圈不合并。
"""
from __future__ import annotations

import io
import struct
import zipfile

# FIT intensity 枚举 → 与 /splits 的 intensityType 一致的字符串
_INTENSITY = {0: "ACTIVE", 1: "REST", 2: "WARMUP", 3: "COOLDOWN",
              4: "RECOVERY", 5: "INTERVAL", 6: "OTHER"}

_LAP_MSG = 19
_WORKOUT_STEP_MSG = 27
_SET_MSG = 225

# FIT ExerciseCategory（Profile.xlsx，u16）→ 我们 exercise.py 的枚举 key。
# 只列到 53，65534=UNKNOWN 跳过；加新类别时不用改这里以外的地方。
_EX_CATEGORY = {
    0: "BENCH_PRESS", 1: "CALF_RAISE", 2: "CARDIO", 3: "CARRY", 4: "CHOP",
    5: "CORE", 6: "CRUNCH", 7: "CURL", 8: "DEADLIFT", 9: "FLYE",
    10: "HIP_RAISE", 11: "HIP_STABILITY", 12: "HIP_SWING",
    13: "HYPEREXTENSION", 14: "LATERAL_RAISE", 15: "LEG_CURL",
    16: "LEG_RAISE", 17: "LUNGE", 18: "OLYMPIC_LIFT", 19: "PLANK",
    20: "PLYO", 21: "PULL_UP", 22: "PUSH_UP", 23: "ROW",
    24: "SHOULDER_PRESS", 25: "SHOULDER_STABILITY", 26: "SHRUG",
    27: "SIT_UP", 28: "SQUAT", 29: "TOTAL_BODY", 30: "TRICEPS_EXTENSION",
    31: "WARM_UP", 32: "RUN", 33: "BIKE", 34: "CARDIO_SENSORS",
    35: "MOVE", 36: "POSE", 37: "BANDED_EXERCISES", 38: "BATTLE_ROPE",
    39: "ELLIPTICAL", 40: "FLOOR_CLIMB", 41: "INDOOR_BIKE", 42: "INDOOR_ROW",
    43: "LADDER", 44: "SANDBAG", 45: "SLED", 46: "SLEDGE_HAMMER",
    47: "STAIR_STEPPER", 49: "SUSPENSION", 50: "TIRE", 52: "RUN_INDOOR",
    53: "BIKE_OUTDOOR",
}


def iter_messages(data: bytes):
    """逐条产出 (global_msg_num, {field_num: raw_bytes}, endian)。

    只处理标准 FIT（含压缩时间戳头与 develop 字段跳过）；坏数据/截断直接
    抛 ValueError，由上层回落「按 1 km 切圈」。
    """
    if len(data) < 12 or data[0] < 12 or data[0] > 14:
        raise ValueError("FIT 头长度不对")
    data_size = struct.unpack_from("<I", data, 4)[0]
    body = data[data[0]:data[0] + data_size]
    if len(body) < data_size:
        raise ValueError("FIT 数据区被截断")
    pos, defs = 0, {}
    while pos < len(body):
        h = body[pos]
        pos += 1
        if h & 0x80:                        # 压缩时间戳头（数据消息）
            lmt = (h >> 5) & 0x03
            d = defs.get(lmt)
            if not d:
                raise ValueError("压缩头找不到定义消息")
            size = d["size"] - d["ts_size"]
            raw = body[pos:pos + size]
            pos += size
            vals = {f["fnum"]: raw[f["off"]:f["off"] + f["size"]]
                    for f in d["fields"] if f["fnum"] != 253}
            yield d["gmt"], vals, d["endian"]
            continue
        is_def = bool(h & 0x40)
        lmt = h & 0x0F
        if is_def:
            has_dev = bool(h & 0x20)
            pos += 1                        # reserved
            arch = body[pos]
            pos += 1
            endian = ">" if arch else "<"
            gmt = struct.unpack_from(endian + "H", body, pos)[0]
            pos += 2
            n = body[pos]
            pos += 1
            fields, off, ts_size = [], 0, 0
            for _ in range(n):
                fnum, size, btype = body[pos], body[pos + 1], body[pos + 2]
                pos += 3
                fields.append({"fnum": fnum, "size": size,
                               "btype": btype, "off": off})
                off += size
                if fnum == 253:
                    ts_size = size
            if has_dev:                     # 定义消息里的 developer field 定义
                nd = body[pos] if pos < len(body) else 0
                pos += 1 + 3 * nd
            defs[lmt] = {"gmt": gmt, "fields": fields, "size": off,
                         "ts_size": ts_size, "endian": endian}
        else:
            d = defs.get(lmt)
            if not d:
                raise ValueError("数据消息找不到定义消息")
            raw = body[pos:pos + d["size"]]
            pos += d["size"]
            vals = {f["fnum"]: raw[f["off"]:f["off"] + f["size"]]
                    for f in d["fields"]}
            yield d["gmt"], vals, d["endian"]


def _uint(vals, fnum, endian, size=None):
    b = vals.get(fnum)
    if not b:
        return None
    if size and len(b) != size:
        return None
    return int.from_bytes(b, "little" if endian == "<" else "big")


def parse_fit_laps(fit: bytes, sport: str = "") -> list[dict] | None:
    """解析 FIT 的 lap 消息 → 我们的 lap dict 列表（未合并）。"""
    from .sports import family

    raw_laps, steps_msgs = [], 0
    for gmt, vals, endian in iter_messages(fit):
        if gmt == _WORKOUT_STEP_MSG:
            steps_msgs += 1
            continue
        if gmt != _LAP_MSG:
            continue
        dist_cm = _uint(vals, 9, endian)
        timer_ms = _uint(vals, 8, endian)
        if not dist_cm and not timer_ms:
            continue
        dist = round((dist_cm or 0) / 100.0, 1)        # cm → m
        dur = round((timer_ms or 0) / 1000.0, 1)       # ms → s
        hr = _uint(vals, 15, endian)
        hrmax = _uint(vals, 16, endian)
        cad = _uint(vals, 17, endian)
        gain = _uint(vals, 21, endian)
        inten_i = _uint(vals, 23, endian)
        raw_laps.append({
            "dist_m": dist,
            "dur_s": dur,
            "hr_avg": hr if (hr and 30 <= hr <= 240) else None,
            "hr_max": hrmax if (hrmax and 30 <= hrmax <= 250) else None,
            "cad_raw": cad if (cad and 0 < cad < 255) else None,
            "gain": gain if (gain is not None and gain != 0xFFFF) else 0,
            "intensity": _INTENSITY.get(inten_i) if inten_i is not None else None,
        })
    if not raw_laps:
        return None

    # 结构化课：FIT 带 workout_step 消息，或有恢复/间歇强度且强度有变化。
    ints = [l["intensity"] for l in raw_laps]
    kinds = {x for x in ints if x}
    structured = bool(steps_msgs) or bool(kinds & {"RECOVERY", "INTERVAL"})

    running = family(sport) == "run"
    laps = []
    run_id = -1
    prev_int = None
    for i, l in enumerate(raw_laps):
        cad = None
        if l["cad_raw"]:
            # 跑步的 FIT 步频是「单侧转数」，佳明 App 显示的双倍步频（spm）
            cad = round(l["cad_raw"] * (2.0 if running else 1.0), 1)
        stride = None
        if cad and l["dur_s"] > 0 and l["dist_m"] > 0:
            stride = round(l["dist_m"] / (cad * l["dur_s"] / 60.0) * 100.0, 1)
        step = None
        if structured and len(kinds) >= 2:
            if l["intensity"] != prev_int:
                run_id += 1
                prev_int = l["intensity"]
            step = run_id
        laps.append({
            "idx": i + 1,
            "dist_m": l["dist_m"],
            "dur_s": l["dur_s"],
            "pace_s": (round(l["dur_s"] / (l["dist_m"] / 1000.0))
                       if l["dist_m"] > 50 else None),
            "hr_avg": l["hr_avg"],
            "hr_max": l["hr_max"],
            "cad": cad,
            "stride": stride,
            "ele_gain": l["gain"],
            "intensity": l["intensity"],
            "wkt": 0 if step is not None else None,
            "step": step,
            "cad_server": None,
            "pwr_avg": None,
            "stride_server": None,
            "is_partial": l["dist_m"] < 100,
        })
    return laps


_REC_MSG = 20
_FIT_EPOCH = 631065600      # 1989-12-31T00:00Z → Unix 1970 的秒差
_SEMI = 180.0 / 2147483648.0


def _sint(vals, fnum, endian, size=None):
    b = vals.get(fnum)
    if not b or (size and len(b) != size):
        return None
    return int.from_bytes(b, "little" if endian == "<" else "big", signed=True)


def parse_fit_records(fit: bytes) -> dict:
    """从 FIT record(20) 的 1Hz 采样合成 `/details` 同款结构，供 build_series 消费。

    2026-12-19 实测：个人 API（cn）的 `/activity/{id}/details` 返回 404，但
    `/download-service/files/activity/{id}` 的 FIT 里 record 有全部字段
    （时间戳/心率/速度/距离/海拔/步频/功率/经纬度）。这里装回 metricDescriptors +
    activityDetailMetrics 的形状，下游 build_series / aggregate / laps / track /
    route 一行不用改；GPS 点也顺手填进 geoPolylineDTO，活动图仍能画轨迹。
    """
    cols = {k: [] for k in ("directTimestamp", "directSpeed", "directHeartRate",
                            "directElevation", "sumDistance",
                            "directRunCadence", "directPower")}
    poly: list[dict] = []
    for gmt, vals, endian in iter_messages(fit):
        if gmt != _REC_MSG:
            continue
        t = _uint(vals, 253, endian)
        if t is None or t == 0xFFFFFFFF:
            continue
        ts_ms = (t + _FIT_EPOCH) * 1000
        cols["directTimestamp"].append(ts_ms)
        sp = _uint(vals, 73, endian)          # enhanced_speed (m/s * 1000)
        if sp is None or sp == 0xFFFFFFFF:
            sp = _uint(vals, 6, endian)       # speed (u16, m/s * 1000)
        cols["directSpeed"].append(
            None if sp in (None, 0xFFFF, 0xFFFFFFFF) else sp / 1000.0)
        h = _uint(vals, 3, endian)
        cols["directHeartRate"].append(
            None if h in (None, 0xFF) or h == 0 else h)
        alt = _uint(vals, 78, endian)         # enhanced_altitude (m*5 + 500)
        if alt is None or alt == 0xFFFFFFFF:
            alt = _uint(vals, 2, endian)      # altitude (u16)
            bad = alt in (None, 0xFFFF)
        else:
            bad = False
        cols["directElevation"].append(None if bad else alt / 5.0 - 500.0)
        d = _uint(vals, 5, endian)            # distance (cm)
        cols["sumDistance"].append(
            None if d in (None, 0xFFFFFFFF) else d / 100.0)
        c = _uint(vals, 4, endian)
        cols["directRunCadence"].append(
            None if c in (None, 0xFF) or c == 0 else c)
        pw = _uint(vals, 7, endian)
        cols["directPower"].append(None if pw in (None, 0xFFFF) else pw)
        la, lo = _sint(vals, 0, endian), _sint(vals, 1, endian)
        if (la not in (None, 0x7FFFFFFF) and lo not in (None, 0x7FFFFFFF)
                and (la or lo)):
            poly.append({"time": ts_ms, "lat": la * _SEMI,
                         "lon": lo * _SEMI, "valid": True})
    names = list(cols.items())
    n = len(cols["directTimestamp"])
    out: dict = {
        "metricDescriptors": [{"key": k, "metricsIndex": i}
                              for i, (k, _) in enumerate(names)],
        "activityDetailMetrics": [{"metrics": [arr[i] for _, arr in names]}
                                  for i in range(n)],
    }
    if poly:
        out["geoPolylineDTO"] = {"polyline": poly}
    return out


def fetch_fit(activity_id) -> bytes | None:
    """用官方 API key 下原始 FIT zip，返回 FIT 字节；失败返回 None。"""
    try:
        from . import garmin_api as GA

        blob = GA.download(f"/download-service/files/activity/{activity_id}")
    except Exception:      # noqa: BLE001 - 没 key / 404 / 断网都回落其它来源
        return None
    if not blob:
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            name = next((n for n in z.namelist()
                         if n.lower().endswith(".fit")), "")
            return z.read(name) if name else None
    except Exception:      # noqa: BLE001 - 不是 zip（错误页等）
        return None


def build_laps(activity_id, sport: str = "") -> list[dict] | None:
    """下载并解析 FIT 分圈；结构化课按连续强度段合并成「步骤圈」。"""
    fit = fetch_fit(activity_id)
    if not fit:
        return None
    laps = parse_fit_laps(fit, sport=sport)
    if not laps:
        return None
    from kernel import interval as IV

    return IV.merge_steps(laps)


def build_sets(fit: bytes) -> dict | None:
    """FIT set 消息（global 225）→ 动作摘要，供力量课人体图兜底。

    字段按 Profile.xlsx：`3` repetitions(u16)、`5` set_type(u8)、
    `7` category(u16 ExerciseCategory)、`8` category_subtype(u16)。
    只认有次数的组——休息组没有 reps，计时型动作（平板）也没法从次数判断，
    宁可少算一组也不要把休息当地亮。Connect 里后来改过的动作不在这里，
    所以只在活动明细没给 summarizedExerciseSets 时才用。
    """
    from . import exercise as EX

    rows = []
    for gmt, vals, endian in iter_messages(fit):
        if gmt != _SET_MSG:
            continue
        reps = _uint(vals, 3, endian)
        if reps is None or reps in (0, 0xFFFF):
            continue
        cat_raw = _uint(vals, 7, endian)
        rows.append({"sets": 1, "reps": reps,
                     "category": _EX_CATEGORY.get(cat_raw),
                     "subCategory": None})
    return EX.from_summary(rows)


def check() -> None:
    """合成一个只有 set 消息的最小 FIT，确认无会话兜底通道能读出组数/动作。"""
    import struct

    fields = [(3, 2, 0x84), (7, 2, 0x84)]      # repetitions / category，都是 u16
    body = bytearray([0x40, 0, 0]) + struct.pack("<H", _SET_MSG) + bytes([len(fields)])
    for fnum, size, btype in fields:
        body += bytes([fnum, size, btype])
    for reps, cat in ((12, 28), (10, 17), (0, 28)):   # 最后一组是休息，不算
        body += bytes([0x00]) + struct.pack("<H", reps) + struct.pack("<H", cat)
    hdr = bytearray(12)
    hdr[0] = 12
    struct.pack_into("<I", hdr, 4, len(body))
    hdr[8:12] = b".FIT"
    got = build_sets(bytes(hdr) + bytes(body))
    assert got and got["sets"] == 2 and got["reps"] == 22, got
    assert sorted(got["cats"]) == [["LUNGE", 1], ["SQUAT", 1]], got
