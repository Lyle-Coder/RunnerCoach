# -*- coding: utf-8 -*-
"""触发式主动洞察：只在条件命中时说，不每天造话术（P2 #13）。

五条规则（阈值全在下面常量里，唯一来源）：
  1. sleep_short  连续 2 晚睡眠 < 6.0 小时
  2. hrv_low      近 3 晚 HRV 连续低于个人基线 15%
  3. acwr_high    急慢性负荷比 > 1.3
  4. race_long    最近赛事 ≤ 21 天，近 14 天没有跑过 ≥ 目标距离的长距离
  5. source_stale 有数据源 3 天以上没有成功更新（source_health.last_ok_at）

口径统一：数据全部来自 `metrics.derive()`（已注入 race_days 与画像上下文），
赛事 km/名称用同一个 `event.nearest_upcoming()`——不另算一份。每条都带
「为什么提醒我」的数字依据；用户点「以后别提醒这类」后写
`data/insight_state.json`（永久静音，之后不再画这条）。

纯读 + 失败静默：没有把握就一条不说；洞察坏了绝不影响首页。
"""
from __future__ import annotations

import datetime as dt
import html as _H
import json
import os
import threading
from pathlib import Path

NIGHT_SHORT_H = 6.0          # 一晚睡不到几小时算「睡不够」
SLEEP_SHORT_NIGHTS = 2       # 连续几晚
HRV_LOW_RATIO = 0.85         # HRV 低于基线多少（15%）
HRV_LOW_DAYS = 3             # 连续几晚
ACWR_HIGH = 1.3              # 急慢性负荷比警戒线
RACE_DAYS = 21               # 赛前多少天开始盯长距离
LONG_WINDOW_DAYS = 14        # 看最近多少天有没有长距离
LONG_KM_FULL = 18.0          # 全马（≥35 km）的长距离门槛
LONG_KM_HALF = 12.0          # 半马（18–35 km）的长距离门槛
LONG_KM_OTHER = 15.0         # 其他赛距
SOURCE_STALE_DAYS = 3        # 数据源几天没成功更新算「过期」

STATE_NAME = "insight_state.json"
_LOCK = threading.Lock()


def _esc(v) -> str:
    return _H.escape(str(v if v is not None else ""))


def _home() -> Path:
    env = os.environ.get("GARMIN_HOME")
    return Path(env).expanduser() if env else Path(__file__).resolve().parent.parent


def state_path(path: Path | None = None) -> Path:
    p = Path(path) if path else (_home() / "data" / STATE_NAME)
    return p if p.suffix == ".json" else p / STATE_NAME


def muted(path: Path | None = None) -> set:
    """已静音的洞察 key 集合（读不到给空集）。"""
    try:
        d = json.loads(state_path(path).read_text(encoding="utf-8"))
        m = d.get("muted") if isinstance(d, dict) else None
        return set(str(k) for k in (m.keys() if isinstance(m, dict) else []))
    except Exception:              # noqa: BLE001
        return set()


def mute(key, path: Path | None = None) -> dict:
    """「以后别提醒这类」：永久静音一个 key；空 key 拒绝。"""
    k = str(key or "").strip()
    if not k:
        return {"ok": False, "error": "缺少要静音的提醒"}
    p = state_path(path)
    try:
        with _LOCK:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:      # noqa: BLE001
                d = {}
            if not isinstance(d, dict):
                d = {}
            m = d.get("muted") if isinstance(d.get("muted"), dict) else {}
            m[k] = dt.date.today().isoformat()
            d["muted"] = m
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True),
                           encoding="utf-8")
            os.replace(tmp, p)
    except Exception as e:         # noqa: BLE001 - 写不进也不拖垮首页
        return {"ok": False, "error": f"没记上：{type(e).__name__}"}
    return {"ok": True, "key": k}


def unmute(key=None, path: Path | None = None) -> dict:
    """恢复提醒：传 key 只恢复那一条；不传清空全部静音。"""
    p = state_path(path)
    try:
        with _LOCK:
            d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            if not isinstance(d, dict):
                d = {}
            if key:
                m = d.get("muted") if isinstance(d.get("muted"), dict) else {}
                m.pop(str(key), None)
                d["muted"] = m
            else:
                d["muted"] = {}
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True),
                           encoding="utf-8")
            os.replace(tmp, p)
    except Exception as e:         # noqa: BLE001
        return {"ok": False, "error": f"没记上：{type(e).__name__}"}
    return {"ok": True}


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:
        return None
    return f


