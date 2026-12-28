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

import math
from dataclasses import dataclass

from .graph import Graph, haversine
from .planner import Path as RoutePath
from .planner import _path_from_prev, build_loop, shortest_path

SEG_W, LEN_W, REP_W = 1.6, 2.5, 0.9      # 段数 / 长度误差 / 重复度（越少原路越好）
ASC_W = 1.4                              # 爬升误差（只在给了目标爬升时生效）
ASC_MIN = 200.0                          # 爬升误差的分母下限：小目标别被放大成主角
ASC_CAP_W = 0.5                          # 只给「上限」时，越平越好（按占上限的比例计）
TAXI_W = 0.22                            # 打车接驳的时间/费用代价（只在单程方案里加）
# 超过这个距离默认给「单程 + 打车回」：同一条路原路跑两遍（ρ=2）比打车回去更糟，
# 100 km 折返等于把 50 km 跑两次。短距离仍以闭环为先（打车不划算）。
P2P_KM = 40.0
TAXI_SPEED = 30 * 1000 / 3600.0          # 市区含红灯，按 30 km/h 估
TAXI_FEE = 2.5                           # 元/km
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
RELAX_WINDOW = 0.25                       # 实在凑不到时的退让档（会明说差多少）
BASE_ELE = 400.0                          # 剖面基准海拔（真实海拔由 DEM 补）


@dataclass
class Plan:
    """选路结果。仍然支持 `laps, kind, total, rho = pick_plan(...)` 解包。"""
    laps: list
    kind: str
    total_m: float
    rho: float
    asc_m: float = 0.0
    taxi: dict | None = None
    max_asc_m: float = 0.0        # 同长度档里能凑到的最大爬升（用来解释「差多少」）
    relaxed: bool = False
    note: str = ""
    p2p_asc_m: float = 0.0        # 单程方案能到多少爬升（没选它时好解释为什么）
    alt_asc_m: float = 0.0        # 折返版能爬多少（选了单程时用来说明代价）
    asc_max_m: float = 0.0        # 用户给的上限
    min_asc_m: float = 0.0        # 同里程档里最平的一条能到多少（解释「上限做不到」）
    over_cap: bool = False        # 所有候选都超过上限

    def __iter__(self):
        return iter((self.laps, self.kind, self.total_m, self.rho))



def round_trip(b: RoutePath) -> RoutePath:
    """原路往返：去 + 回（edge 反向，爬升 / 下降互换）。"""
    nodes = b.nodes + list(reversed(b.nodes[:-1]))
    edges = b.edges + list(reversed(b.edges))
    return RoutePath(nodes, edges, b.length_m * 2.0,
                     b.ascent_m + b.descent_m, b.descent_m + b.ascent_m)


def plan_score(total_m: float, target_m: float, segs: int, rho: float,
               asc_m: float | None = None, asc_t: float = 0.0,
               taxi: dict | None = None, asc_max: float = 0.0) -> float:
    """段数优先的统一评分：多切一段 = 长度差 6.4% 的代价。

    爬升有两种用法，互斥：
    - `asc_t`：**目标值**，越接近越好（误差分母取 max(200, 目标)）；
    - `asc_max`：**上限**，爬升越低越好（按占上限的比例轻微计分）。
      只给上限时绝不能沿用「最接近目标」那套——目标在上限里等于 0，
      按误差算会把最陡的当成最接近，正好和用户的诉求相反。
    """
    s = (SEG_W * (segs - 1)
         + LEN_W * abs(total_m - target_m) / max(1.0, target_m)
         + REP_W * max(0.0, rho - 1.0))
    if asc_t > 0:
        s += ASC_W * abs((asc_m or 0.0) - asc_t) / max(ASC_MIN, asc_t)
    elif asc_max > 0:
        s += ASC_CAP_W * (asc_m or 0.0) / max(1.0, asc_max)
    if taxi:
        s += TAXI_W * (taxi.get("time_s", 0) / 600.0 + taxi.get("fee", 0) / 50.0)
    return s


def rho_of(laps, g) -> float:
    total = sum(p.length_m for p in laps)
    uniq = sum(g.edges[k].length_m for p in laps for k in set(p.edges))
    return total / max(1.0, uniq)


