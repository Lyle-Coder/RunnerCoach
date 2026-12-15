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
