"""只用「跑过的路段」生成样例，按「段数最少」优先。

2026-12-10 第三次：**和线上同一套引擎**。以前这里读 `route_graph_full.json`、
自己算高程，于是演示页和 App 里的规划差着一截（尤其爬升）。现在直接读共享
路网 `data/routes/network.json`，用 `garmin_cn.routing` 的 DEM 出口校一遍。

为什么：骨架边是 OSRM 车行图，实际落在国道/主干道上，用户从不去那里跑。
2026-12-10 拉取了 2024-04 起的完整历史（1163 条活动），经验图 511.8km、2418 环。

2026-12-10 第二版：**段数优先**。
之前把折返素材硬砍在单程 4.3km，于是 30km 被拆成 5 段小环、70km 拆成 9 段。
实测家附近跑过的路最远单程能到 21.6km（家 → 子午峪一线），完全支撑
「30km 一个折返」「42km 一个折返」。现在候选统一按

    score = 1.6·(段数-1) + 2.5·|L-D|/D + 0.55·(ρ-1)

打分：段数权重最高，宁可长度差 3%，也不要多切两段；同段数时再比重复度，
所以 30km 会优先给「一条 30km 闭环」而不是「15km 往返」。

产物覆盖 routes.js / routes.json / network.js，查看器与单文件版直接复用。

用法:
    python preview/routeplanner/familiar.py
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from graph import Graph, haversine, load_graph  # noqa: E402
from planner import (Path as RoutePath, _path_from_prev, build_loop,  # noqa: E402
                     dijkstra)
from visualize import make_route, write_data  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent))
from garmin_cn.routing.export import apply_dem  # noqa: E402

SKEL = HERE.parent.parent / "data" / "routes" / "network.json"
TARGETS = [3, 5, 8, 10, 15, 21.1, 30, 42.2, 50, 70, 100]
GPX_MAX_ID = 1_000_000

SEG_W, LEN_W, REP_W = 1.6, 2.5, 0.55     # 段数 / 长度误差 / 重复度
LOOP_SEEDS = (1, 2, 3, 5, 8, 13)
LOOP_TOL = 0.12                           # 单环允许偏离目标 12%


def familiar_graph(g: Graph) -> Graph:
    s = Graph(home=g.home)
    s.nodes = dict(g.nodes)
    # 共享路网里「实跑过」= 有 owner；外部导入（两步路 GPX）没有 owner。
    # 别再按节点 id 判断：两张图都用 50 m 网格键，量级一样，判不出来。
    s.edges = {k: e for k, e in g.edges.items() if e.owners}
    return s


def _round_trip(b: RoutePath) -> RoutePath:
    nodes = b.nodes + list(reversed(b.nodes[:-1]))
    edges = b.edges + list(reversed(b.edges))
    return RoutePath(nodes, edges, b.length_m * 2.0,
                     b.ascent_m + b.descent_m,
                     b.descent_m + b.ascent_m)


def plan_score(total_m: float, target_m: float, segs: int, rho: float) -> float:
    """段数优先的统一评分：多切一段 = 长度差 6.4% 的代价。"""
    return (SEG_W * (segs - 1)
            + LEN_W * abs(total_m - target_m) / max(1.0, target_m)
            + REP_W * max(0.0, rho - 1.0))


def _rho_of(laps, g) -> float:
    total = sum(p.length_m for p in laps)
    uniq = sum(g.edges[k].length_m for p in laps for k in set(p.edges))
    return total / max(1.0, uniq)


# ---------- 候选 1：单环（无重复，最优形态） ----------

def loop_candidates(g, home, target_m, want=1):
    out = []
    for seed in LOOP_SEEDS:
        try:
            found = build_loop(g, home, target_m, 0.0, tol_dist=0.2,
                               max_b=80, seed=seed)
        except Exception as exc:
            print(f"    build_loop seed={seed}: {type(exc).__name__}")
            continue
        for p in found:
            if len(p.edges) < 8:
                continue
            if abs(p.length_m - target_m) / target_m <= LOOP_TOL:
                out.append(p)
        if len(out) >= want:
            break
    return out


# ---------- 候选 2：单段折返（原路往返，ρ=2） ----------

def outback_candidate(g, home, dist, prev, target_m):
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
    rt = _round_trip(p)
    return rt


# ---------- 候选 3：多段折返（DP 段数最少） ----------

def _bucket_reps(dist, prev, home, target_m, unit=100.0, per_bucket=4):
    """按「往返 100m 桶」挑代表节点，每桶最多 4 个不同方向。"""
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
    """段数最少的折返组合；同段数时优先「每段都够长」的均衡拆法。

    只按长度凑会得到 43.3 + 6.7 这种「全马 + 补 3km」的组合，掉头次数一样，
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
    # 双目标 DP：先最小段数，再最大化「最短的那一段」。
    # 只记段数会得到 433+67 这种「全马 + 补 3km」，而 250+250 同样两段更均衡。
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

        def val(item):
            d, n = item
            p = _path_from_prev(g, home, n, prev)
            if not p:
                return -9.9
            new = sum(g.edges[k].length_m for k in p.edges if k not in used)
            same = 1.0 if last and tuple(p.edges) == last else 0.0
            return new / max(1.0, p.length_m) - 0.8 * same

        d, n = max(pool, key=val)
        p = _path_from_prev(g, home, n, prev)
        if not p:
            continue
        seq.append(_round_trip(p))
        used |= set(p.edges)
        last = tuple(p.edges)
    if not seq:
        return None
    return seq