def _health_rows() -> list[dict]:
    """每个数据源最近一次成功取数（`source_health` 聚合）。

    没有表 / 没记录 → 空列表（新用户不该被「数据源过期」提醒轰炸）。
    """
    try:
        import sqlite3

        from . import fetch as F

        con = sqlite3.connect(str(F.default_db()))
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                "SELECT source, MAX(last_ok_at) AS last_ok "
                "FROM source_health GROUP BY source").fetchall()
        finally:
            con.close()
        return [{"source": str(r["source"] or ""), "last_ok": str(r["last_ok"] or "")}
                for r in rows]
    except Exception:              # noqa: BLE001
        return []


def _race_info(today_s: str) -> dict | None:
    """最近一场未完赛赛事：`{days, km, name}`（千篇一律走 event.nearest_upcoming）。"""
    try:
        from . import event as EV

        ev = EV.nearest_upcoming(today=dt.date.fromisoformat(today_s))
        if not ev:
            return None
        return {"days": int(ev.get("days") or 0),
                "km": _num(ev.get("distance_km")),
                "name": str(ev.get("short") or ev.get("name") or "最近比赛")[:20]}
    except Exception:              # noqa: BLE001
        return None


def evaluate(res: dict, *, today: str = "", race: dict | None = None,
             acts: list | None = None, health: list | None = None) -> list[dict]:
    """纯函数：按五条规则评估，返回命中的洞察列表（不读库、不写文件）。"""
    res = res or {}
    try:
        d0 = dt.date.fromisoformat(str(today or dt.date.today().isoformat())[:10])
    except ValueError:
        d0 = dt.date.today()
    today_s = d0.isoformat()
    series = res.get("series") or {}
    hits: list[dict] = []

    # 1) 连续 N 晚睡不够（睡眠时长序列；缺的夜跳过，不补 0）
    sl = [(str(d)[:10], _num(v)) for d, v in (series.get("sleep_h") or [])]
    sl = [(d, v) for d, v in sl if v is not None]
    if len(sl) >= SLEEP_SHORT_NIGHTS:
        last = sl[-SLEEP_SHORT_NIGHTS:]
        if all(v < NIGHT_SHORT_H for _, v in last):
            vals = "、".join(f"{v:.1f}" for _, v in last)
            hits.append({
                "key": "sleep_short", "level": "warn",
                "title": f"连续 {len(last)} 晚睡不到 {NIGHT_SHORT_H:g} 小时",
                "why": f"最近 {len(last)} 晚睡眠 {vals} 小时；先补觉，强度课往后挪",
            })

    # 2) HRV 连续 N 晚低于个人基线 15%（基线用与恢复度同一个 M.baseline）
    hrv = [(str(d)[:10], _num(v)) for d, v in (series.get("hrv") or [])]
    hrv = [(d, v) for d, v in hrv if v is not None]
    try:
        from . import metrics as M

        base = M.baseline(res.get("history") or [], "hrv_night")
    except Exception:              # noqa: BLE001
        base = None
    if base and len(hrv) >= HRV_LOW_DAYS:
        last = hrv[-HRV_LOW_DAYS:]
        thr = float(base) * HRV_LOW_RATIO
        if all(v < thr for _, v in last):
            vals = "、".join(f"{v:.0f}" for _, v in last)
            hits.append({
                "key": "hrv_low", "level": "warn",
                "title": f"HRV 连续 {HRV_LOW_DAYS} 晚低于基线",
                "why": (f"最近 {HRV_LOW_DAYS} 晚 HRV {vals} ms，基线 {float(base):.0f} ms"
                        f"（低于基线 {round((1 - HRV_LOW_RATIO) * 100)}% 线）"),
            })

    # 3) 急性负荷比偏高（与恢复度 v2 的 ACWR 扣分口径同源：同一个 load.acwr）
    acwr = _num((res.get("load") or {}).get("acwr"))
    if acwr is not None and acwr > ACWR_HIGH:
        hits.append({
            "key": "acwr_high", "level": "warn",
            "title": f"近 7 天负荷比 {acwr:.2f}，偏高了",
            "why": f"急慢性负荷比 {acwr:.2f}（警戒 {ACWR_HIGH:g}）；这周先放缓加量",
        })

    # 4) 赛前窗口里没跑过长距离
    rd = res.get("race_days")
    if rd is None and isinstance(race, dict):
        rd = race.get("days")
    rd_i = None
    try:
        rd_i = int(rd) if rd is not None else None
    except (TypeError, ValueError):
        rd_i = None
    if rd_i is not None and 0 <= rd_i <= RACE_DAYS:
        rkm = _num((race or {}).get("km")) or 0.0
        long_km = (LONG_KM_FULL if rkm >= 35 else
                   LONG_KM_HALF if rkm >= 18 else LONG_KM_OTHER)
        since = (d0 - dt.timedelta(days=LONG_WINDOW_DAYS)).isoformat()
        ran: list[float] = []
        for a in (acts or []):
            if "run" not in str(a.get("type") or "").lower():
                continue
            if str(a.get("date") or "")[:10] < since:
                continue
            km = _num(a.get("distance_m"))
            if km is not None:
                ran.append(km / 1000.0)
        if not any(x >= long_km for x in ran):
            nm = str((race or {}).get("name") or "最近比赛")[:20]
            if ran:
                why = (f"赛前 {LONG_WINDOW_DAYS} 天里没有 ≥{long_km:g} km 的跑步"
                       f"（最长 {max(ran):.1f} km）")
            else:
                why = f"赛前 {LONG_WINDOW_DAYS} 天里还没有跑步记录（目标 ≥{long_km:g} km）"
            hits.append({
                "key": "race_long", "level": "info",
                "title": f"距{nm}还有 {rd_i} 天，近 {LONG_WINDOW_DAYS} 天没跑过长距离",
                "why": why,
            })

    # 5) 数据源多日没成功更新
    for h in (health or []):
        last = str(h.get("last_ok") or "")[:10]
        if not last:
            continue
        try:
            gap = (d0 - dt.date.fromisoformat(last)).days
        except ValueError:
            continue
        if gap >= SOURCE_STALE_DAYS:
            src = str(h.get("source") or "")
            try:
                from . import fetch as F

                nm = F.label(src)
            except Exception:      # noqa: BLE001
                nm = src
            hits.append({
                "key": "source_stale", "level": "info",
                "title": f"{nm} 已 {gap} 天没有更新",
                "why": f"最近一次成功取数是 {last}；去「我的」看看是不是登录过期了",
            })
    return hits


