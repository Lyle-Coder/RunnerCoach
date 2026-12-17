#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""相似训练对比 · 样例生成器（周四爬楼间歇 12 层）。

从 data/garmin.db 读「爬楼间歇」候选：按每趟爬升（ele_gain）从 laps 里切出
上行趟 + 紧随的恢复段，把同名主题（12层）且单位一致（每趟爬升差 ≤25%）的课
归成一组，算课程级 / 每趟指标，输出自包含的 preview/traincompare/index.html。

页面的对比计算与判读规则都在页面 JS 里（切换 A/B 实时重算），Python 只负责
取数与结构化 —— 后续落地时同一套口径挪进 garmin_cn/similar.py。

用法：
    python preview/traincompare/build.py
    python preview/traincompare/build.py --db data/garmin.db --out preview/traincompare/index.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEF_DB = ROOT / "data" / "garmin.db"
DEF_OUT = Path(__file__).resolve().parent / "index.html"

# 一趟 12 层约 44–48 m 爬升：阈值取一半多，排除气压噪声；时长上限排除「连续爬」
UP_GAIN_MIN = 28.0
UP_DUR_MAX = 300.0
# 组内单位一致性：每趟爬升中位数相差不超过 25% 才并为一组
UNIT_TOL = 0.25
WINDOW_DAYS = 120

DOW = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
TE_LABEL = {
    "AEROBIC_BASE": "有氧基础",
    "TEMPO": "节奏",
    "RECOVERY": "恢复",
    "ANAEROBIC_BASE": "无氧基础",
    "MAINTAINING_AEROBIC_FITNESS_1": "有氧维持",
}
WEATHER_LABEL = {
    "Clear": "晴", "Cloudy": "多云", "Mostly Clear": "大部晴",
    "Partly Cloudy": "局部多云", "Rain": "雨", "Fog": "雾", "Overcast": "阴",
}


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _opt(v, nd: int = 1):
    if v is None or v == "":
        return None
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


def _is_up(lap: dict) -> bool:
    g = _num(lap.get("ele_gain"))
    d = _num(lap.get("dur_s"))
    return g >= UP_GAIN_MIN and 0 < d <= UP_DUR_MAX


def _topic(name: str) -> str | None:
    m = re.search(r"(\d+)\s*层", name or "")
    return f"{m.group(1)}层" if m else None


def _week(name: str, idx: int) -> str:
    m = re.search(r"W(\d+)", name or "")
    return f"W{int(m.group(1))}" if m else f"第 {idx + 1} 次"


def _short(name: str, sets: int) -> str:
    m = re.search(r"(\d+层)\s*[×xX*]\s*(\d+)", name or "")
    return f"{m.group(1)}×{m.group(2)}" if m else f"{sets} 趟"


def _parse_one(row: sqlite3.Row) -> dict:
    p = json.loads(row["payload"] or "{}")
    raw = json.loads(row["raw"] or "{}")
    laps = p.get("laps") or []
    seq = []
    for i, l in enumerate(laps):
        if _is_up(l):
            nxt = laps[i + 1] if i + 1 < len(laps) else {}
            # 下一段若也是一趟上行（连续爬），就不算恢复段
            rest = {} if (nxt and _is_up(nxt)) else (nxt or {})
            seq.append((l, rest))
    return {"row": row, "payload": p, "raw": raw, "seq": seq}


