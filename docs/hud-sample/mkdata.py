import base64
import json
import math
import sqlite3
import sys
from pathlib import Path

AID = sys.argv[1] if len(sys.argv) > 1 else "666939358"
c = sqlite3.connect("data/garmin.db"); c.row_factory = sqlite3.Row
row = c.execute("select * from activities where activity_id=?", (AID,)).fetchone()
d = json.loads(c.execute("select payload from activity_detail where activity_id=?", (AID,)).fetchone()["payload"])
rt, pts = d["route"], d["series"]["points"]
t0 = rt["t0"]; T, D, HR, V = rt["t"], rt["d"], rt["hr"], rt["v"]
n = rt["n"]
dur = row["duration_s"]; dist = row["distance_m"]

def at(arr, i):  # 线性插值到精确时刻
    i = max(0, min(n - 1, i)); return arr[i]

def sample(t_rel):
    """t_rel 秒 → (dist_m, hr, pace_s, cad)。"""
    # 定位当前点（线性插值）
    i = next((k for k in range(n) if T[k] >= t_rel), n - 1)
    j = max(0, i - 1)
    span = (T[i] - T[j]) or 1
    f = max(0.0, min(1.0, (t_rel - T[j]) / span))
    dist_m = D[j] + (D[i] - D[j]) * f
    hr_v = [(x or 0) for x in HR]
    h = ((hr_v[j] + hr_v[i]) / 2) if (hr_v[j] and hr_v[i]) else (hr_v[i] or hr_v[j])

    # 配速：向两侧各张 15 秒，取实际跨度算平均。轨迹点在暂停/丢星处
    # 可能隔 30 秒才有一个，窗口太窄会取到同一点（dd=0 → 没有配速）。
    ia = max(0, next((k for k in range(n - 1, -1, -1) if T[k] <= t_rel - 15), 0))
    ib = min(n - 1, next((k for k in range(n) if T[k] >= t_rel + 15), n - 1))
    dd = D[ib] - D[ia]
    dt2 = T[ib] - T[ia]
    pace = (dt2 / (dd / 1000)) if dd > 20 and dt2 > 0 else None

    # 步频：series 里 35 秒左右一个点，取最近两点插值（步频变化慢，够用）
    ep = t0 / 1000 + t_rel   # t0 是毫秒，series 的 t 是秒
    cand = [q for q in pts if q.get("cad")]
    cad = None
    if cand:
        near = sorted(cand, key=lambda q: abs(q["t"] - ep))[:2]
        if abs(near[0]["t"] - ep) <= 180:
            cad = near[0]["cad"]
            if len(near) == 2:
                d1 = abs(near[0]["t"] - ep); d2 = abs(near[1]["t"] - ep)
                if d1 + d2 > 0:
                    cad = (near[0]["cad"] * d2 + near[1]["cad"] * d1) / (d1 + d2)
    return dist_m, h, pace, cad


# 轨迹投影：先按主轴旋转，再等比铺满。
# 为什么必须旋转：45 km 往返跑的几何是一条细长线，直接塞进 300x86 的框里
# 会缩成一小撮（长度被短边决定），进度条完全看不出走到哪；旋转到主轴水平
# 之后，进度就是「从左往右」，和进度条这个隐喻一致。
lats, lons = rt["lat"], rt["lon"]
lat0 = sum(lats) / len(lats)
xs0 = [lo * math.cos(math.radians(lat0)) for lo in lons]
ys0 = [-la for la in lats]
mx, my = sum(xs0) / len(xs0), sum(ys0) / len(ys0)
dx = [x - mx for x in xs0]
dy = [y - my for y in ys0]
sxx = sum(a * a for a in dx)
syy = sum(b * b for b in dy)
sxy = sum(a * b for a, b in zip(dx, dy))
theta = 0.5 * math.atan2(2 * sxy, sxx - syy)
ct, st = math.cos(-theta), math.sin(-theta)
rx = [a * ct - b * st for a, b in zip(dx, dy)]
ry = [a * st + b * ct for a, b in zip(dx, dy)]
# 主轴总在 x 方向：若旋转后 x 跨度小于 y，再转 90°
if (max(ry) - min(ry)) > (max(rx) - min(rx)):
    rx, ry = ry, [-x for x in rx]
# 进度从「起点在左」开始：x 递减就整体镜像
if rx[-1] < rx[0]:
    rx = [-x for x in rx]

BW, BH = 470, 104          # 迷你轨迹绘制区（CSS px）
minx, maxx, miny, maxy = min(rx), max(rx), min(ry), max(ry)
s = min(BW / max(1e-9, maxx - minx), BH / max(1e-9, maxy - miny))
ox = (BW - (maxx - minx) * s) / 2
oy = (BH - (maxy - miny) * s) / 2
proj = [((x - minx) * s + ox, (y - miny) * s + oy) for x, y in zip(rx, ry)]