def build(store=None, today: str | None = None, res: dict | None = None, *,
          db=None, acts: list | None = None, health: list | None = None,
          race: dict | None = None) -> list[dict]:
    """读库 + 评估 + 过滤已静音；任何一步失败都返回空列表（首页不炸）。"""
    today_s = str(today or dt.date.today().isoformat())[:10]
    own = False
    try:
        if store is None:
            from . import appapi as A
            from .store import Store

            store = Store(A.DB)
            own = True
        if res is None:
            from . import metrics as M

            res = M.derive(store, today_s)
        if race is None:
            race = _race_info(today_s)
        if acts is None:
            try:
                since = (dt.date.fromisoformat(today_s)
                         - dt.timedelta(days=LONG_WINDOW_DAYS)).isoformat()
                acts = store.activities(since, today_s) or []
            except Exception:      # noqa: BLE001
                acts = []
        if health is None:
            health = _health_rows()
        hits = evaluate(res or {}, today=today_s, race=race, acts=acts, health=health)
    except Exception:              # noqa: BLE001 - 洞察算不出来就不说
        return []
    finally:
        if own and store is not None:
            try:
                store.conn.close()
            except Exception:      # noqa: BLE001
                pass
    off = muted()
    return [h for h in hits if str(h.get("key") or "") not in off]


def render(hits: list[dict] | None = None, *, db=None) -> str:
    """渲染「需要留意」区（`.ins`）：每条一行，带「为什么」与「以后别提醒」。"""
    hs = build(db=db) if hits is None else list(hits or [])
    if not hs:
        return ""
    rows = []
    for h in hs:
        lvl = str(h.get("level") or "info")
        rows.append(
            '<div class="ins-row">'
            f'<span class="ins-dot {_esc(lvl)}"></span>'
            '<div class="ins-main">'
            f'<b class="ins-t">{_esc(h.get("title") or "")}</b>'
            f'<div class="ins-why">为什么提醒我：{_esc(h.get("why") or "")}</div>'
            '</div>'
            '<form method="post" action="/__focus/mute">'
            f'<input type="hidden" name="key" value="{_esc(h.get("key") or "")}">'
            '<button class="btn ghost sm" type="submit">以后别提醒</button>'
            '</form></div>')
    return ('<div class="ins"><div class="ins-hd">需要留意</div>'
            + "".join(rows) + '</div>')
