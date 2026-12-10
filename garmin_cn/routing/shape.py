# -*- coding: utf-8 -*-
"""闭环 / 折返的选择与路线组装。

把「一段虚拟里程」变成「一条可跑的路线」，中间有三件事：

1. **形态优先**：能一条闭环就不折返，非折返不可也只折一次。统一按
   `score = 1.6·(段数-1) + 2.5·|L-D|/D + 0.55·(ρ-1)` 打分——多切一段
   等于长度差 6.4%，所以 30 km 会给「一条 30 km 环」而不是「两段 15 km」。
2. **硬窗口**：偏离目标 12% 直接出局。以前只按分排序，于是「单段最长
   43 km」会把 50 km 硬顶成 43 km，交出一条差 13.5% 的路线。
3. **组装**：把边序列摊成坐标点和剖面，并记录每一段的首尾下标，
   页面、GPX、海拔剖面都从这一份结构出。

高程在这里只是「边爬升累加」的示意值；真正的海拔由 `export.apply_dem`
用 DEM 逐点采样覆盖。两者分开是因为组装不依赖网络，而采样要。
"""
from __future__ import annotations

from .planner import Path as RoutePath
from .planner import _path_from_prev, build_loop

SEG_W, LEN_W, REP_W = 1.6, 2.5, 0.55     # 段数 / 长度误差 / 重复度
LOOP_SEEDS = (1, 2, 3)
LOOP_TOL = 0.12                           # 单环允许偏离目标 12%
# 单环搜索只在「可能真的存在」的尺度上做。经验路网里无重复闭环最大约 31 km，
# 42 km 以上必然无解；而一次搜索是 6 个种子 × 最多 40 个折返点 × 2 次 Dijkstra
# = 最多 480 次最短路，在服务器上要 40 秒（实测）。超过这个尺度直接走折返。
LOOP_MAX_M = 35_000.0
# 偏离目标超过这个比例就出局。12% 太松：50 km 会交出一条 44 km 的「单段折返」，
# 只因为少切一段（段数在评分里权重最高）。8% 让「44 vs 2×25」这种选择翻过来，
# 同时 42.2→43.0（2%）、21.1→21.5（1.9%）这些本来就贴的候选不受影响。
HARD_WINDOW = 0.08
BASE_ELE = 400.0                          # 剖面基准海拔（真实海拔由 DEM 补）


def round_trip(b: RoutePath) -> RoutePath:
    """原路往返：去 + 回（edge 反向，爬升 / 下降互换）。"""
    nodes = b.nodes + list(reversed(b.nodes[:-1]))
    edges = b.edges + list(reversed(b.edges))
    return RoutePath(nodes, edges, b.length_m * 2.0,
                     b.ascent_m + b.descent_m, b.descent_m + b.ascent_m)


def plan_score(total_m: float, target_m: float, segs: int, rho: float) -> float:
    """段数优先的统一评分：多切一段 = 长度差 6.4% 的代价。"""
    return (SEG_W * (segs - 1)
            + LEN_W * abs(total_m - target_m) / max(1.0, target_m)
            + REP_W * max(0.0, rho - 1.0))


def rho_of(laps, g) -> float:
    total = sum(p.length_m for p in laps)
    uniq = sum(g.edges[k].length_m for p in laps for k in set(p.edges))
    return total / max(1.0, uniq)


def loop_candidates(g, home, target_m, want=1):
    """单环：两条边不相交路径拼成的闭环，ρ=1。"""
    if target_m > LOOP_MAX_M:
        return []
    out = []
    for seed in LOOP_SEEDS:
        try:
            found = build_loop(g, home, target_m, 0.0, tol_dist=0.2,
                               max_b=40, seed=seed)
        except Exception:          # noqa: BLE001 - 单次搜索失败不该整页挂掉
            continue
        for p in found:
            if len(p.edges) < 8:
                continue
            if abs(p.length_m - target_m) / target_m <= LOOP_TOL:
                out.append(p)
        if len(out) >= want:
            break
    return out