# 片段：真实场景里视频只覆盖整场的一小段（拍 4 分钟，活动 5:48）。
# 三层信息必须都表达：整场轨迹（暗）、本段覆盖范围（绿带）、当前播放头（白点）。
WIN = 600                             # 本段时长（10 分钟）


def _hr_ratio(t0s: float, t1s: float) -> float:
    """窗口内心率非空的比例。"""
    idx = [i for i in range(n) if t0s <= T[i] <= t1s]
    return (sum(1 for i in idx if HR[i]) / len(idx)) if idx else 0.0


# 不要随手取「整场 40%」：这次活动 41 分钟左右心率带掉了一段，撞上去就是
# 「心率 —、配速 —」，看着像数据坏了。自动挑心率最完整、且在跑的 10 分钟。
_cands = [t for t in range(1200, max(1300, int(dur) - WIN - 60), 120)]
_t0 = max(_cands, key=lambda s0: _hr_ratio(s0, s0 + WIN))
SEG_A, SEG_B = _t0 / dur, (_t0 + WIN) / dur
T_A, T_B = float(_t0), float(_t0 + WIN)


def dist_at(tt):
    i = next((k for k in range(n) if T[k] >= tt), n - 1)
    j = max(0, i - 1)
    sp = (T[i] - T[j]) or 1
    f2 = max(0.0, min(1.0, (tt - T[j]) / sp))
    return D[j] + (D[i] - D[j]) * f2


seg_path = [[round(x, 1), round(y, 1)]
            for (x, y), tt in zip(proj, T) if T_A <= tt <= T_B]

# 三帧都要挑「在跑」的时刻：段内可能有补给/等红灯，随手取百分比会撞上
# 心率 98、配速为空的那几秒（第一版就这样，看着像数据坏了）。
# 把本段三等分，每段里挑一个跑动中的采样点；都没有就退回该段中点。
def _pick_in(lo: float, hi: float) -> float:
    best = None
    for k in range(1, 41):
        fseg = lo + (hi - lo) * k / 40
        _dm, _hr, _pace, _cad = sample(T_A + (T_B - T_A) * fseg)
        if _pace and 230 <= _pace <= 430 and (_hr or 0) > 105 and (_cad or 0) > 150:
            best = fseg
            if abs(fseg - (lo + hi) / 2) < (hi - lo) * 0.16:
                break
    return round(best if best is not None else (lo + hi) / 2, 3)


picks = [_pick_in(0.04, 0.34), _pick_in(0.34, 0.66), _pick_in(0.66, 0.96)]

frames = []
for fseg in picks:
    t_rel = T_A + (T_B - T_A) * fseg
    dm, hr, pace, cad = sample(t_rel)
    played = [[round(x, 1), round(y, 1)]
              for (x, y), tt in zip(proj, T) if T_A <= tt <= t_rel] or seg_path[:1]
    frames.append({
        "frac": t_rel / dur,              # 整场进度（进度条右侧显示这个）
        "frac_seg": fseg,                 # 本段内进度
        "t": round(t_rel), "dist_m": round(dm),
        "hr": round(hr) if hr else None,
        "pace": round(pace) if pace else None,
        "cad": round(cad) if cad else None,
        "path": played,
    })

full = [[round(x, 1), round(y, 1)] for x, y in proj]
w = d.get("weather") or {}
out = {
    "aid": AID, "name": row["name"], "date": row["date"],
    "dist_m": round(dist), "dur_s": round(dur),
    "start": row["start_ts"],
    "weather": {"temp": w.get("temp_c"), "text": w.get("text"),
                "wind": w.get("wind_speed"), "hum": w.get("humidity"),
                "station": w.get("station")},
    "full": full, "frames": frames,
    "seg": {"a": round(SEG_A, 4), "b": round(SEG_B, 4),
            "t_a": round(T_A), "t_b": round(T_B),
            "dist_a": round(dist_at(T_A)), "dist_b": round(dist_at(T_B)),
            "path": seg_path},
    "hr_avg": d["summary"].get("hr_run_avg"), "cad_avg": d["summary"].get("cad_avg"),
}
# 背景图
img = Path(r"e:/Run/generated-images/Vertical_first_person_view_fro_2026-11-29T09-57-10.png")
out["bg"] = "data:image/png;base64," + base64.b64encode(img.read_bytes()).decode()
(Path(__file__).resolve().parent / "data.json").write_text(json.dumps(out), encoding="utf-8")
print("frames:", [(f["frac"], f["dist_m"], f["hr"], f["pace"], f["cad"]) for f in frames])
print("full pts:", len(full), "bg KB:", len(out["bg"]) // 1024)