# ---------- 3km 级：优先真实闭环 ----------

def short_loop(g, home, target_m):
    found = build_loop(g, home, target_m, 0.0, tol_dist=0.2, max_b=40, seed=1)
    if not found:
        return None
    return min(found, key=lambda p: (abs(p.length_m - target_m), -len(p.edges)))


def pick_plan(g, home, dist, prev, target_m, want_loop=True):
    """返回 (laps, kind, total, rho)，按段数优先挑。"""
    best = None

    def offer(laps, kind):
        nonlocal best
        if not laps:
            return
        total = sum(p.length_m for p in laps)
        # 硬窗口：偏离目标超过 8% 就不算候选。口径跟线上保持一致
        # （`routing/shape.HARD_WINDOW`）——12% 会让 50km 交出一条 44km。
        if abs(total - target_m) / target_m > 0.08:
            return
        rho = 1.0 if kind == "familiar_loop" else _rho_of(laps, g)
        sc = plan_score(total, target_m, len(laps), rho)
        if best is None or sc < best[0]:
            best = (sc, laps, kind, total, rho)

    if want_loop:
        for p in loop_candidates(g, home, target_m):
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


def main():
    g = load_graph(SKEL)
    fam = familiar_graph(g)
    print("经验图:", fam.stats())
    home = min(fam.nodes, key=lambda n: haversine(
        fam.home[0], fam.home[1], fam.nodes[n][0], fam.nodes[n][1]))
    # 选点用纯几何距离，走路用带权树（主干道 ×25 会把「半程点」整体带偏）
    from planner import _shortest_distances
    dist = _shortest_distances(fam, home)
    _, prev = dijkstra(fam, home)
    reach = max(v for n, v in dist.items() if n != home) / 1000.0
    print(f"家出发最远单程 {reach:.1f} km（单段折返上限 {2*reach:.1f} km）")

    routes = []
    for target in TARGETS:
        target_m = target * 1000.0
        if target >= 100:
            from oneway import build_oneway
            r = build_oneway(fam, target)
            routes.append(r)
            print(f"{target:>5} km → 单程 {r['distance_km']:.2f} km + "
                  f"打车 {r['taxi']['distance_km']:.1f} km "
                  f"(已知 {r['gpx_pct']}%)")
            continue

        laps, kind, total, rho = pick_plan(fam, home, dist, prev, target_m,
                                           want_loop=True)
        if not laps:
            print(f"{target:>5} km → 无解，跳过")
            continue
        if len(laps) == 1 and kind == "familiar_loop" and rho > 1.01:
            kind = "familiar_outback"

        used = set(k for p in laps for k in p.edges)
        r = make_route(fam, home, target, laps, total, used, rho, kind, set())
        r = apply_dem(r)                  # 和线上同源
        r["gpx_pct"] = 100.0
        r["other_pct"] = 0.0
        r["unique_km"] = round(r["distance_km"] / max(1.0, rho), 2)
        r["turns"] = 0 if kind == "familiar_loop" else len(laps)
        if kind == "familiar_outback":
            for lap in r["laps"]:
                lap["turn"] = (lap["start"] + lap["end"]) // 2
        if kind == "familiar_loop":
            r["note"] = "全部为跑过的路段 · 一条闭环，无重复"
        elif len(laps) == 1:
            r["note"] = ("全部为跑过的路段 · 1 段折返（原路往返，不换路）"
                         f" · ρ={rho:.2f}")
        else:
            r["note"] = (f"全部为跑过的路段 · {len(laps)} 段折返"
                         f"（ρ={rho:.2f}，重复 {max(0, (1-1/rho)*100):.0f}%）")
            if rho >= 3.5:
                r["note"] += " · 长距离必然高重复，仅作里程示意"
        routes.append(r)
        print(f"{target:>5} km → {r['distance_km']:>6.2f} km, "
              f"{len(laps)} 段, 爬升 {r['ascent_m']:>3}m, ρ={rho:.2f}")

    # 爬升课插在 30km 之前，保持「距离由短到长」的读图顺序
    from climb import build_climb
    cr = build_climb()
    routes.insert(6, cr)
    print(f"  爬升课 → {cr['distance_km']:.2f} km / {cr['ascent_m']} m"
          f"（单山连续环线 + 打车到登山口）")

    # 越野百公里：一条五段首尾相连的大环，不是折返，也不是多段拼凑
    from ultra import build_ultra
    ur = build_ultra()
    routes.append(ur)
    print(f"  越野大环 → {ur['distance_km']:.2f} km / {ur['ascent_m']} m"
          f"（{len(ur['laps'])} 段首尾相连，掉头 0 次，ρ={ur['rho']:.2f}）")

    write_data(routes, g)
    print("→ routes.js / routes.json / network.js"
          "（段数优先：单环 > 单折返 > 多段）")


if __name__ == "__main__":
    main()
