"""核心路径规划算法。

对应 docs/路径规划系统-核心方案.md，但实现策略做了工程取舍：
- 方案里的「标签设定法 + cone」在稀疏单轨迹路网上会状态爆炸且搜不到目标
  （实测 20 万次 pop 只覆盖 116 节点）。改用工程稳健的
  **Dijkstra 骨架 + 路径扰动** 生成可行解，符合「不追求全局最优」的定位。
- ρ = 路径长度 / 唯一边长度；主搜索保证边不重复 → ρ≡1，刷圈构造阶段出局。
- 闭环爬升 A(环) = A(P1) + D(P2)（反向走 P2 时上坡变下坡）。
- 接驳层用真实车行路网（OSM/OSRM）：home↔节点矩阵预计算，在线 O(1) 查表；
  打车算 H→起点 与 终点→H 两段，自驾算 H↔起点（闭环 S=T）。无矩阵时回退直线近似。

线上只用到 `dijkstra` / `build_loop` / `edge_w`；`plan()` 是早期「点到点 +
接驳」的实验入口，保留给脚本用。
"""
from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field

from .graph import Graph, haversine

W_DIST, W_ASC, W_RHO = 1.0, 1.0, 4.0
RHO_MAX = 1.5


@dataclass
class Path:
    nodes: list
    edges: list
    length_m: float = 0.0
    ascent_m: float = 0.0
    descent_m: float = 0.0

    @property
    def rho(self):
        if not self.edges:
            return 1.0
        u = len(set(self.edges))
        return len(self.edges) / u   # 边数口径（边权已按长度归一）

    def reverse(self):
        return Path(list(reversed(self.nodes)), list(reversed(self.edges)),
                    self.length_m, self.descent_m, self.ascent_m)

    def concat(self, other):
        return Path(self.nodes + other.nodes[1:], self.edges + other.edges,
                    self.length_m + other.length_m,
                    self.ascent_m + other.ascent_m,
                    self.descent_m + other.descent_m)


OWN_FACTOR = 0.62        # 自己跑过的边
OTHER_FACTOR = 0.86      # 别人跑过的边（共享池里有 owner 但不是自己）
MAIN_FACTOR = 25.0       # 高速/快速路/G 国道：重罚而非禁止，否则可能整条无解


def _mine(owners, me) -> bool:
    """这条边算不算「我跑过」。

    `me` 可以是单个身份，也可以是一组。为什么要一组：路网是用别名 `me`
    引导出来的（`pool.bootstrap`），而线上每个请求带的是真实 user_id，
    两者不相等——只比一个的话「我跑过的边」会永远是 0，熟路折扣完全失效。
    """
    if not owners:
        return False
    if isinstance(me, str):
        return me in owners
    return any(x in owners for x in me)


def edge_w(g, e, me=None, safe=True) -> float:
    """边的检索代价。**只影响选路，不影响里程统计**。

    共享路网里同一张图要服务所有人，所以「优先我自己跑过的」不能靠拆图，
    只能靠打折：自己 ×0.62、别人 ×0.86、外部导入原价。0.62 这个数是从
    「宁可多绕 20% 也要走熟路」反推的——再低就会出现明显绕远。

    `me` 必须显式传：`build_loop` 靠「等距圈」找折返点，一旦距离被加权
    缩放，候选点会整体偏掉（实测 30 km 环直接搜不出解）。所以默认不加权，
    只有在「已经有一批候选、要按熟路重排」时才打开。
    """
    # 安全优先：主干道不享受任何熟路折扣——跑过也不代表适合再跑一次
    if safe and getattr(e, "road_class", "") == "main":
        return e.length_m * MAIN_FACTOR
    if me:
        owners = getattr(e, "owners", None) or ()
        if _mine(owners, me):
            return e.length_m * OWN_FACTOR
        if owners:
            return e.length_m * OTHER_FACTOR
    return e.length_m


def _path_from_prev(g, s, t, prev):
    if t not in prev and t != s:
        return None
    nodes, edges = [t], []
    cur = t
    while cur != s:
        pnode, e, key = prev[cur]
        edges.append(key)
        nodes.append(pnode)
        cur = pnode
    nodes.reverse()
    edges.reverse()
    # 爬升必须按行进方向累加：反向走一条上坡边其实是下坡。
    # 以前不分方向，和 visualize._oriented 差 500m 以上，页面数字对不上。
    length = asc = desc = 0.0
    for i, k in enumerate(edges):
        e = g.edges[k]
        length += e.length_m
        if (nodes[i], nodes[i + 1]) == (e.a, e.b):
            asc += e.ascent_m
            desc += e.descent_m
        else:
            asc += e.descent_m
            desc += e.ascent_m
    return Path(nodes, edges, length, asc, desc)