def _extract(item: dict, daily: dict, sets_idx: int) -> dict:
    row = item["row"]
    p = item["payload"]
    raw = item["raw"]
    seq = item["seq"]
    date = row["date"]
    out_laps = []
    for n, (u, rt) in enumerate(seq, 1):
        dur = _num(u.get("dur_s"))
        gain = _num(u.get("ele_gain"))
        out_laps.append({
            "n": n,
            "dur": round(dur, 1),
            "gain": round(gain, 1),
            "v": round(gain / (dur / 60.0), 1) if dur > 0 else None,
            "hr": _opt(u.get("hr_avg"), 0),
            "hrmax": _opt(u.get("hr_max"), 0),
            "pwr": _opt(u.get("pwr_avg"), 0),
            "cad": _opt(u.get("cad"), 1),
            "rest_dur": round(_num(rt.get("dur_s")), 1) if rt else None,
            "rest_hr": _opt(rt.get("hr_avg"), 0) if rt else None,
        })
    sets = len(out_laps)
    work_dur = round(sum(x["dur"] for x in out_laps), 1)
    work_gain = round(sum(x["gain"] for x in out_laps), 1)
    half = max(1, sets // 2)

    def _vsub(part):
        d = sum(x["dur"] for x in part)
        return (sum(x["gain"] for x in part) / d * 60.0) if d else None

    front, back = _vsub(out_laps[:half]), _vsub(out_laps[-half:])
    drow = daily.get(date) or {}
    w = (p.get("weather") or {})
    drift = ((p.get("summary") or {}).get("drift") or {})
    return {
        "id": str(row["activity_id"]),
        "date": date,
        "week": _week(row["name"], sets_idx),
        "dow": DOW[dt.date.fromisoformat(date).weekday()],
        "name": row["name"],
        "short": _short(row["name"], sets),
        "sets": sets,
        "work_dur": work_dur,
        "work_gain": work_gain,
        "per_gain": round(work_gain / sets, 1) if sets else None,
        "v": round(work_gain / (work_dur / 60.0), 2) if work_dur else None,
        "front_v": round(front, 2) if front else None,
        "back_v": round(back, 2) if back else None,
        "decay": round(back / front, 3) if (front and back) else None,
        "avg_hr": _opt(row["avg_hr"], 0),
        "max_hr": _opt(row["max_hr"], 0),
        "load": round(_num(row["load"]), 1),
        "dur_s": round(_num(row["duration_s"]), 0),
        "dist_m": round(_num(row["distance_m"]), 0),
        "asc_m": round(_num(row["ascent"]), 0),
        "cal": round(_num(raw.get("calories")), 0),
        "steps": raw.get("steps"),
        "te_aero": _opt(raw.get("aerobicTrainingEffect"), 1),
        "te_anaero": _opt(raw.get("anaerobicTrainingEffect"), 1),
        "te_label": TE_LABEL.get(str(raw.get("trainingEffectLabel") or ""),
                                  str(raw.get("trainingEffectLabel") or "")),
        "sleep_score": drow.get("sleep_score"),
        "sleep_h": (round(drow["sleep_total_min"] / 60.0, 1)
                    if drow.get("sleep_total_min") else None),
        "hrv": drow.get("hrv_night"),
        "rhr": drow.get("resting_hr"),
        "temp_c": _opt(w.get("temp_c"), 1),
        "weather": WEATHER_LABEL.get(str(w.get("text") or ""), w.get("text") or ""),
        "drift_first": _opt(drift.get("hr_first"), 0),
        "drift_second": _opt(drift.get("hr_second"), 0),
        "laps": out_laps,
    }


def build(db_path: Path, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        cand_rows = con.execute(
            """select a.activity_id, a.date, a.name, a.type, a.duration_s, a.distance_m,
                      a.ascent, a.avg_hr, a.max_hr, a.load, a.calories, a.raw, d.payload
               from activities a join activity_detail d on d.activity_id = a.activity_id
               where (a.name like '%爬楼%' or a.name like '%楼梯%' or a.name like '%层%'
                      or a.name like '%跑楼%' or a.name like '%stair%')
                 and a.date >= ? and a.date <= ?
               order by a.date, a.start_ts""",
            (since, today.isoformat()),
        ).fetchall()
        parsed = [_parse_one(r) for r in cand_rows]
        if not parsed:
            raise SystemExit("库里没有爬楼类活动")
        # 种子：最近一次「≥2 趟」的爬楼间歇课的主题（如 12层）
        seed = None
        for it in reversed(parsed):
            if len(it["seq"]) >= 2 and _topic(it["row"]["name"]):
                seed = it
                break
        if seed is None:
            raise SystemExit("找不到可归组的爬楼间歇课（需要 ≥2 趟）")
        topic = _topic(seed["row"]["name"])
        seed_med = statistics.median(
            [_num(l.get("ele_gain")) for l, _ in seed["seq"]])

        group, others = [], []
        for it in parsed:
            if len(it["seq"]) >= 2 and _topic(it["row"]["name"]) == topic:
                med = statistics.median([_num(l.get("ele_gain")) for l, _ in it["seq"]])
                if abs(med / seed_med - 1) <= UNIT_TOL:
                    group.append((it, med))
                    continue
                others.append((it, med, "unit"))
            else:
                med = statistics.median([_num(l.get("ele_gain")) for l, _ in it["seq"]]) \
                    if it["seq"] else 0
                others.append((it, med, "few" if len(it["seq"]) < 2 else "topic"))
        if len(group) < 2:
            raise SystemExit(f"主题 {topic} 只有一次课，无法做对比")

        dates = [it["row"]["date"] for it, _ in group]
        qm = ",".join("?" * len(dates))
        drows = {r["date"]: dict(r) for r in con.execute(
            f"select date, sleep_score, sleep_total_min, hrv_night, resting_hr "
            f"from daily where date in ({qm})", dates).fetchall()}
    finally:
        con.close()

    sessions = [_extract(it, drows, i) for i, (it, _) in enumerate(group)]
    sessions.sort(key=lambda s: s["date"])
    for i, s in enumerate(sessions):
        if not re.search(r"W\d+", s["name"]):
            s["week"] = f"第 {i + 1} 次"

    all_sets = [s["sets"] for s in sessions]
    all_gains = [l["gain"] for s in sessions for l in s["laps"]]
    dows = sorted({s["dow"] for s in sessions})
    group_med = statistics.median([s["per_gain"] for s in sessions])

    excluded = []
    for it, med, why in others:
        r = it["row"]
        if why == "few":
            txt = f"只有 {len(it['seq'])} 趟，不构成间歇组"
        elif why == "unit":
            txt = (f"每趟中位 {med:.0f} m，比本组（≈{group_med:.0f} m）"
                   f"大 {abs(med / group_med - 1) * 100:.0f}% → 单位不同，另立一组")
        else:
            if med:
                txt = (f"每趟中位 {med:.0f} m，比本组（≈{group_med:.0f} m）"
                       f"大 {abs(med / group_med - 1) * 100:.0f}% → 单位不同，另立一组")
            else:
                txt = f"主题与本组（{topic}）不同 → 另立一组"
        excluded.append({"date": r["date"][5:].replace("-", "/"),
                         "name": r["name"], "why": txt})
    excluded.sort(key=lambda x: x["date"])

    d0, d1 = sessions[0]["date"], sessions[-1]["date"]
    data = {
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "title": "爬楼间歇",
        "topic": topic,
        "dows": dows,
        "head": (f"{dows[0]} · 爬楼间歇 {topic}" if len(dows) == 1
                 else f"爬楼间歇 {topic}"),
        "subtitle": (f"每次 {min(all_sets)}–{max(all_sets)} 趟 · 每趟约 "
                     f"{min(all_gains):.0f}–{max(all_gains):.0f} m 爬升 · 趟间下楼恢复"),
        "range": f"{d0[5:7]}/{d0[8:10]} → {d1[5:7]}/{d1[8:10]}",
        "range_long": f"{d0} → {d1}",
        "n": len(sessions),
        "how": {
            "topic": topic,
            "group_med": round(group_med, 0),
            "gain_min": round(min(all_gains), 0),
            "gain_max": round(max(all_gains), 0),
            "sets_min": min(all_sets),
            "sets_max": max(all_sets),
            "items": [
                {"k": "结构指纹",
                 "v": (f"每趟爬升 {min(all_gains):.0f}–{max(all_gains):.0f} m（≈ {topic} 楼梯），"
                       f"每趟后跟下楼恢复段；{len(sessions)} 次都是「{min(all_sets)}–{max(all_sets)} 趟"
                       f" + 恢复」的间歇结构。")},
                {"k": "名称归一",
                 "v": (f"「西安市 - W7 周四 {topic}×6」去掉 城市 / W7 / 周四 → 主题「{topic}」；"
                       f"组内 {len(sessions)} 次主题一致。")},
                {"k": "同星期",
                 "v": (f"{len(sessions)} 次全部落在{'/'.join(dows)}，间隔约 7 天 → "
                       f"自动命名为「{dows[0]} · {topic} 爬楼间歇」。")},
                {"k": "单位校验",
                 "v": (f"每趟爬升中位数相差 ≤ {int(UNIT_TOL * 100)}% 才并入一组（组内中位 "
                       f"≈ {group_med:.0f} m），不同长度的楼梯/混合课不混在一起。")},
            ],
            "excluded": excluded,
        },
        "sessions": sessions,
    }
    return data


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>同类训练对比 · 周四爬楼间歇</title>
<style>
:root{
  --bg:#080D11; --card:#0C151B; --card2:#0F1A21; --line:rgba(126,205,224,.18);
  --line2:rgba(126,205,224,.10); --ink:#EAF2F6; --ink2:#9FB6C2; --ink3:#6F8A99;
  --cyan:#4EC4D6; --cyan-d:#1B8399; --cyan-a:rgba(78,196,214,.12);
  --amber:#D6A75A; --red:#E06A5F; --blue:#5FA8E0;
}
*{margin:0;padding:0;box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{background:var(--bg);color:var(--ink);
  font:14px/1.5 -apple-system,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  -webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums}
.page{max-width:520px;margin:0 auto;padding:16px 14px 44px;position:relative}
.page::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
  background-image:linear-gradient(to right,rgba(126,205,224,.028) 1px,transparent 1px),
                   linear-gradient(to bottom,rgba(126,205,224,.028) 1px,transparent 1px);
  background-size:54px 54px}
.page>*{position:relative;z-index:1}
.kicker{display:flex;align-items:center;gap:8px;font-size:11px;letter-spacing:2px;
  color:var(--cyan);text-transform:uppercase;font-weight:600}
.kicker::before{content:"";width:3px;height:12px;background:var(--cyan)}
h1{font-size:25px;line-height:1.25;margin:8px 0 4px;font-weight:700;letter-spacing:.5px}
h1 em{font-style:normal;color:var(--cyan);font-weight:600}
.sub{color:var(--ink2);font-size:12.5px;line-height:1.6}
h2{font-size:15px;font-weight:600;letter-spacing:.5px;color:#D5E6EE}
.muted{color:var(--ink3);font-size:11.5px}
.row{display:flex;align-items:center;justify-content:space-between;gap:10px}
.card{background:var(--card);border:1px solid var(--line);margin-top:10px;padding:13px 13px 12px;
  position:relative}
.card.cut{clip-path:polygon(0 0,100% 0,100% calc(100% - 16px),calc(100% - 16px) 100%,0 100%)}
.card.cut::after{content:"";position:absolute;right:0;bottom:0;width:16px;height:16px;z-index:5;
  pointer-events:none;
  background:linear-gradient(to bottom right,transparent calc(50% - .6px),
    rgba(126,205,224,.45) calc(50% - .6px),rgba(126,205,224,.45) calc(50% + .6px),
    transparent calc(50% + .6px))}
.card.cut::before{content:"";position:absolute;inset:7px;z-index:4;pointer-events:none;opacity:.32;
  background:
    linear-gradient(#6FE0EF,#6FE0EF) left top/8px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left top/1px 8px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right top/8px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right top/1px 8px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left bottom/8px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left bottom/1px 8px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right bottom/8px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right bottom/1px 8px no-repeat}
.pill{display:inline-block;font-size:11px;font-weight:600;padding:2px 8px;white-space:nowrap;
  clip-path:polygon(0 0,100% 0,100% 100%,6px 100%,0 calc(100% - 6px))}
.pill.good{background:var(--cyan);color:#08151B}
.pill.warn{background:rgba(214,167,90,.16);color:var(--amber)}
.pill.bad{background:rgba(224,106,95,.16);color:var(--red)}
.pill.flat{background:rgba(126,205,224,.12);color:var(--ink2)}
.verdict{font-size:14px;line-height:1.6;color:#D2E4EC;margin:9px 0 10px}
.verdict b{color:var(--cyan);font-weight:600}
.kpis{display:grid;grid-template-columns:1fr 1fr;gap:7px}
.kpi{background:var(--card2);border:1px solid var(--line2);padding:7px 9px 6px}
.kpi .kl{display:flex;justify-content:space-between;align-items:baseline;gap:4px}
.kpi .kl span{display:block;font-size:11px;color:var(--ink3);white-space:nowrap}
.kpi b{display:inline;font-size:17px;font-weight:700;letter-spacing:-.2px;white-space:nowrap}
.kpi b i{font-style:normal;color:var(--ink3);font-weight:400;font-size:12px;margin:0 2px}
.kpi .dl{font-size:11px;font-weight:600;white-space:nowrap;font-style:normal}
.kpi small{font-size:10.5px;color:var(--ink3);font-weight:400;margin-left:2px}
.up{color:var(--cyan)} .down{color:var(--red)} .neu{color:var(--ink2)}
.note{font-size:11px;color:var(--ink3);line-height:1.55;margin-top:9px;padding-top:8px;
  border-top:1px solid var(--line2)}
.note b{color:var(--ink2);font-weight:600}
.abl{display:flex;align-items:center;gap:8px;margin:10px 0 8px;font-size:12px;color:var(--ink2)}
.abl select{flex:1;min-width:0;background:var(--card2);color:var(--ink);border:1px solid var(--line);
  font-family:inherit;font-size:12px;line-height:1.4;padding:5px 6px;outline:none;appearance:none;
  background-image:linear-gradient(45deg,transparent 50%,var(--ink3) 50%),
    linear-gradient(135deg,var(--ink3) 50%,transparent 50%);
  background-position:calc(100% - 12px) 50%,calc(100% - 8px) 50%;background-size:4px 4px;background-repeat:no-repeat}
.abl .to{color:var(--cyan);flex:none}
.seg{display:flex;flex-wrap:wrap;gap:5px;margin:4px 0 2px}
.seg button{background:transparent;border:1px solid var(--line2);color:var(--ink2);font-family:inherit;font-size:11.5px;line-height:1;
  padding:5px 8px;cursor:pointer}
.seg button.on{background:var(--cyan-a);border-color:rgba(78,196,214,.55);color:var(--cyan);font-weight:600}
.chart{margin-top:4px}
.chart svg,#trV svg,#trHR svg,#scatter svg{display:block;width:100%;height:auto;overflow:visible}
.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:11px;color:var(--ink3);margin-top:2px}
.legend i{display:inline-block;width:14px;height:3px;vertical-align:2px;margin-right:5px;border-radius:0}
.legend i.d{width:8px;height:8px;vertical-align:0;border-radius:50%}
.legend i.d.hollow{background:transparent;border:1.5px solid var(--cyan)}
.hint{font-size:11.5px;color:var(--ink3);line-height:1.55;margin-top:8px}
.hint b{color:var(--ink2);font-weight:600}
.mini-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:8px}
.mini-h{font-size:11.5px;color:var(--ink2);margin:2px 0 2px}
.mini-h em{font-style:normal;color:var(--ink3);font-size:10.5px;margin-left:4px}
.tbl-h{display:flex;align-items:baseline;gap:6px;font-size:11.5px;color:var(--ink2);margin:10px 0 4px}
.tbl-h b{color:var(--cyan);font-size:13px}
.tbl-h span{color:var(--ink3);font-size:10.5px}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:11.5px}
th,td{text-align:right;padding:4px 1px;border-bottom:1px solid var(--line2);white-space:nowrap}
th{color:var(--ink3);font-weight:500;font-size:10px;border-bottom-color:var(--line)}
th:first-child,td:first-child{text-align:left;width:36px}
td{color:#D7E6ED}
td.dim{color:var(--ink3)}
td.best{color:var(--cyan);font-weight:700}
table tr:last-child td{border-bottom:none}
.cond{display:grid;grid-template-columns:1.15fr 1fr 1fr;font-size:12px;margin-top:6px}
.cond>div{padding:4px 2px;border-bottom:1px solid var(--line2)}
.cond .k{color:var(--ink3);font-size:11px}
.cond .a{color:var(--ink2);text-align:right}
.cond .b{color:var(--ink);text-align:right;font-weight:600}
.cond .h{font-size:10.5px;color:var(--ink3);padding-bottom:2px;border-bottom:1px solid var(--line)}
.cond .h.b{color:var(--cyan);font-weight:600}
details.fold>summary{list-style:none;cursor:pointer;font-size:13px;font-weight:600;color:#C6DAE3;
  display:flex;justify-content:space-between;align-items:center}
details.fold>summary::-webkit-details-marker{display:none}
details.fold>summary::after{content:"＋";color:var(--ink3);font-weight:400}
details.fold[open]>summary::after{content:"－"}
.fold-body{padding-top:9px;font-size:11.5px;color:var(--ink3);line-height:1.65}
.fold-body .it{display:grid;grid-template-columns:56px 1fr;gap:8px;padding:4px 0;
  border-bottom:1px solid var(--line2)}
.fold-body .it b{color:var(--ink2);font-weight:600;font-size:11px}
.fold-body .it code{font-family:inherit;color:#B8CED8;background:rgba(126,205,224,.07);padding:0 3px}
.fold-body h4{color:var(--ink2);font-size:11px;font-weight:600;margin:8px 0 2px}
.fold-body .ex{color:var(--ink3)}
.fold-body .ex s{text-decoration:none;color:var(--amber)}
.foot{margin-top:16px;color:var(--ink3);font-size:10.5px;line-height:1.7;text-align:center}
.foot a{color:var(--ink2);text-decoration:none}
@media (max-width:380px){
  .page{padding:12px 10px 36px}
  h1{font-size:22px}
  .mini-grid{grid-template-columns:1fr}
}
</style>
</head>
<body>
<div class="page" id="app"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
  'use strict';
  var DATA = JSON.parse(document.getElementById('data').textContent);
  var S = DATA.sessions || [];
  var $ = function(id){ return document.getElementById(id); };
  var qs = new URLSearchParams(location.search);

  function idxOr(v, d){
    var n = parseInt(v, 10);
    return (isNaN(n) || n < 0 || n >= S.length) ? d : n;
  }
  var state = {
    a: idxOr(qs.get('a'), Math.max(0, S.length - 2)),
    b: idxOr(qs.get('b'), S.length - 1),
    metric: qs.get('metric') || 'v'
  };

  var METRICS = {
    v:    {label:'垂直速度', unit:'m/min', dp:1, better:'up',   hint:'单趟爬升 ÷ 用时，爬楼的「速度」'},
    dur:  {label:'用时',     unit:'s',     dp:0, better:'down', hint:'单趟从一楼爬到顶层的耗时'},
    hr:   {label:'趟均心率', unit:'bpm',   dp:0, better:'down', hint:'单趟平均心率（手表 lap 采样，看趋势）'},
    hrmax:{label:'峰值心率', unit:'bpm',   dp:0, better:'down', hint:'单趟最高心率，反映该趟的极限强度'},
    pwr:  {label:'功率',     unit:'W',     dp:0, better:'up',   hint:'单趟平均功率（需手表支持跑步功率）'},
    cad:  {label:'步频',     unit:'spm',   dp:0, better:'up',   hint:'单趟步频（爬楼步频）'}
  };

  function f1(n){ return (n === null || n === undefined || isNaN(n)) ? '—' : Number(n).toFixed(1); }
  function f0(n){ return (n === null || n === undefined || isNaN(n)) ? '—' : Math.round(Number(n)).toFixed(0); }
  function pct(b, a){ return (a === null || a === undefined || b === null || b === undefined || !a) ? null : (b / a - 1) * 100; }
  function sgn(n, dp){ var v = Number(n).toFixed(dp); return (v > 0 ? '+' : '') + v; }
  function fmtDur(s){
    if (s === null || s === undefined) return '—';
    s = Math.round(s);
    return Math.floor(s / 60) + '′' + String(s % 60).padStart(2, '0') + '″';
  }
  function esc(s){
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }
  function eff(s){  // 效率指数 = 趟均垂速 / 平均心率
    return (s && s.v && s.avg_hr) ? s.v / s.avg_hr : null;
  }
  function sessLabel(s, i){
    return s.week + ' · ' + s.date.slice(5).replace('-', '/') + ' · ' + s.short;
  }

  /* ---------- 判读：A(对照) → B(本次) ---------- */
  function judge(A, B){
    var dv = pct(B.v, A.v), dh = (B.avg_hr || 0) - (A.avg_hr || 0);
    var dl = pct(B.load, A.load);
    var de = pct(eff(B), eff(A));
    var same = A.sets === B.sets;
    var tag, cls, s;
    var pctTxt = dv === null ? '—' : (sgn(dv, 1) + '%');
    if (!same){
      tag = '结构不同 · 仅看趟均'; cls = 'warn';
      s = '两次课趟数不同（' + A.sets + ' 趟 vs ' + B.sets + ' 趟），总量不可直接比；' +
          '趟均垂直速度 ' + pctTxt + '、平均心率 ' + sgn(dh, 0) + ' bpm，仅作趋势参考。';
    } else if (dv >= 1.5 && dh <= 0){
      tag = '进步 · 效率提升'; cls = 'good';
      s = '同样 ' + A.sets + ' 趟，用时更短、心率更低、负荷更轻 —— 在更低的生理成本下完成相同刺激。';
    } else if (dv >= 1.5 && dh > 0){
      tag = '进步 · 能力提升'; cls = 'good';
      s = '同样 ' + A.sets + ' 趟，垂速更快（' + pctTxt + '），但平均心率高 ' + sgn(dh, 0) +
          ' bpm → 强度也更高，留意恢复。';
    } else if (dv <= -1.5 && dh >= 0){
      tag = '退步 · 需恢复'; cls = 'bad';
      s = '同样 ' + A.sets + ' 趟，垂速慢了 ' + Math.abs(dv).toFixed(1) + '%，心率还没降（' +
          sgn(dh, 0) + ' bpm）→ 可能疲劳或状态欠佳，先睡够再练。';
    } else if (dv <= -1.5 && dh < 0){
      tag = '降量 · 主动控强度'; cls = 'warn';
      s = '垂速慢 ' + Math.abs(dv).toFixed(1) + '%，但心率低 ' + Math.abs(dh).toFixed(0) +
          ' bpm → 更像刻意控强度；看同期睡眠 / HRV 再判断。';
    } else if (dh <= -3){
      tag = '强度下降 · 更轻松'; cls = 'warn';
      s = '垂速基本持平（' + pctTxt + '），心率低 ' + Math.abs(dh).toFixed(0) +
          ' bpm → 同样速度更轻松。';
    } else if (dh >= 3){
      tag = '强度升高 · 更吃力'; cls = 'warn';
      s = '垂速基本持平（' + pctTxt + '），心率高 ' + sgn(dh, 0) + ' bpm → 同样速度更吃力。';
    } else {
      tag = '持平'; cls = 'flat';
      s = '同样 ' + A.sets + ' 趟，垂速 ' + pctTxt + '、心率 ' + sgn(dh, 0) + ' bpm → 基本持平。';
    }
    return {tag: tag, cls: cls, text: s, dv: dv, dh: dh, dl: dl, de: de, same: same};
  }

  /* ---------- 小工具：SVG ---------- */
  function niceTicks(min, max, n){
    if (min === max){ min -= 1; max += 1; }
    var span = max - min;
    var mag = Math.pow(10, Math.floor(Math.log10(span / n)));
    var cand = [1, 2, 5];
    var best = mag * 10;              // 兜底：不满足密度就退一档（10×mag），避免 1 步长刷满刻度
    for (var i = 0; i < cand.length; i++){
      var st = cand[i] * mag;
      if (span / st <= n * 1.35){ best = st; break; }
    }
    var lo = Math.floor(min / best) * best, hi = Math.ceil(max / best) * best;
    var out = [];
    for (var v = lo; v <= hi + best * 0.001; v += best) out.push(+v.toFixed(6));
    return {lo: lo, hi: hi, ticks: out};
  }
  function fmtTick(t){ return Number.isInteger(t) ? String(t) : Number(t).toFixed(1); }
  function svgEl(w, h, inner){
    return '<svg viewBox="0 0 ' + w + ' ' + h + '" width="' + w + '" height="' + h + '" ' +
      'role="img" preserveAspectRatio="xMidYMid meet">' + inner + '</svg>';
  }
  /* ---------- 逐趟对比折线图 ---------- */
  function drawFocus(){
    var A = S[state.a], B = S[state.b];
    var m = METRICS[state.metric] || METRICS.v;
    var key = state.metric;
    var W = 480, H = 226, L = 34, R = 8, T = 26, Bm = 26;
    var pw = W - L - R, ph = H - T - Bm;
    var nMax = Math.max(A.laps.length, B.laps.length);
    var vals = [];
    A.laps.concat(B.laps).forEach(function(l){
      if (l[key] !== null && l[key] !== undefined) vals.push(Number(l[key]));
    });
    if (!vals.length){ $('focusChart').innerHTML = '<p class="empty">该指标没有数据</p>'; return; }
    var vmin = Math.min.apply(null, vals), vmax = Math.max.apply(null, vals);
    var pad = Math.max((vmax - vmin) * 0.14, vmax * 0.025 || 1);
    var nt = niceTicks(vmin - pad, vmax + pad, 3);
    var lo = nt.lo, hi = nt.hi;
    function X(i){ return L + (i + 0.5) / nMax * pw; }
    function Y(v){ return T + (1 - (v - lo) / (hi - lo)) * ph; }
    var s = '';
    nt.ticks.forEach(function(t){
      var y = Y(t);
      s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + (W - R) + '" y2="' + y.toFixed(1) + '" stroke="rgba(126,205,224,.10)" stroke-width="1"/>';
      s += '<text x="' + (L - 5) + '" y="' + (y + 3).toFixed(1) + '" font-size="9.5" fill="#6F8A99" text-anchor="end">' +
        fmtTick(t) + '</text>';
    });
    for (var i = 0; i < nMax; i++){
      s += '<text x="' + X(i).toFixed(1) + '" y="' + (H - 7) + '" font-size="9.5" fill="#6F8A99" text-anchor="middle">第' + (i + 1) + '趟</text>';
    }
    s += '<text x="' + L + '" y="11" font-size="9.5" fill="#6F8A99">' + m.label + ' · ' + m.unit + '</text>';

    function drawSess(sess, color, isA){
      var out = '', path = '', pts = [];
      sess.laps.forEach(function(l, i){
        var v = l[key];
        if (v === null || v === undefined) return;
        var x = X(i), y = Y(Number(v));
        pts.push({x: x, y: y, v: Number(v), i: i, l: l});
        path += (path ? ' L' : 'M') + x.toFixed(1) + ',' + y.toFixed(1);
      });
      if (!path) return out;
      out += '<path d="' + path + '" fill="none" stroke="' + color + '" stroke-width="' +
        (isA ? '1.8' : '2.3') + '"' + (isA ? ' stroke-dasharray="4 3"' : '') +
        ' stroke-linejoin="round" stroke-linecap="round"/>';
      pts.forEach(function(p){
        var val = m.dp ? p.v.toFixed(m.dp) : Math.round(p.v);
        var tip = '第 ' + (p.i + 1) + ' 趟 · ' + sess.week + ' ' + sess.date.slice(5) + '：' + val + ' ' + m.unit +
          ' · 用时 ' + f0(p.l.dur) + ' s · 爬升 ' + f0(p.l.gain) + ' m';
        out += '<circle cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="' + (isA ? '3.1' : '3.5') +
          '" fill="' + (isA ? '#0C151B' : color) + '" stroke="' + color + '" stroke-width="1.7"><title>' +
          esc(tip) + '</title></circle>';
        // 只给 B（本次）标数值：两条线接近时双标签会互相压字，A 的数值看 hover 与明细表
        if (!isA){
          out += '<text x="' + p.x.toFixed(1) + '" y="' + (p.y - 9).toFixed(1) + '" font-size="9.5" fill="#8FE4EF" text-anchor="middle">' + val + '</text>';
        }
      });
      return out;
    }
    s += drawSess(A, '#7F98A8', true);
    s += drawSess(B, '#4EC4D6', false);
    $('focusChart').innerHTML = svgEl(W, H, s);
    $('focusLegend').innerHTML =
      '<span><i style="background:#7F98A8"></i>A · ' + esc(A.week) + ' ' + esc(A.date.slice(5)) + '</span>' +
      '<span><i style="background:var(--cyan)"></i>B · ' + esc(B.week) + ' ' + esc(B.date.slice(5)) + '</span>' +
      '<span style="color:var(--ink3)">' + esc(m.hint) + '</span>';
    var hint = '';
    if (key === 'v' || key === 'dur'){
      hint = '垂直速度 = 单趟爬升 ÷ 单趟用时 × 60。同趟序对齐后，两条线的垂直距离就是「同疲劳下的效率差」。';
    } else if (key === 'hr'){
      hint = '单趟心率来自手表 lap 统计，个别趟可能偏低（采样/起步延迟）—— 看整条趋势与课程平均心率，不追单点。';
    } else if (key === 'hrmax'){
      hint = '峰值心率反映单趟最吃力处；它高不一定是坏事，结合垂速看「更快是否更省」。';
    } else if (key === 'pwr'){
      hint = '功率是需要手表支持跑步功率的通道；没有功率的课会留空。';
    } else if (key === 'cad'){
      hint = '爬楼步频通常 150–170 spm；步子快而稳说明节奏没散。';
    }
    $('focusHint').innerHTML = esc(hint);
  }

  /* ---------- 趋势小图 ---------- */
  function miniLine(vals, labels, unit, accentIdx, opt){
    opt = opt || {};
    var W = 226, H = 152, L = 30, R = 8, T = 20, Bm = 20;
    var pw = W - L - R, ph = H - T - Bm;
    var vmin = Math.min.apply(null, vals), vmax = Math.max.apply(null, vals);
    var pad = Math.max((vmax - vmin) * 0.22, vmax * 0.02);
    var nt = niceTicks(vmin - pad, vmax + pad, 2);
    var lo = nt.lo, hi = nt.hi;
    function X(i){ return L + (vals.length === 1 ? pw / 2 : i / (vals.length - 1) * pw); }
    function Y(v){ return T + (1 - (v - lo) / (hi - lo)) * ph; }
    var s = '';
    nt.ticks.forEach(function(t){
      var y = Y(t);
      s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + (W - R) + '" y2="' + y.toFixed(1) + '" stroke="rgba(126,205,224,.10)" stroke-width="1"/>';
      s += '<text x="' + (L - 4) + '" y="' + (y + 3).toFixed(1) + '" font-size="9" fill="#6F8A99" text-anchor="end">' + fmtTick(t) + '</text>';
    });
    var path = '';
    for (var i = 0; i < vals.length; i++){
      var x = X(i), y = Y(vals[i]);
      path += (path ? ' L' : 'M') + x.toFixed(1) + ',' + y.toFixed(1);
    }
    s += '<path d="' + path + '" fill="none" stroke="#4EC4D6" stroke-width="2" stroke-linejoin="round"/>';
    for (var i = 0; i < vals.length; i++){
      var x = X(i), y = Y(vals[i]);
      var hollow = opt.hollow && opt.hollow[i];
      s += '<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="3.3" fill="' + (hollow ? '#0C151B' : '#4EC4D6') + '" stroke="#4EC4D6" stroke-width="1.6"/>';
      s += '<text x="' + x.toFixed(1) + '" y="' + (y - 8).toFixed(1) + '" font-size="9" fill="#9FD8E2" text-anchor="middle">' + opt.fmt(vals[i]) + '</text>';
      s += '<text x="' + x.toFixed(1) + '" y="' + (H - 6) + '" font-size="9" fill="#6F8A99" text-anchor="middle">' + esc(labels[i]) + '</text>';
    }
    return svgEl(W, H, s);
  }

  function drawScatter(){
    var W = 480, H = 212, L = 38, R = 16, T = 22, Bm = 26;
    var pw = W - L - R, ph = H - T - Bm;
    var xs = S.map(function(s){ return Number(s.avg_hr); });
    var ys = S.map(function(s){ return Number(s.v); });
    var xmin = Math.min.apply(null, xs), xmax = Math.max.apply(null, xs);
    var ymin = Math.min.apply(null, ys), ymax = Math.max.apply(null, ys);
    var xp = Math.max((xmax - xmin) * 0.18, 2), yp = Math.max((ymax - ymin) * 0.22, 0.8);
    var ntx = niceTicks(xmin - xp, xmax + xp, 3), nty = niceTicks(ymin - yp, ymax + yp, 3);
    function X(v){ return L + (v - ntx.lo) / (ntx.hi - ntx.lo) * pw; }
    function Y(v){ return T + (1 - (v - nty.lo) / (nty.hi - nty.lo)) * ph; }
    var s = '';
    nty.ticks.forEach(function(t){
      var y = Y(t);
      s += '<line x1="' + L + '" y1="' + y.toFixed(1) + '" x2="' + (W - R) + '" y2="' + y.toFixed(1) + '" stroke="rgba(126,205,224,.10)" stroke-width="1"/>';
      s += '<text x="' + (L - 5) + '" y="' + (y + 3).toFixed(1) + '" font-size="9.5" fill="#6F8A99" text-anchor="end">' + fmtTick(t) + '</text>';
    });
    ntx.ticks.forEach(function(t){
      var x = X(t);
      s += '<text x="' + x.toFixed(1) + '" y="' + (H - 8) + '" font-size="9.5" fill="#6F8A99" text-anchor="middle">' + fmtTick(t) + '</text>';
    });
    s += '<text x="' + (L + 2) + '" y="11" font-size="9.5" fill="#6F8A99">趟均垂直速度 m/min ↑</text>';
    s += '<text x="' + (W - R) + '" y="' + (H - 2) + '" font-size="9.5" fill="#6F8A99" text-anchor="end">平均心率 bpm →</text>';
    // 时间连线
    var lp = '';
    S.forEach(function(sc, i){
      var x = X(Number(sc.avg_hr)), y = Y(Number(sc.v));
      lp += (lp ? ' L' : 'M') + x.toFixed(1) + ',' + y.toFixed(1);
    });
    s += '<path d="' + lp + '" fill="none" stroke="rgba(126,205,224,.28)" stroke-width="1.2" stroke-dasharray="3 3"/>';
    S.forEach(function(sc, i){
      var x = X(Number(sc.avg_hr)), y = Y(Number(sc.v));
      var hollow = sc.sets <= 4;
      var isLast = i === S.length - 1;
      s += '<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="' + (isLast ? 5 : 4) + '" fill="' +
        (hollow ? '#0C151B' : (isLast ? '#4EC4D6' : '#2B6E7C')) + '" stroke="#4EC4D6" stroke-width="1.8"/>';
      s += '<text x="' + (x + 7).toFixed(1) + '" y="' + (y - 6).toFixed(1) + '" font-size="9.5" fill="' +
        (isLast ? '#8FE4EF' : '#8FA9B6') + '">' + esc(sc.week) + (isLast ? ' · ' + sc.date.slice(5).replace('-', '/') : '') + '</text>';
      s += '<title>' + esc(sc.week) + ' ' + esc(sc.date) + ' · 平均心率 ' + f0(sc.avg_hr) + ' bpm · 趟均垂速 ' + f1(sc.v) + ' m/min · ' + sc.sets + ' 趟</title>';
    });
    $('scatter').innerHTML = svgEl(W, H, s);
  }

  /* ---------- 页面渲染 ---------- */
  function render(){
    var A = S[state.a], B = S[state.b];
    var j = judge(A, B);
    var m = METRICS[state.metric];
    var html = '';

    /* 头部 */
    html += '<header class="hd">' +
      '<div class="kicker">同类训练对比 · 样例</div>' +
      '<h1>' + esc(DATA.head).replace(esc(DATA.topic), '<em>' + esc(DATA.topic) + '</em>') + '</h1>' +
      '<p class="sub">' + DATA.n + ' 次课 · ' + esc(DATA.range) + ' · ' + esc(DATA.subtitle) + '</p>' +
      '</header>';

    /* 判断卡 */
    function kpi(label, a, b, goodWhenUp, unit, fmt){
      var d = pct(b, a);
      var cls = (goodWhenUp === null || goodWhenUp === undefined || d === null) ? 'neu'
        : (d > 0.05 ? (goodWhenUp ? 'up' : 'down') : (d < -0.05 ? (goodWhenUp ? 'down' : 'up') : 'neu'));
      var arrow = d === null ? '' : (d > 0 ? '↑' : (d < 0 ? '↓' : '→'));
      return '<div class="kpi"><div class="kl"><span>' + label + '</span>' +
        (d === null ? '' : '<em class="dl ' + cls + '">' + arrow + ' ' + Math.abs(d).toFixed(1) + '%</em>') +
        '</div><b>' + fmt(a) + ' <i>→</i> ' + fmt(b) + '</b> <small>' + unit + '</small></div>';
    }
    html += '<section class="card cut">' +
      '<div class="row"><div class="muted" style="color:var(--ink2);font-size:12px">对比 ' +
        '<b style="color:var(--ink)">' + esc(A.week) + '</b> → <b style="color:var(--ink)">' + esc(B.week) + '</b>' +
        ' <span class="muted">' + esc(A.date.slice(5).replace('-', '/')) + ' → ' + esc(B.date.slice(5).replace('-', '/')) + '</span></div>' +
        '<span class="pill ' + j.cls + '">' + esc(j.tag) + '</span></div>' +
      '<p class="verdict">' + esc(j.text).replace(esc(B.week), '<b>' + esc(B.week) + '</b>') + '</p>' +
      '<div class="kpis">' +
        kpi('趟均垂直速度', A.v, B.v, true, 'm/min', f1) +
        kpi('趟均用时', A.work_dur / A.sets, B.work_dur / B.sets, false, 's', f0) +
        kpi('平均心率', A.avg_hr, B.avg_hr, false, 'bpm', f0) +
        kpi('训练负荷', A.load, B.load, null, '', f0) +
      '</div>' +
      '<p class="note">效率指数（垂速 ÷ 心率）：<b>' + (eff(A) ? eff(A).toFixed(3) : '—') + ' → ' +
        (eff(B) ? eff(B).toFixed(3) : '—') + '</b>' +
        (j.de !== null ? '（' + (j.de >= 0 ? '+' : '') + j.de.toFixed(1) + '%）' : '') +
        '。' + esc(condLine(A, B)) + '</p>' +
      '</section>';

    /* 逐趟对比 */
    html += '<section class="card"><div class="row"><h2>逐趟对比</h2>' +
      '<span class="muted">按趟序对齐，看后程掉没掉</span></div>' +
      '<div class="abl"><span>A</span><select id="selA" onchange="window.CMP.setA(this.value)">' +
      opts(state.a) + '</select><span class="to">→</span><span>B</span>' +
      '<select id="selB" onchange="window.CMP.setB(this.value)">' + opts(state.b) + '</select></div>' +
      '<div class="seg" id="seg">' + segButtons() + '</div>' +
      '<div class="chart" id="focusChart"></div>' +
      '<div class="legend" id="focusLegend"></div>' +
      '<p class="hint" id="focusHint"></p>' +
      '<div class="row" style="margin-top:8px;justify-content:flex-start;gap:6px">' +
        quickBtn('最近两次', S.length - 2, S.length - 1) +
        quickBtn('首尾对比', 0, S.length - 1) +
        '<span class="muted">快速对比</span></div>' +
      '</section>';

    /* 趋势 */
    html += '<section class="card"><div class="row"><h2>全部 ' + DATA.n + ' 次 · 趋势</h2>' +
      '<span class="muted">空心点 = 4 趟课 · 实心点 = 6 趟课</span></div>' +
      '<div class="mini-grid">' +
        '<div><div class="mini-h">趟均垂直速度<em>m/min</em></div><div id="trV"></div></div>' +
        '<div><div class="mini-h">平均心率<em>bpm</em></div><div id="trHR"></div></div>' +
      '</div>' +
      '<div class="mini-h" style="margin-top:10px">效率图<em>越靠左上 = 用更低心率跑出更高垂直速度</em></div>' +
      '<div id="scatter"></div>' +
      '</section>';

    /* 明细表 */
    html += '<section class="card"><div class="row"><h2>每趟明细</h2>' +
      '<span class="muted">选中对比的 A / B 两次</span></div>' + tableFor(A, 'A') + tableFor(B, 'B') +
      '</section>';

    /* 条件 */
    html += '<section class="card"><h2>当次条件</h2>' + condTable(A, B) +
      '<p class="hint">判断训练效果前先看条件：如果本次睡眠/HRV 更差却练得更好，提升更可信；' +
      '如果条件明显更好，进步可能要打折扣。</p></section>';

    /* 识别说明 */
    html += '<details class="card fold"><summary>这 ' + DATA.n + ' 次是怎么归到一组的？</summary>' +
      '<div class="fold-body">' + howBody() + '</div></details>';

    /* 口径 */
    html += '<details class="card fold"><summary>判定口径与局限</summary><div class="fold-body">' +
      '<div class="it"><b>垂直速度</b><span>单趟爬升 ÷ 单趟用时 × 60（m/min）。爬楼课的距离是楼层折算的，' +
        '配速/步幅没有意义，所以用垂速作为「输出」。</span></div>' +
      '<div class="it"><b>效率指数</b><span>趟均垂直速度 ÷ 课程平均心率。越高 = 同样心率产出越多，' +
        '同结构课之间可比。</span></div>' +
      '<div class="it"><b>判读规则</b><span>趟数相同才做「同样 N 趟」直接对比：垂速 ≥ +1.5% 且心率不升 → ' +
        '进步·效率提升；垂速 ≤ −1.5% 且心率不降 → 退步；其余按心率/负荷变化归到持平或强度变化。' +
        '趟数不同只做趟均趋势参考。</span></div>' +
      '<div class="it"><b>后程稳定</b><span>把趟按前后半程分组，后半程垂速 ÷ 前半程垂速 = 衰减比（&gt;1 表示后程更快）。</span></div>' +
      '<div class="it"><b>局限</b><span>单次数据受睡眠、气温、饮水、手表心率采样影响；建议连续 2–3 次同向变化再下结论。' +
        '旧课的分圈可能由手表事后补全，与课表标记不一致时按实测结构（每趟爬升）识别。</span></div>' +
      '</div></details>';

    html += '<p class="foot">样例原型 · 真实数据来自本机 garmin.db（' + DATA.n + ' 次课）· 生成于 ' +
      esc(DATA.generated) + '</p>';

    $('app').innerHTML = html;

    /* 渲染后填图 */
    drawFocus();
    drawTrends();
    drawScatter();
  }

  function opts(sel){
    return S.map(function(s, i){
      return '<option value="' + i + '"' + (i === sel ? ' selected' : '') + '>' +
        esc(sessLabel(s, i)) + '</option>';
    }).join('');
  }
  function segButtons(){
    return Object.keys(METRICS).map(function(k){
      return '<button type="button" class="' + (k === state.metric ? 'on' : '') +
        '" onclick="window.CMP.setMetric(\'' + k + '\')">' + METRICS[k].label + '</button>';
    }).join('');
  }
  function quickBtn(label, a, b){
    return '<button type="button" class="seg-btn" style="background:transparent;border:1px solid var(--line2);' +
      'color:var(--ink2);font-family:inherit;font-size:11px;line-height:1;padding:4px 8px;cursor:pointer" ' +
      'onclick="window.CMP.setPair(' + a + ',' + b + ')">' + label + '</button>';
  }

  function condLine(A, B){
    var a = [], b = [];
    if (A.sleep_score != null) a.push('睡眠 ' + A.sleep_score + ' 分');
    if (B.sleep_score != null) b.push('睡眠 ' + B.sleep_score + ' 分');
    if (A.hrv != null) a.push('HRV ' + A.hrv);
    if (B.hrv != null) b.push('HRV ' + B.hrv);
    if (A.temp_c != null) a.push('气温 ' + A.temp_c + '℃');
    if (B.temp_c != null) b.push('气温 ' + B.temp_c + '℃');
    if (!a.length) return '';
    return '当次条件｜A：' + a.join(' · ') + '；B：' + b.join(' · ') + '。';
  }

  function tableFor(sess, side){
    var rows = sess.laps.map(function(l){
      return '<tr><td>第 ' + l.n + ' 趟</td>' +
        '<td>' + f0(l.dur) + '</td>' +
        '<td>' + f0(l.gain) + '</td>' +
        '<td class="' + (l.v === sess.bestV ? 'best' : '') + '">' + f1(l.v) + '</td>' +
        '<td>' + f0(l.hr) + '</td>' +
        '<td>' + f0(l.hrmax) + '</td>' +
        '<td>' + f0(l.pwr) + '</td>' +
        '<td class="dim">' + (l.rest_dur == null ? '—' : f0(l.rest_dur) + 's') + '</td></tr>';
    }).join('');
    return '<div class="tbl-h"><b>' + side + ' · ' + esc(sess.week) + '</b>' +
      '<span>' + esc(sess.date.slice(5).replace('-', '/')) + ' · ' + sess.sets + ' 趟 · 总趟时 ' +
      fmtDur(sess.work_dur) + ' · 垂速 ' + f1(sess.v) + ' m/min · 均心率 ' + f0(sess.avg_hr) + '</span></div>' +
      '<table><colgroup><col style="width:15%"><col style="width:11%"><col style="width:11%">' +
      '<col style="width:14%"><col style="width:11%"><col style="width:11%"><col style="width:11%">' +
      '<col style="width:14%"></colgroup>' +
      '<thead><tr><th>趟</th><th>用时 s</th><th>爬升 m</th><th>垂速</th><th>均心率</th>' +
      '<th>峰值</th><th>功率 W</th><th>恢复</th></tr></thead><tbody>' + rows + '</tbody></table>';
  }

  function condTable(A, B){
    function row(k, fn){
      return '<div class="k">' + k + '</div><div class="a">' + fn(A) + '</div><div class="b">' + fn(B) + '</div>';
    }
    return '<div class="cond">' +
      '<div class="h">指标</div>' +
      '<div class="h a" style="text-align:right">A · ' + esc(A.week) + '</div>' +
      '<div class="h b" style="text-align:right">B · ' + esc(B.week) + '</div>' +
      row('睡眠评分', function(s){ return s.sleep_score == null ? '—' : s.sleep_score + ' 分'; }) +
      row('睡眠时长', function(s){ return s.sleep_h == null ? '—' : s.sleep_h + ' h'; }) +
      row('夜间 HRV', function(s){ return s.hrv == null ? '—' : f0(s.hrv); }) +
      row('静息心率', function(s){ return s.rhr == null ? '—' : s.rhr + ' bpm'; }) +
      row('气温', function(s){ return s.temp_c == null ? '—' : s.temp_c + ' ℃ ' + (s.weather || ''); }) +
      row('训练效果', function(s){ return (s.te_aero == null ? '—' : '有氧 ' + s.te_aero + ' / 无氧 ' + s.te_anaero); }) +
      '</div>';
  }

  function howBody(){
    var h = DATA.how || {};
    var out = (h.items || []).map(function(it){
      return '<div class="it"><b>' + esc(it.k) + '</b><span>' + esc(it.v) + '</span></div>';
    }).join('');
    if (h.excluded && h.excluded.length){
      out += '<h4>没有并进这组的课</h4>' + h.excluded.map(function(x){
        return '<div class="it"><b>' + esc(x.date) + '</b><span>' + esc(x.name) + ' —— <span class="ex">' + esc(x.why) + '</span></span></div>';
      }).join('');
    }
    return out;
  }

  function drawTrends(){
    var labels = S.map(function(s){ return s.week; });
    var hollow = S.map(function(s){ return s.sets <= 4; });
    var vs = S.map(function(s){ return Number(s.v); });
    var hr = S.map(function(s){ return Number(s.avg_hr); });
    $('trV').innerHTML = miniLine(vs, labels, 'm/min', S.length - 1, {fmt: function(v){ return v.toFixed(1); }, hollow: hollow});
    $('trHR').innerHTML = miniLine(hr, labels, 'bpm', S.length - 1, {fmt: function(v){ return Math.round(v); }, hollow: hollow});
  }

  /* 交互入口 */
  window.CMP = {
    setA: function(v){ state.a = idxOr(v, state.a); render(); },
    setB: function(v){ state.b = idxOr(v, state.b); render(); },
    setMetric: function(k){ if (METRICS[k]){ state.metric = k; render(); } },
    setPair: function(a, b){ state.a = idxOr(a, state.a); state.b = idxOr(b, state.b); render(); }
  };

  // 每趟最快垂速标记（用于表格高亮）
  S.forEach(function(s){
    var best = null;
    s.laps.forEach(function(l){ if (l.v != null && (best === null || l.v > best)) best = l.v; });
    s.bestV = best;
  });

  render();
})();
</script>
</body>
</html>
"""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEF_DB))
    ap.add_argument("--out", default=str(DEF_OUT))
    args = ap.parse_args(argv)
    data = build(Path(args.db))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    html = HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    out.write_text(html, encoding="utf-8")
    print(f"写出 {out}（{len(html)} 字节，{data['n']} 次课："
          + ", ".join(f"{s['week']} {s['sets']}趟" for s in data["sessions"]) + "）")


if __name__ == "__main__":
    main()
