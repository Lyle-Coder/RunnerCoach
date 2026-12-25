# -*- coding: utf-8 -*-
"""单次活动的「可展示事实」唯一来源。

活动图（`actcard.py`）、照片海报（`photocard.py`）以及编辑器页都从这里取数：
格式化规则（距离两位小数、配速 m'ss"、用时 h:mm:ss）只写一次，避免同一个
数字在两张图里长得不一样。纯函数、不碰网络和数据库连接，方便单测与复用。
"""
from __future__ import annotations

import datetime as dt
import json

from .metrics import num
from .sports import family as sport_family
from .sports import pace_seconds

# 天气/风向的中文词表（原来在 actcard.py，挪到这里供两处共用；actcard 仍
# 通过 from .actfacts import 暴露同名符号，旧的 `from .actcard import ...` 不断）
WIND_CN = {
    "N": "北风", "NNE": "北东北风", "NE": "东北风", "ENE": "东东北风",
    "E": "东风", "ESE": "东东南风", "SE": "东南风", "SSE": "南东南风",
    "S": "南风", "SSW": "南西南风", "SW": "西南风", "WSW": "西西南风",
    "W": "西风", "WNW": "西西北风", "NW": "西北风", "NNW": "北西北风",
    "CALM": "静风",
}

WEATHER_CN = {
    "Clear": "晴", "Cloudy": "多云", "Partly Cloudy": "局部多云",
    "Mostly Cloudy": "多云", "Rain": "雨", "Light Rain": "小雨",
    "Heavy Rain": "大雨", "Snow": "雪", "Fog": "雾", "Haze": "霾",
    "Overcast": "阴", "Windy": "大风", "Thunderstorms": "雷雨",
}


def kmh(sec_per_km) -> float | None:
    """配速（秒/公里）→ 时速（km/h），骑行、划船这类不适合说「配速」。"""
    if not sec_per_km or sec_per_km <= 0:
        return None
    return 3600.0 / sec_per_km


def pace_txt(sec, dash: str = "—") -> str:
    if not sec or sec <= 0:
        return dash
    sec = round(sec)
    return f"{sec // 60}'{sec % 60:02d}\""