def loop_candidates(g, home, target_m, want=1):
    """单环：两条边不相交路径拼成的闭环，ρ=1。

    `want` 越大搜得越彻底：给了目标爬升就要几种不同走法的环来挑（坡度全看
    地形，同一个里程下爬升能差几倍），不给就只求最快拿到一条。

    **目标里程要抖三档**：`build_loop` 的折返点依赖 `dist/2`，目标差 500 m
    就可能从「有环」变成「无环」（实测 30.5 km 有 4 条、31.0 km 一条都没有）。
    所以 1.0 / 0.94 / 1.06 各试一遍，命中就停。
    """
    if target_m > LOOP_MAX_M:
        return []
    # 大环只试一个种子：一次 build_loop 0.5 s，9 次就是 4.5 s，用户等不起
    seeds = LOOP_SEEDS if target_m <= 25_000 else (1,)
    out = []
    tgts = (target_m, target_m * 0.94, target_m * 1.06) if target_m <= 25_000 \
        else (target_m, target_m * 0.94)      # 大环多试一档就是 +0.5 s
    for tgt in tgts:
        for seed in seeds:
            try:
                found = build_loop(g, home, tgt, 0.0, tol_dist=0.2,
                                   max_b=40, seed=seed)
            except Exception:      # noqa: BLE001 - 单次搜索失败不该整页挂掉
                continue
            for p in found:
                if len(p.edges) < 8:
                    continue
                if abs(p.length_m - target_m) / target_m <= LOOP_TOL:
                    out.append(p)
            if len(out) >= want:
                break
        if out:
            break
    return out


def local_graph(g, dist, radius_m):
    """只保留「离起点 radius 内」的子图，给环路搜索用。

    全图 8 万条边时 `build_loop` 每个候选点要跑两次最短路（各 2 s），一次
    搜索 40 个点就是 80 次——直接超时。而 L 公里的环不会跑到 L/2 以外太多，
    切出局部图之后单次最短路降到 0.5 s 以下。边对象共享，不复制。
    """
    nodes = {n for n, d in dist.items() if d <= radius_m}
    sub = Graph(home=g.home, me=g.me)
    sub.nodes = {n: g.nodes[n] for n in nodes}
    sub.edges = {k: e for k, e in g.edges.items()
                 if k[0] in nodes and k[1] in nodes}
    return sub