def dijkstra(g: Graph, s, banned=frozenset(), target=None, me=None,
             safe=True):
    """最短路径树。banned 为禁止使用的边集。返回 (dist, prev)。"""
    dist = {s: 0.0}
    prev = {}
    pq = [(0.0, s)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")):
            continue
        if target is not None and u == target:
            break
        for v, e in g.adj(u):
            key = tuple(sorted((u, v)))
            if key in banned:
                continue
            nd = d + edge_w(g, e, me, safe)
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = (u, e, key)
                heapq.heappush(pq, (nd, v))
    return dist, prev


def shortest_path(g, s, t, banned=frozenset()):
    dist, prev = dijkstra(g, s, banned, target=t)
    return _path_from_prev(g, s, t, prev)


def _detour(g, path, rng, max_try=40):
    """对一条路径做边扰动：随机选两个节点，用绕行段替换中间部分。

    保证不重复用边（ρ≡1），用于从最短路生成差异化候选。
    """
    if len(path.nodes) < 6:
        return None
    i = rng.randrange(1, len(path.nodes) - 3)
    j = rng.randrange(i + 2, min(i + 12, len(path.nodes)))
    a, b = path.nodes[i], path.nodes[j]
    # 禁止原路径中被替换段的边
    banned = set(path.edges[i:j])
    alt = shortest_path(g, a, b, banned)
    if not alt or alt.length_m <= 1:
        return None
    # 只接受确实不同的绕行
    if set(alt.edges) & set(path.edges[:i] + path.edges[j:]):
        return None
    head = Path(path.nodes[:i + 1], path.edges[:i],
                sum(g.edges[k].length_m for k in path.edges[:i]),
                sum(g.edges[k].ascent_m for k in path.edges[:i]),
                sum(g.edges[k].descent_m for k in path.edges[:i]))
    tail = Path(path.nodes[j:], path.edges[j:],
                sum(g.edges[k].length_m for k in path.edges[j:]),
                sum(g.edges[k].ascent_m for k in path.edges[j:]),
                sum(g.edges[k].descent_m for k in path.edges[j:]))
    return head.concat(alt).concat(tail)


def search_paths(g, s, t, dist_m, asc_m, tol_dist=0.2, tol_asc=0.6,
                 n_variants=120, seed=7):
    """点到点候选：Dijkstra 骨架 + 随机扰动，按目标窗口筛选。"""
    base = shortest_path(g, s, t)
    if not base:
        return []
    rng = random.Random(seed)
    pool = [base]
    for _ in range(n_variants):
        src = rng.choice(pool[:6])
        alt = _detour(g, src, rng)
        if alt and alt not in pool:
            pool.append(alt)
    lo, hi = dist_m * (1 - tol_dist), dist_m * (1 + tol_dist)
    out = [p for p in pool
           if lo <= p.length_m <= hi
           and abs(p.ascent_m - asc_m) <= asc_m * tol_asc + 40]
    out.sort(key=lambda p: abs(p.length_m - dist_m))
    return out


def _shortest_distances(g, s, banned=frozenset()):
    """找折返点用的**纯几何**距离。

    这里绝不能带安全惩罚：`build_loop` 拿它挑「离起点 dist/2 的折返点」，
    一旦距离被国道惩罚放大，候选点会整体偏近，最后一条都凑不够目标长度
    （实测：给主干道 ×8 后，家附近 30 km 环直接搜不出解）。
    安全只作用于「两点之间怎么走」，不作用于「挑哪个点」。
    """
    d, _ = dijkstra(g, s, banned, safe=False)
    return d


def build_loop(g, s, dist_m, asc_m, tol_dist=0.25, tol_asc=0.6,
               max_b=48, seed=11, banned=frozenset()):
    """闭环构造：折返点 + 两条边不相交路径。

    用 Dijkstra（而非标签搜索）保证可达；P2 在删去 P1 的图上搜。
    闭环爬升 A(环) = A(P1) + D(P2)。
    """
    if g.cycle_rank() <= 0:
        return []
    dm = _shortest_distances(g, s)
    half = dist_m / 2
    # 折返点范围放宽到 0.3–2.0×half：真实 GPX 路网里家到折返点绕行大，
    # 最短路常达 1.5–2×直线距离，窄窗口（0.55–1.45）会漏掉可行折返点。
    # 骨架锚点（OSM 补环生成、id≥3e6）单独优先：它们是大环的天然折返点，
    # 但最短路常偏离 half，按距离排序会排到预算外 → 先全部纳入。
    all_c = [(abs(d - half), n) for n, d in dm.items()
             if n != s and 0.3 * half <= d <= 2.0 * half]
    skeleton = [x for x in all_c if x[1][0] >= 3_000_000]
    ordinary = [x for x in all_c if x[1][0] < 3_000_000]
    skeleton.sort()
    ordinary.sort()
    cands = skeleton + ordinary
    rng = random.Random(seed)
    out = []
    for _, b in cands[:max_b]:
        p1 = shortest_path(g, s, b, banned=banned)
        if not p1 or len(p1.edges) < 2:
            continue
        p2 = shortest_path(g, s, b, banned=set(p1.edges) | set(banned))
        if not p2:
            continue
        # 两条路径拼环：P1(S→B) + reverse(P2(S→B))
        loop = p1.concat(p2.reverse())
        loop.ascent_m = p1.ascent_m + p2.descent_m   # 关键公式
        if abs(loop.length_m - dist_m) <= dist_m * tol_dist:
            out.append(loop)
        # 再对环做几次扰动增加多样性
        for _ in range(4):
            alt = _detour(g, loop, rng)
            if alt and abs(alt.length_m - dist_m) <= dist_m * tol_dist:
                out.append(alt)
    out.sort(key=lambda p: abs(p.length_m - dist_m))
    # 去重
    seen, uniq = set(), []
    for p in out:
        k = tuple(p.edges)
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


class DriveGraph:
    """接驳图：优先用真实车行矩阵（access.DriveGraph），无矩阵时回退直线近似。

    真实实现见 access.py；这里保留同名类以维持 planner 独立可测试。
    """

    def __init__(self, factor=1.35, speed_mps=8.0, fee_per_km=2.5, real=None):
        self.factor, self.speed, self.fee = factor, speed_mps, fee_per_km
        self.real = real

    def access(self, home, node_pos, node_id=None, reverse=False, mode="taxi"):
        if self.real is not None and node_id is not None:
            r = self.real.access(node_id, reverse=reverse, mode=mode)
            if r is not None:
                return r
            return None                          # 真实图判定车行不可达
        d = haversine(home[0], home[1], node_pos[0], node_pos[1]) * self.factor
        return {"dist_m": d, "time_s": d / self.speed, "fee": d / 1000 * self.fee,
                "snap_m": None, "mode": mode, "source": "approx"}


def score(path, dist_m, asc_m, access=None, lam=1.0):
    uniq_len = len(set(path.edges)) * (path.length_m / max(1, len(path.edges)))
    rho = path.length_m / max(1e-6, uniq_len)
    j = (W_DIST * abs(path.length_m - dist_m) / max(1.0, dist_m)
         + W_ASC * abs(path.ascent_m - asc_m) / max(20.0, asc_m)
         + W_RHO * (rho - 1) ** 2)
    if access:
        j += lam * (access["time_s"] / 600.0 + access["fee"] / 50.0)
    return j


def plan(g: Graph, mode: str, dist_km: float, asc_m: float, top_k=5,
         drive_graph=None):
    """端到端规划：mode ∈ {foot, drive, taxi}。

    drive_graph: access.DriveGraph（真实车行图）。不传则接驳退化为直线近似。
    taxi 接驳 = H→跑步起点 + 跑步终点→H 两段；drive 接驳 = H↔起点（闭环 S=T 取到起点）。
    foot 无接驳。
    """
    dist_m = dist_km * 1000
    home = min(g.nodes, key=lambda n: haversine(
        g.home[0], g.home[1], g.nodes[n][0], g.nodes[n][1]))
    dg = drive_graph or DriveGraph()

    if mode == "foot":
        paths = build_loop(g, home, dist_m, asc_m)
    elif mode == "drive":
        # 自驾：跑步段闭环（S=T），接驳是 H→S 与 S→H，取真实车行往返
        paths = build_loop(g, home, dist_m, asc_m)
    else:
        # taxi：以家为起点，枚举若干终点做点到点
        paths = []
        dm = _shortest_distances(g, home)
        ends = sorted((abs(d - dist_m), n) for n, d in dm.items()
                      if n != home and 0.4 * dist_m <= d <= 1.8 * dist_m)[:12]
        for _, t in ends:
            paths += search_paths(g, home, t, dist_m, asc_m,
                                  tol_dist=0.35, tol_asc=0.8, n_variants=60)

    def one_leg(node_id, reverse, leg_mode):
        """统一调用：真实 access.DriveGraph 或 planner 近似包装器。"""
        if hasattr(dg, "real"):                    # planner.DriveGraph（含 real 字段）
            return dg.access(g.home, g.nodes[node_id], node_id=node_id,
                             reverse=reverse, mode=leg_mode)
        return dg.access(node_id, reverse=reverse, mode=leg_mode)  # access.DriveGraph

    def acc_of(p):
        if mode == "foot":
            return None
        if mode == "taxi":
            s_id, t_id = p.nodes[0], p.nodes[-1]
            a = one_leg(s_id, False, "taxi")
            b = one_leg(t_id, True, "taxi")
            if a is None or b is None:             # 真实图判定不可达
                return None
            return {"dist_m": a["dist_m"] + b["dist_m"],
                    "time_s": a["time_s"] + b["time_s"],
                    "fee": round(a["fee"] + b["fee"], 2),
                    "legs": {"in": a, "out": b}, "source": a["source"]}
        # drive：闭环起点=终点，真实车行往返
        s_id = p.nodes[0]
        a = one_leg(s_id, False, "drive")
        b = one_leg(s_id, True, "drive")
        if a is None or b is None:
            return None
        return {"dist_m": a["dist_m"] + b["dist_m"],
                "time_s": a["time_s"] + b["time_s"],
                "fee": round(a["fee"] + b["fee"], 2),
                "legs": {"in": a, "out": b}, "source": a["source"]}

    scored = []
    for p in paths:
        acc = acc_of(p)
        if acc is None:
            continue                              # 车行不可达，剔除
        scored.append((score(p, dist_m, asc_m, acc, lam=0.5), p, acc))
    scored.sort(key=lambda x: x[0])
    return scored[:top_k]