def dur_txt(sec, zero: str = "—") -> str:
    if sec is None:
        return zero
    if not sec and zero != "0:00":
        return zero
    sec = round(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _raw_dict(row: dict) -> dict:
    raw = row.get("raw")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:          # noqa: BLE001
            raw = {}
    return raw if isinstance(raw, dict) else {}


def _md_weekday(date_txt: str, hide_time: bool = False) -> str:
    s = str(date_txt or "")[:10]
    if not s:
        return ""
    try:
        d = dt.date.fromisoformat(s)
        md = f"{d.month:02d}-{d.day:02d}"
        wd = "周" + "一二三四五六日"[d.weekday()]
        return f"{md} {wd}"
    except ValueError:
        return s


def weather_text(w: dict | None) -> str:
    """与 activity 图同一套写法（晴 · 3℃ · 西北风 3 km/h）。"""
    if not isinstance(w, dict) or not w:
        return ""
    bits: list[str] = []
    if w.get("temp_c") is not None:
        bits.append(f"{num(w.get('temp_c')) or 0:.0f}℃")
    if w.get("humidity") is not None:
        bits.append(f"湿度 {num(w.get('humidity')) or 0:g}%")
    if w.get("text"):
        bits.append(WEATHER_CN.get(str(w["text"]), str(w["text"])))
    if w.get("wind_dir"):
        key = str(w["wind_dir"]).upper()
        name = WIND_CN.get(key, f"{key} 风")
        spd = num(w.get("wind_speed"))
        bits.append(f"{name} {spd:.0f} km/h" if spd is not None else name)
    elif num(w.get("wind_speed")) is not None:
        bits.append(f"风速 {num(w['wind_speed']):.0f} km/h")
    return " · ".join(bits)


def _resample(vals: list[float], n: int = 48) -> list[float]:
    """把一条长序列按位置等分压到 n 个点（每桶取均值），画曲线足够。"""
    vals = [float(v) for v in vals if v is not None]
    m = len(vals)
    if m < 4:
        return []
    if m <= n:
        return vals
    out = []
    for i in range(n):
        a = int(i * m / n)
        b = max(a + 1, int((i + 1) * m / n))
        seg = vals[a:b]
        out.append(sum(seg) / len(seg) if seg else vals[a])
    return out


def facts(row: dict, detail: dict | None, *, privacy: str = "none") -> dict:
    """一条活动的可展示事实。

    返回 `{"values": {key: {label, value, unit, ok}}, "text": {...},
    "charts": {...}, "avail": {key: bool}, "mask": {...}}`；`values` 覆盖
    数字组件，`text` 覆盖日期/天气/标题，`charts` 是曲线的原始数值序列
    （渲染成 SVG 在 photocard 里做）。
    """
    from . import privacy as PV

    row = dict(row or {})
    detail = detail if isinstance(detail, dict) else {}
    rm = detail.get("row_metrics")
    if isinstance(rm, dict):
        row.update({k: v for k, v in rm.items() if v is not None})
    mode = PV.normalize(privacy)
    s = detail.get("summary") or {}
    raw = _raw_dict(row)
    is_coros = detail.get("source") == "coros"

    date_txt = str(row.get("date") or "")[:10]
    start = "" if mode == PV.MODE_HIDE else str(row.get("start_ts") or "")[11:16]
    dt_txt = _md_weekday(date_txt)
    if dt_txt and start:
        dt_txt += " · " + start

    dist_km = (num(row.get("distance_m")) or 0) / 1000
    dur = num(row.get("duration_s")) or 0
    pace = pace_seconds(row)
    fam = sport_family(row.get("type"))
    asc = num(row.get("ascent")) or 0
    hr_avg = ((num(row.get("avg_hr")) if is_coros else
               (s.get("hr_run_avg") or num(row.get("avg_hr"))))
              or (None if is_coros else None))
    kcal = num(row.get("calories")) or 0
    cad_avg = num(s.get("cad_avg"))
    load_v = num(row.get("load")) or 0

    values = {
        "distance": {"label": "距离", "value": f"{dist_km:.2f}",
                     "unit": "km", "ok": dist_km >= 0.05},
        "pace": {
            "label": "平均速度" if fam == "bike" else "平均配速",
            "value": (f"{kmh(pace):.1f}" if (fam == "bike" and kmh(pace))
                      else pace_txt(pace)),
            "unit": "km/h" if fam == "bike" else "/km",
            "ok": bool(pace and pace > 0),
        },
        "duration": {"label": "用时", "value": dur_txt(dur),
                     "unit": "", "ok": dur > 0},
        "elevation": {"label": "累计爬升", "value": f"{asc:.0f}",
                      "unit": "m", "ok": asc > 0},
        "hr": {"label": "平均心率",
               "value": f"{hr_avg:.0f}" if hr_avg else "—",
               "unit": "bpm", "ok": bool(hr_avg)},
        "calories": {"label": "消耗", "value": f"{kcal:.0f}",
                     "unit": "kcal", "ok": kcal > 0},
        "cadence": {"label": "平均步频",
                    "value": f"{cad_avg:.0f}" if cad_avg else "—",
                    "unit": "spm", "ok": bool(cad_avg)},
        "load": {"label": "训练负荷", "value": f"{load_v:.0f}",
                 "unit": "", "ok": load_v > 0},
    }

    # ---- 轨迹（先按脱敏档位裁）与曲线序列 ----
    track = detail.get("track") or []
    if not track:
        rt = detail.get("route") or {}
        try:
            track = [[float(la), float(lo)]
                     for la, lo in zip(rt.get("lat") or [], rt.get("lon") or [])]
        except Exception:          # noqa: BLE001
            track = []
    m_track, mask_info = PV.mask_track(track, mode)

    pts = ((detail.get("series") or {}).get("points")) or []
    pace_vals, hr_vals, ele_vals = [], [], []
    for p in pts:
        if not isinstance(p, dict):
            continue
        spd = num(p.get("spd"))
        if spd and spd > 0:
            pace_vals.append(1000.0 / spd)       # 秒/公里
        hr = num(p.get("hr"))
        if hr and hr > 0:
            hr_vals.append(hr)
        ele = num(p.get("ele"))
        if ele is not None:
            ele_vals.append(ele)

    ele_ok = False
    if ele_vals:
        span = max(ele_vals) - min(ele_vals)
        ele_ok = span >= 12.0                    # 与活动图 ele_span 同判据

    zones: list[float] = []
    if is_coros:
        zones = [float(z.get("seconds") or 0)
                 for z in (detail.get("hr_zones") or [])][:5]
    else:
        zones = [num(raw.get(f"hrTimeInZone_{i}")) or 0.0 for i in range(1, 6)]
    if len(zones) < 5 or sum(zones) <= 0:
        zones = []

    charts = {
        "track": m_track,
        "pace": _resample(pace_vals),
        "hr": _resample(hr_vals),
        "elev": _resample(ele_vals) if ele_ok else [],
        "zones": zones,
    }

    text = {
        "datetime": dt_txt,
        "weather": weather_text(detail.get("weather")),
        "title": str(row.get("name") or "").strip(),
    }

    avail = {k: bool(v.get("ok")) for k, v in values.items()}
    avail.update({
        "datetime": bool(dt_txt),
        "weather": bool(text["weather"]),
        "title": bool(text["title"]),
        "caption": True,
        "brand": True,
        "track": len(m_track) >= 2,
        "pacecurve": len(charts["pace"]) >= 4,
        "hrcurve": len(charts["hr"]) >= 4,
        "elevcurve": ele_ok and len(charts["elev"]) >= 4,
        "hrzones": bool(zones),
    })
    return {"values": values, "text": text, "charts": charts,
            "avail": avail, "mask": mask_info, "privacy": mode}