def outback_candidate(g, home, dist, prev, target_m):
    """单段折返：挑「离起点半程」最接近的点，原路往返（ρ=2）。"""
    half = target_m / 2.0
    best = None
    for n, d in dist.items():
        if n == home or not (half * 0.80 <= d <= half * 1.12):
            continue
        key = abs(d - half)
        if best is None or key < best[0]:
            best = (key, n, d)
    if not best:
        return None
    p = _path_from_prev(g, home, best[1], prev)
    if not p or len(p.edges) < 6:
        return None
    return round_trip(p)


def _bucket_reps(dist, prev, home, target_m, unit=100.0, per_bucket=4):
    """按「往返 100 m 桶」挑代表节点，每桶最多 4 个不同方向。"""
    cap = target_m * 0.56
    keep: dict[int, list] = {}
    for n, d in dist.items():
        if n == home or d > cap or d < 600:
            continue
        q = int(round(2.0 * d / unit))
        if q < 12:
            continue
        slots = keep.setdefault(q, [])
        if len(slots) >= per_bucket:
            continue
        slots.append((d, n))
    return keep


def compose_dp(g, dist, prev, home, target_m, unit=100.0):
    """多段折返：段数最少的组合；同段数时优先「每段都够长」的均衡拆法。

    只按长度凑会得到 43.3 + 6.7 这种「全马 + 补 3 km」，掉头次数一样，
    但体验很差。这里要求每段至少占目标 22%，再在可行解里挑最小段最大的那个。
    """
    reps = _bucket_reps(dist, prev, home, target_m, unit)
    goal = int(round(target_m / unit))
    max_s = int(round(target_m * 1.10 / unit))
    qs = sorted(reps)
    if not qs:
        return None
    min_seg = max(12, int(round(goal * 0.22)))
    INF = 10 ** 9
    dp = [INF] * (max_s + 1)
    mn = [0] * (max_s + 1)
    pick = [None] * (max_s + 1)
    dp[0], mn[0] = 0, INF
    for s in range(1, max_s + 1):
        for q in qs:
            if q > s:
                break
            base = dp[s - q]
            if base >= INF:
                continue
            segs = base + 1
            low = q if mn[s - q] > q else mn[s - q]
            if segs < dp[s] or (segs == dp[s] and low > mn[s]):
                dp[s], mn[s], pick[s] = segs, low, q
    cands = [s for s in range(max(1, int(goal * 0.92)), max_s + 1)
             if dp[s] < INF and mn[s] >= min_seg]
    if not cands:
        cands = [s for s in range(max(1, int(goal * 0.92)), max_s + 1)
                 if dp[s] < INF]
    if not cands:
        return None
    s = min(cands, key=lambda x: (dp[x], abs(x - goal)))
    qseq = []
    while s > 0:
        q = pick[s]
        qseq.append(q)
        s -= q
    qseq.reverse()

    used, seq, last = set(), [], None
    for q in qseq:
        pool = reps.get(q) or []
        if not pool:
            near = min(reps, key=lambda k: abs(k - q))
            pool = reps[near]

        def val(item, _used=used, _last=last):
            _d, n = item
            p = _path_from_prev(g, home, n, prev)
            if not p:
                return -9.9
            new = sum(g.edges[k].length_m for k in p.edges if k not in _used)
            same = 1.0 if _last and tuple(p.edges) == _last else 0.0
            return new / max(1.0, p.length_m) - 0.8 * same

        _d, n = max(pool, key=val)
        p = _path_from_prev(g, home, n, prev)
        if not p:
            continue
        seq.append(round_trip(p))
        used |= set(p.edges)
        last = tuple(p.edges)
    return seq or None