def loop_candidates_tree(g, sub, home, dist, prev, target_m, want=1, max_b=8,
                         tol=LOOP_TOL):
    """用现成的最短路树当「去程」，只给「回程」跑一次最短路。

    和 `build_loop` 的区别：那边每个候选点算两次最短路；这里去程直接从
    `prev` 还原（免费），回程在局部图 `sub` 上跑。候选点按方位铺开，避免
    全挤在同一条走廊上（那会得到「原路+末端小绕」的假环）。
    """
    half = target_m / 2.0
    pool = {}
    for n, d in dist.items():
        if n == home or not (0.62 * half <= d <= 1.45 * half):
            continue
        la, lo = g.nodes[n]
        la0, lo0 = g.nodes[home]
        sec = int((math.degrees(math.atan2(lo - lo0, la - la0)) + 180) // 45) % 8
        k = abs(d - half)
        if sec not in pool or k < pool[sec][0]:
            pool[sec] = (k, n)
    cands = sorted(pool.values())[:max_b]
    hla, hlo = g.nodes[home]
    stem = 600.0                    # 家门口 600 m 内的路必然会重复走
    out = []
    for _, b in cands:
        p1 = _path_from_prev(g, home, b, prev)
        if not p1 or len(p1.edges) < 4:
            continue
        # **只封「离家较远」的边**：整条 P1 全封等于要求回程不从家门口走，
        # 那永远无解（用户报「明明有环却给折返」就是这么来的）。
        ban = set()
        for e in p1.edges:
            ed = g.edges[e]
            da = haversine(hla, hlo, g.nodes[ed.a][0], g.nodes[ed.a][1])
            db = haversine(hla, hlo, g.nodes[ed.b][0], g.nodes[ed.b][1])
            if min(da, db) > stem:
                ban.add(e)
        p2 = shortest_path(sub, home, b, banned=ban)
        if not p2:
            continue
        loop = p1.concat(p2.reverse())
        loop.ascent_m = p1.ascent_m + p2.descent_m
        if abs(loop.length_m - target_m) <= target_m * tol:
            out.append(loop)
    out.sort(key=lambda p: abs(p.length_m - target_m))
    return out[:want] if want else out


def _tree_lengths(g, home, prev) -> dict:
    """沿带权最短路树 `prev` 累计每个节点的**真实单程里程**和边数。

    为什么不能拿 `dist`（纯几何最短路）当单程长度：实际走的是 `prev` 树，
    它绕开主干道（避让权重 ×25），真实里程常比几何距离长 10–20%。原先按
    `|几何距离 - 半程|` 排序挑折返点，等于用「直线尺」量「绕行路」，会系统
    性交出偏长的折返（用户目标 26.27 km 却得到 28.8 km）。

    树的累计是 O(V+E)：每个节点的父边只加一次，不用对每个候选重走一遍路径。
    """
    kids = {}
    for n, item in prev.items():
        p, e = item[0], item[1]
        kids.setdefault(p, []).append((n, e.length_m))
    out = {home: (0.0, 0)}
    stack = [home]
    while stack:
        u = stack.pop()
        base, cnt = out[u]
        for v, ln in kids.get(u, ()):
            if v in out:
                continue
            out[v] = (base + ln, cnt + 1)
            stack.append(v)
    return out


def outback_candidates(g, home, dist, prev, target_m, limit=1):
    """单段折返的候选：按**实际往返里程**挑离目标最近的若干个折返点。

    只要一条时取最贴近目标的那条；要多样时按 8 个方位轮询铺开——同一个
    里程，往北多是平路、往南进山爬升差好几倍，选爬升必须靠这个方向差。

    `dist` 只保留签名兼容，不再参与排序：折返点的单程长度以 `prev` 树的
    实际里程为准（见 `_tree_lengths`）。候选只收往返落目标 ±LOOP_TOL 内的，
    因此 26.27 km 会拿到 26.1~26.4 这类路网节点上最贴的那条，而不是「几何
    最接近半程、实际跑出来 +9.7%」的那条。
    """
    if not prev:
        return []
    lens = _tree_lengths(g, home, prev)
    tol = target_m * LOOP_TOL
    cands = [(abs(2.0 * ln - target_m), n)
             for n, (ln, ne) in lens.items()
             if n != home and ne >= 6 and abs(2.0 * ln - target_m) <= tol]
    if not cands:
        return []
    cands.sort()
    if limit <= 1:
        order = [n for _, n in cands[:3000]]
    else:
        la0, lo0 = g.nodes[home][0], g.nodes[home][1]
        buckets: dict[int, list] = {}
        for dev, n in cands:
            la, lo = g.nodes[n][0], g.nodes[n][1]
            sec = int((math.degrees(math.atan2(lo - lo0, la - la0)) + 180) // 45) % 8
            b = buckets.setdefault(sec, [])
            if len(b) < limit:
                b.append(n)
        order = []
        for idx in range(limit):
            for sec in sorted(buckets):
                b = buckets[sec]
                if idx < len(b):
                    order.append(b[idx])
        order = order[:3000]
    out = []
    for n in order:
        p = _path_from_prev(g, home, n, prev)
        if not p or len(p.edges) < 6:
            continue
        rt = round_trip(p)
        if abs(rt.length_m - target_m) > tol:
            continue
        out.append(rt)
        if len(out) >= limit:
            break
    return out


def outback_candidate(g, home, dist, prev, target_m):
    got = outback_candidates(g, home, dist, prev, target_m, limit=1)
    return got[0] if got else None


def oneway_candidates(g, home, dist, prev, target_m, limit=18):
    """单程候选：终点落在目标里程附近，方向尽量铺开。

    这是「跑出去打车回」的跑步段。`dist` 是纯几何距离（不带熟路打折），
    所以它能当「这条线大概多长」用；真实路径由带权树 `prev` 给出。
    """
    lo, hi = target_m * 0.78, target_m * 1.18
    cands = sorted((abs(d - target_m), n) for n, d in dist.items()
                   if n != home and lo <= d <= hi)
    if not cands:
        return []
    la0, lo0 = g.nodes[home][0], g.nodes[home][1]
    per_sector: dict[int, int] = {}
    out = []
    for _, n in cands[:1200]:
        la, lo = g.nodes[n][0], g.nodes[n][1]
        # 8 个方位各取最多 3 条：同一方向上的候选差别只有几十米，多选没意义
        sector = int((math.degrees(math.atan2(lo - lo0, la - la0)) + 180) // 45)
        if per_sector.get(sector, 0) >= 3:
            continue
        p = _path_from_prev(g, home, n, prev)
        if not p or len(p.edges) < 20:
            continue
        out.append(p)
        per_sector[sector] = per_sector.get(sector, 0) + 1
        if len(out) >= limit:
            break
    return out


def taxi_leg(g, a, b) -> dict:
    """打车接驳的估算：市区路网按直线 ×1.35、30 km/h、¥2.5/km。

    没有真实车行矩阵（那要多一份 OSM 车网），所以页面必须标明是估算。
    """
    d = haversine(g.nodes[a][0], g.nodes[a][1], g.nodes[b][0], g.nodes[b][1]) * 1.35
    return {"dist_m": round(d), "time_s": round(d / TAXI_SPEED),
            "fee": round(d / 1000.0 * TAXI_FEE, 0), "source": "approx",
            "from": [round(g.nodes[a][0], 5), round(g.nodes[a][1], 5)],
            "to": [round(g.nodes[b][0], 5), round(g.nodes[b][1], 5)]}


def pick_plan(g, home, dist, prev, target_m, want_loop=True, loop_graph=None,
              asc_t: float = 0.0, mode: str = "auto",
              window: float = HARD_WINDOW, asc_probe=None,
              asc_max: float = 0.0):
    """返回 Plan：单环 > 单程(打车回) > 单折返 > 多段折返。

    五条硬规矩：
    - 长度偏离超过 `window` 一律出局（宁可给不给，也不交一条差 30% 的路线）;
    - `asc_max` 是**硬上限**：超过的候选直接出局（留 2% 给 DEM 采样误差）。
      一条都不满足时交最平的那条，并标 `over_cap` 让页面说清「做不到」；
    - 给了 `asc_t` 才按「接近目标」计分；
    - `asc_probe` 给了就用它评估候选爬升（服务层传 DEM 采样）——边上累加的
      ascent 在平路区会被 30 m 网格噪声放大十倍，拿它挑爬坡会挑到「假山」;
    - `mode="auto"` 且 `target_m >= P2P_KM` 时，有合格单程就优先单程——把
      50 km 原路跑两遍换来的 ρ=2 不如打车回去，这是产品口径，不是优化结果。
    """
    allow_oneway = mode != "loop"
    cands = []            # (score, laps, kind, total, rho, asc, taxi)

    def asc_of(laps):
        if asc_probe is not None:
            try:
                got = asc_probe(laps)
                if got is not None:
                    return got
            except Exception:      # noqa: BLE001 - 采不到就退回边累加
                pass
        return sum(p.ascent_m for p in laps)

    def consider(laps, kind, taxi=None):
        if not laps:
            return
        total = sum(p.length_m for p in laps)
        # 环（不重复）放宽到 25%：宁可多跑几公里，也别让人把同一条路跑两遍。
        # 评分里 LEN_W 会继续偏向更贴目标的那个，所以放宽不等于乱来。
        lim = max(window, 0.25) if kind == "familiar_loop" else window
        if target_m > 0 and abs(total - target_m) / target_m > lim:
            return
        rho = 1.0 if kind in ("familiar_loop", "point_to_point") else rho_of(laps, g)
        asc = (asc_of(laps) if (asc_t > 0 or asc_max > 0)
               else sum(p.ascent_m for p in laps))
        sc = plan_score(total, target_m, len(laps), rho, asc, asc_t, taxi, asc_max)
        cands.append((sc, laps, kind, total, rho, asc, taxi))

    # ① 单程 + 打车回：长距离默认走这条，`point` 模式则任何距离都优先
    if allow_oneway and (target_m >= P2P_KM * 1000 or mode == "point"):
        for p in oneway_candidates(g, home, dist, prev, target_m):
            t = taxi_leg(g, home, p.nodes[-1])
            consider([p], "point_to_point", dict(t, legs={"out": t}))
    # ② 单环（给了爬升条件就多要几条来比，否则最快拿到一条就够）
    if want_loop:
        want = 6 if (asc_t > 0 or asc_max > 0) else 1
        got = loop_candidates(loop_graph or g, home, target_m, want=want)
        for p in got:
            consider([p], "familiar_loop")
        if not got and dist and prev:
            # 熟路子图里闭不上（只有单走廊）→ 换全图再试一次：去程用现成的树，
            # 回程在「目标半径内的子图」上跑一条不同的路。这是把新导入的
            # 城市路网用起来的关键一步。
            try:
                sub = local_graph(g, dist, target_m * 0.58)
                for tol in (LOOP_TOL, 0.25):
                    got2 = loop_candidates_tree(g, sub, home, dist, prev,
                                                target_m, want=1, tol=tol)
                    if got2:
                        for p in got2:
                            consider([p], "familiar_loop")
                        break
            except Exception:      # noqa: BLE001 - 闭不上就不闭
                pass

    # ③ 单段折返（给爬升条件时多看几个方向）
    for p in outback_candidates(g, home, dist, prev, target_m,
                                limit=16 if (asc_t > 0 or asc_max > 0) else 1):
        consider([p], "familiar_outback")

    # ④ 多段折返
    seq = compose_dp(g, dist, prev, home, target_m)
    if seq:
        consider(seq, "familiar_outback")

    if not cands:
        return Plan([], "familiar_outback", 0.0, 1.0)

    # 爬升是**目标**，所以先按爬升筛一档再谈别的：给了 900 m 就不该交一条
    # 长距离/长爬升的单程优先：ρ=1 vs 折返的 ρ=2。
    # **先看能不能不重复，再看爬升贴不贴**：把 50 km 原路跑两遍比爬升差几百米
    # 难受得多（2026-12-11 用户第二次提「还是在跑往返」）。差多少交给页面文案说，
    # 由用户决定要不要改用折返（`alt_asc_m` 就是给那条文案用的）。
    # 注意顺序：爬升档筛选会把单程滤掉（单程往往比折返更陡），所以必须在它之前。
    pool = cands
    over_cap = False
    if asc_max > 0:
        # 上限当硬约束（2% 容差给 DEM 采样误差）。一条都没有时**取最平的**，
        # 而不是像以前那样取「最陡的 90% 档」——那正好把「想要爬升少」办成
        # 了「给一条爬升最多的」（2026-12-11 用户报的就是这个）。
        fits = [c for c in cands if c[5] <= asc_max * 1.02]
        if fits:
            pool = fits
        else:
            over_cap = True
            # 上限做不到时优 **不重复** 而不是再省几百米爬升：
            # mode=loop 只从环里挑；其它模式优先环/单程，实在没有才折返。
            if mode == "loop":
                near = [c for c in cands if c[2] == "familiar_loop"] or cands
            else:
                near = [c for c in cands
                        if c[2] in ("familiar_loop", "point_to_point")] or cands
            flat = min(c[5] for c in near)
            pool = [c for c in near if c[5] <= max(flat * 1.05, flat + 5)]

    loops = [c for c in pool if c[2] == "familiar_loop"]
    p2p = [c for c in pool if c[2] == "point_to_point"]
    # 顺序：环（够贴）> 单程 > 爬升档。环最省事（不用打车、真不重复），
    # 但长度误差超过 15% 就不硬塞——宁可给单程，也别让人多跑 10 km。
    if loops and min(abs(c[3] - target_m) / target_m for c in loops) <= 0.15:
        pool = [c for c in loops
                if abs(c[3] - target_m) / target_m <= 0.15]
    elif p2p and (target_m >= P2P_KM * 1000 or mode == "point"):
        pool = p2p
    elif asc_t > 0:
        band = [c for c in pool if 0.65 * asc_t <= c[5] <= 1.40 * asc_t]
        if not band:
            # 够不到目标就取**最接近**的（不是最陡的）：目标 200 m 而这一带
            # 全在 400 m 以上时，最接近的是 400 多，不是 900。
            gap = min(abs(c[5] - asc_t) for c in pool)
            band = [c for c in pool if abs(c[5] - asc_t) <= gap + ASC_MIN]
        pool = band

    best = min(pool, key=lambda c: c[0])
    max_asc = max(c[5] for c in cands)      # 只统计「合格」候选，否则报的数是虚的
    min_asc = min(c[5] for c in cands)
    p2p_all = [c for c in cands if c[2] == "point_to_point"]
    p2p_asc = (min(p2p_all, key=lambda c: abs(c[5] - asc_t))[5]
               if p2p_all else 0.0)
    # 另一条路的参照值：折返版能爬多少（单程被选中时，用来解释爬升代价）
    alt = [c for c in cands if c[2] != "point_to_point"]
    alt_asc = min((c[5] for c in alt), key=lambda v: abs(v - asc_t)) if alt else 0.0
    sc, laps, kind, total, rho, asc, taxi = best
    return Plan(laps, kind, total, rho, asc, taxi, max_asc,
                relaxed=window > HARD_WINDOW, p2p_asc_m=p2p_asc,
                alt_asc_m=alt_asc, asc_max_m=asc_max, min_asc_m=min_asc,
                over_cap=over_cap)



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
    elif kind == "point_to_point":
        note = ("全部为跑过的路段 · 单程不回头，到终点打车回起点"
                "（同一条路只跑一遍）")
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
        "turns": 0 if kind in ("familiar_loop", "point_to_point") else len(laps),
        "note": note,
    }