def pick_plan(g, home, dist, prev, target_m, want_loop=True, loop_graph=None):
    """返回 (laps, kind, total_m, rho)：单环 > 单折返 > 多段折返。

    `loop_graph` 只给单环搜索用：传「跑过的路」子图能把最短路次数不变、
    每次代价降到 1/4（3.8 万边 → 8 千边，服务器单环搜索 3.6s → 0.9s）。
    找到的边在全图上同样有效（边对象是共享的），后面走路仍用全图。
    """
    best = None

    def offer(laps, kind):
        nonlocal best
        if not laps:
            return
        total = sum(p.length_m for p in laps)
        if abs(total - target_m) / target_m > HARD_WINDOW:
            return
        rho = 1.0 if kind == "familiar_loop" else rho_of(laps, g)
        sc = plan_score(total, target_m, len(laps), rho)
        if best is None or sc < best[0]:
            best = (sc, laps, kind, total, rho)

    if want_loop:
        for p in loop_candidates(loop_graph or g, home, target_m):
            offer([p], "familiar_loop")
        if best is not None and best[0] < 0.55:      # 单环已经很贴，不必再算折返
            return best[1:]

    rt = outback_candidate(g, home, dist, prev, target_m)
    if rt:
        offer([rt], "familiar_outback")

    seq = compose_dp(g, dist, prev, home, target_m)
    if seq:
        offer(seq, "familiar_outback")

    if best is None:
        return [], "familiar_outback", 0.0, 1.0
    return best[1:]


# ---------- 组装 ----------

def oriented(path, g):
    """按行进方向重算爬升 / 下降，避免 concat 反向段的口径错误。"""
    up = down = 0.0
    for i, key in enumerate(path.edges):
        e = g.edges[key]
        u, v = path.nodes[i], path.nodes[i + 1]
        if (u, v) == (e.a, e.b):
            up += e.ascent_m
            down += e.descent_m
        else:
            up += e.descent_m
            down += e.ascent_m
    return up, down


def build_route(g, home, target_km, laps, total_m, rho, kind,
                flatten=True) -> dict:
    """把边序列摊成 {coords, elev, laps}。

    `flatten=False` 用于「多段首尾相连的整条大环」：段与段之间海拔必须连续，
    逐段摊平会让剖面变成几个独立山头。
    """
    nodes, elev, lap_meta = [], [], []
    base = BASE_ELE
    for i, lap in enumerate(laps):
        start_idx = len(nodes)
        cur, prof = base, [base]
        for j, key in enumerate(lap.edges):
            e = g.edges[key]
            u, v = lap.nodes[j], lap.nodes[j + 1]
            up, down = ((e.ascent_m, e.descent_m) if (u, v) == (e.a, e.b)
                        else (e.descent_m, e.ascent_m))
            cur += up - down
            prof.append(cur)
        drift = cur - base
        if flatten and abs(drift) > 0.1:
            prof = [v - drift * k / (len(prof) - 1) for k, v in enumerate(prof)]
        nodes.extend(lap.nodes if not nodes else lap.nodes[1:])
        elev.extend(prof if not nodes else prof[1:])
        up, down = oriented(lap, g)
        lap_meta.append({
            "lap": i + 1,
            "start": start_idx,
            "end": len(nodes) - 1,
            "distance_km": round(lap.length_m / 1000.0, 2),
            "ascent_m": round(up),
        })
        base = prof[-1]

    if not flatten and len(elev) > 2:
        drift = elev[-1] - elev[0]
        if abs(drift) > 0.1:
            n = len(elev) - 1
            elev = [v - drift * k / n for k, v in enumerate(elev)]

    if kind == "familiar_loop":
        note = "全部为跑过的路段 · 一条闭环，无重复"
    elif len(laps) == 1:
        note = f"全部为跑过的路段 · 1 段折返（原路往返，不换路）· ρ={rho:.2f}"
    else:
        note = (f"全部为跑过的路段 · {len(laps)} 段折返（ρ={rho:.2f}，"
                f"重复 {max(0, (1 - 1 / max(1e-6, rho)) * 100):.0f}%）")

    return {
        "target_km": target_km,
        "label": f"{target_km:g} km",
        "distance_km": round(total_m / 1000.0, 2),
        "ascent_m": sum(x["ascent_m"] for x in lap_meta),
        "rho": round(rho, 3),
        "laps": lap_meta,
        "coords": [[round(g.nodes[n][0], 6), round(g.nodes[n][1], 6)]
                   for n in nodes],
        "elev": [round(v, 1) for v in elev],
        "kind": kind,
        "turns": 0 if kind == "familiar_loop" else len(laps),
        "note": note,
    }
