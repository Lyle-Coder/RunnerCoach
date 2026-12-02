"""「完美渐加速」彩蛋：判定 + 彩虹配色 + 炫彩五角星徽章。

两条触发路径
------------
* 普通活动：有效分圈 ≥ `MIN_SETS` 圈，且每一圈的配速都不慢于上一圈；
* 间歇活动：底部走「间歇结构」版式，改用**强度组**（`interval.detect()` 产出的
  `order` 里非恢复段）做同样的判定。间歇卡没有分圈条，拿包含组间休息的
  原始计圈去比快慢没有意义。

「快于等于」的口径
------------------
`pace_s` 是秒/公里，数值越小越快。允许 `PACE_TOL_S` 的 GPS 抖动（1 s/km，
佳明/高驰的圈配速本身就取整到秒），但首尾必须真的拉开 `MIN_GAIN_*` 的差距：
否则一圈圈匀速跑也算「渐加速」，彩蛋就不稀奇了。

判定只看数据，不看运动类型：骑行/游泳的 `pace_s` 同样是「每公里秒数」，
语义一致。纯标准库、零 IO；渲染部分给 `actcard.py` 用。
"""
from __future__ import annotations

import colorsys
import hashlib
from urllib.parse import quote
import math

# 至少要 5 段才叫「一路加速」，两三圈太容易凑巧
MIN_SETS = 5
# 允许比上一圈慢不超过 1 s/km（GPS 抖动 / 服务端取整）
PACE_TOL_S = 1.0
# 首尾至少快 4 s/km，且至少快 1.5%，避免把匀速跑当成渐加速
MIN_GAIN_S = 4.0
MIN_GAIN_RATIO = 0.015
# 太短的圈（起停、GPS 漂移、手动误触计圈）不参与判定
MIN_LAP_M = 100.0

BADGE_LINE1 = "完美"
BADGE_LINE2 = "渐加速"


# ------------------------------------------------------------------ 判定
def lap_paces(laps: list[dict] | None) -> list[float]:
    """按时间顺序取出可比的分圈配速（秒/公里）。"""
    out: list[float] = []
    for l in laps or []:
        if not isinstance(l, dict):
            continue
        p = l.get("pace_s")
        if not p or p <= 0:
            continue
        d = l.get("dist_m") or 0
        # 残圈（不满 100 m / 被标成 is_partial）配速不可靠，直接跳过
        if l.get("is_partial") or (d and d < MIN_LAP_M):
            continue
        out.append(float(p))
    return out


def interval_paces(iv: dict | None) -> list[float]:
    """间歇的「强度组」配速：order 里非恢复段，按开始时刻排序。"""
    segs = [o for o in ((iv or {}).get("order") or [])
            if isinstance(o, dict) and not o.get("rest") and (o.get("pace_s") or 0) > 0]
    segs.sort(key=lambda o: o.get("t0") or 0)
    return [float(o["pace_s"]) for o in segs]


def is_perfect(paces: list[float], *, min_sets: int = MIN_SETS,
               tol: float = PACE_TOL_S) -> bool:
    """每圈配速快于等于上一圈（数值非增），且首尾确实拉开了差距。"""
    if len(paces) < min_sets or any(p <= 0 for p in paces):
        return False
    for prev, cur in zip(paces, paces[1:]):
        if cur > prev + tol:        # 慢了超过抖动容差 → 断了
            return False
    gain = paces[0] - paces[-1]
    return gain >= max(MIN_GAIN_S, paces[0] * MIN_GAIN_RATIO)


# 「完美匀速」：分圈配速几乎一模一样。差 2 秒以内，慢配速允许按 0.6% 放宽——
# 5'22" 的配速意味着每圈只差 1~2 秒，这是控速能力最直接的证据。
EVEN_SPREAD_S = 2.0
EVEN_MAX_RATIO = 0.006
EVEN_MIN_SETS = 5
BADGE_EVEN_LINE2 = "匀速跑"


def is_even(paces: list[float], *, min_sets: int = EVEN_MIN_SETS,
            spread: float = EVEN_SPREAD_S, ratio: float = EVEN_MAX_RATIO) -> bool:
    """每圈配速都在同一个极窄带里（与「渐加速」互斥：那个要求首尾拉开 4 秒以上）。

    两条上限取**较宽**的那条，不是同时满足：

    * `spread`（2 s）是地板——快配速（4'00" 时 0.6% 只有 1.44 s）也至少
      允许差 2 秒；
    * `mean * ratio`（0.6%）是慢跑时的放宽——7'00" 允许差到 2.5 秒。

    原来写成 `and`，等于永远按更严的那条卡：5'22" 的 0.6% 只有 1.93 秒，
    比 2 秒还紧，于是「8 圈配速全在 5'20"~5'22"」这种教科书式的匀速跑
    反而拿不到彩蛋（2026-12-02 用户实测反馈）。快配速更惨，4'00" 时上限
    只剩 1.44 秒，几乎不可能命中。倍率的作用是放宽，不该反过来收紧。
    """
    if len(paces) < min_sets or any(p <= 0 for p in paces):
        return False
    lo, hi = min(paces), max(paces)
    mean = sum(paces) / len(paces)
    return (hi - lo) <= max(spread, mean * ratio)


def evaluate_even(laps: list[dict] | None) -> dict | None:
    """命中返回 {'kind':'even','sets','spread_s','pace'}，否则 None。

    只看分圈，不看间歇结构：间歇课本来就该有快有慢，拿「匀速」去套没有意义。
    """
    paces = lap_paces(laps)
    if not is_even(paces):
        return None
    return {"kind": "even", "sets": len(paces),
            "spread_s": round(max(paces) - min(paces), 1),
            "pace": round(sum(paces) / len(paces), 1)}


def evaluate(laps: list[dict] | None, iv: dict | None = None) -> dict | None:
    """命中返回 {'kind','sets','gain_s','first','last'}，否则 None。

    有间歇结构时以强度组为准，不再回退到分圈 —— 两条路径对应两种版式，
    混着判会让一张图里出现「按休息圈判出来的彩虹」。
    """
    if iv:
        paces, kind = interval_paces(iv), "interval"
    else:
        paces, kind = lap_paces(laps), "laps"
    if not is_perfect(paces):
        return None
    return {"kind": kind, "sets": len(paces),
            "gain_s": round(paces[0] - paces[-1], 1),
            "first": paces[0], "last": paces[-1]}


# ------------------------------------------------------------------ 配色
RAINBOW = ("#FF5D73", "#FF9F45", "#FFD84A", "#63E6A0",
           "#4FD8E8", "#5C9CFF", "#B981FF")


def _hsl(t: float, light: int = 62) -> str:
    """色带位置 0..1 → 红橙黄绿青蓝紫；逗号写法兼容旧 WebView。"""
    h = (4 + 292 * max(0.0, min(1.0, t))) % 360
    return f"hsl({h:.0f},92%,{light}%)"


EVEN_FROM = "#FFFFFF"
# 白只是柱子的起手一小截，主体是紫——原来三档都太淡（#E9DCFF 几乎等于白），
# 压在深底上一整条柱子发灰，用户提「紫色太浅、白色太多」。
EVEN_TO = ("#B98CFF", "#8B4DFF", "#6520C9")
# 白 → 紫的过渡占到柱子的 38%（上一版只留 10%，整条柱子被紫吃满，
# 白只剩最左一小条，反过来变成「紫色太多」）。色值仍用深紫：白多不等于紫浅，
# 靠拉长白紫过渡来平衡，而不是把紫调回灰白。
EVEN_WHITE_STOP = 0.38


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    a = [int(c1[k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(c2[k:k + 2], 16) for k in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


# 星星纹理：28px 一格，白星压紫端、深紫星压白端——单色星星在渐变上总有一头看不见。
# 整段交给 `quote()` 编码：SVG 里的引号/尖括号原样留着会提前结束 `url(...)`，
# 整条 background 变成非法值，柱子上就什么都看不见（实测过）。
_STAR_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='28' height='28'>"
    "<g fill='#FFFFFF' fill-opacity='.9' transform='translate(0,0) scale(1.25)'>"
    "<path d='M6 2.2 6.9 5 9.7 5.9 6.9 6.8 6 9.6 5.1 6.8 2.3 5.9 5.1 5Z'/></g>"
    "<g fill='#6D3BE0' fill-opacity='.32' transform='translate(12,12) scale(1.05)'>"
    "<path d='M6 2.2 6.9 5 9.7 5.9 6.9 6.8 6 9.6 5.1 6.8 2.3 5.9 5.1 5Z'/></g>"
    "</svg>")
_STAR_TILE = "data:image/svg+xml," + quote(_STAR_SVG, safe="")


def even_bg(i: int, n: int) -> str:
    """「完美匀速」的柱子底色：白 → 紫渐变 + 星星纹理（可直接塞进 style）。

    渐变的紫端随圈序加深，整张表读起来是一条从白到紫的带子；
    每根柱子自己也是左白右紫，所以单独看一根也成立。

    白 → 紫的过渡占前 38%，之后是紫到深紫——白和紫各占一端，
    既不「整条发白」（白铺满时饱和度被稀释），也不「整条吃紫」。
    """
    t = (i + 0.5) / max(1, n)
    k = t * (len(EVEN_TO) - 1)
    lo = EVEN_TO[min(int(k), len(EVEN_TO) - 1)]
    hi = EVEN_TO[min(int(k) + 1, len(EVEN_TO) - 1)]
    end = _lerp_hex(lo, hi, k - int(k))
    deep = _lerp_hex(end, "#2B0B5E", 0.22)     # 右端再压深一档，柱子有纵深
    return (f"url({_STAR_TILE}) repeat, "
            f"linear-gradient(90deg,{EVEN_FROM} 0%,{end} "
            f"{EVEN_WHITE_STOP * 100:.0f}%,{deep} 100%)")


def rainbow_bg(i: int, n: int) -> str:
    """第 i / n 条数据的彩虹渐变：相邻条首尾接得上，整组看是一条连续色带。"""
    span = max(1, n - 1)
    t0 = i / span
    t1 = min(1.0, t0 + 0.75 / span + 0.04)
    return f"linear-gradient(90deg,{_hsl(t0, 57)},{_hsl(t1, 66)})"


def rainbow_hex(i: int, n: int) -> str:
    """给不需要渐变的场景（图例小色块）用，与 `rainbow_bg` 同一条色带。"""
    t = i / max(1, n - 1)
    h = (4 + 292 * max(0.0, min(1.0, t))) % 360
    r, g, b = colorsys.hls_to_rgb(h / 360, 0.62, 0.92)
    return f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"


# ------------------------------------------------------------------ 徽章
def _star_path(cx: float, cy: float, r_out: float, r_in: float,
               n: int = 5, start: float = -90.0) -> str:
    pts = []
    for k in range(n * 2):
        r = r_out if k % 2 == 0 else r_in
        a = math.radians(start + k * 180.0 / n)
        pts.append(f"{cx + r * math.cos(a):.1f},{cy + r * math.sin(a):.1f}")
    return "M" + " L".join(pts) + " Z"


def _sparkle(cx: float, cy: float, r: float, opacity: float = 0.8) -> str:
    """四角小星星，给徽章加一点「闪」的感觉。"""
    pts = []
    for k in range(8):
        rr = r if k % 2 == 0 else r * 0.16
        a = math.radians(-90 + k * 45)
        pts.append(f"{cx + rr * math.cos(a):.1f},{cy + rr * math.sin(a):.1f}")
    return (f'<path d="M{" L".join(pts)} Z" fill="#FFFFFF" '
            f'opacity="{opacity}"/>')


def badge_html(uid: str = "gcEgg") -> str:
    """右上角炫彩五角星徽章（纯 SVG，不依赖 CSS clip-path / conic-gradient）。

    彩虹渐变星 + 深色圆形奖章芯，芯上两行「完美 / 渐加速」；外圈再叠一层
    模糊彩虹光晕。渐变 id 带 uid，页面里嵌多张活动图也不会串色。
    """
    star = _star_path(80, 80, 72, 31)
    g = f"url(#{uid}Rainbow)"
    stops = "".join(
        f'<stop offset="{i / (len(RAINBOW) - 1):.3f}" stop-color="{c}"/>'
        for i, c in enumerate(RAINBOW))
    return f'''<div class="egg-badge" aria-hidden="true">
<svg viewBox="0 0 160 160" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="{uid}Rainbow" x1="0" y1="0" x2="1" y2="1">
      {stops}
    </linearGradient>
    <linearGradient id="{uid}Sheen" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0.32" stop-color="#FFFFFF" stop-opacity="0"/>
      <stop offset="0.46" stop-color="#FFFFFF" stop-opacity="0.55"/>
      <stop offset="0.58" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
    <filter id="{uid}Blur" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur stdDeviation="7"/>
    </filter>
  </defs>
  <circle cx="80" cy="82" r="64" fill="{g}" opacity="0.55"
          filter="url(#{uid}Blur)"/>
  <path d="{star}" transform="translate(0,4)" fill="#050A12" opacity="0.75"/>
  <path d="{star}" fill="{g}" stroke="#0A1220" stroke-width="3.5"
        stroke-linejoin="round"/>
  <path d="{star}" fill="url(#{uid}Sheen)" opacity="0.5"/>
  <path d="{star}" fill="none" stroke="#FFFFFF" stroke-opacity="0.42"
        stroke-width="1.2" stroke-linejoin="round"/>
  <circle cx="80" cy="84" r="38" fill="#0B1220" fill-opacity="0.90"
          stroke="{g}" stroke-width="3"/>
  <circle cx="80" cy="84" r="38" fill="none" stroke="#FFFFFF"
          stroke-opacity="0.18" stroke-width="1"/>
  <text x="80" y="80" text-anchor="middle" font-size="28" font-weight="800"
        font-family="Microsoft YaHei,PingFang SC,sans-serif" fill="#FFFFFF"
        stroke="#0A1220" stroke-width="2.5" paint-order="stroke">{BADGE_LINE1}</text>
  <text x="80" y="104" text-anchor="middle" font-size="19" font-weight="700"
        font-family="Microsoft YaHei,PingFang SC,sans-serif" fill="#EAF4FF"
        stroke="#0A1220" stroke-width="2.5" paint-order="stroke"
        letter-spacing="0.5">{BADGE_LINE2}</text>
  {_sparkle(20, 28, 11, 0.85)}
  {_sparkle(139, 34, 8, 0.7)}
  {_sparkle(137, 131, 7, 0.6)}
  {_sparkle(24, 137, 6, 0.55)}
</svg></div>'''


def even_badge_html(uid: str = "gcEven") -> str:
    """「完美匀速跑」徽章：白→紫星，文案 完美 / 匀速跑。

    和彩虹那枚同构（同一套 .egg-badge 定位、同样的星形），只换渐变与文案——
    两枚并排放在两张图上时，一眼能看出是同一族彩蛋。
    """
    star = _star_path(80, 80, 72, 31)
    g = f"url(#{uid}Even)"
    # 白占前 30%（和柱子同口径：白紫要看得见两头）——上一版只留 12%，
    # 徽章整枚发紫。等距排布时白→浅紫本来会拖到 33%，这里显式给个 30%。
    _lo = 0.30
    stops = "".join(
        f'<stop offset="{_lo + i / (len(EVEN_TO) - 1) * (1 - _lo):.3f}" stop-color="{c}"/>'
        for i, c in enumerate(EVEN_TO))
    return f'''<div class="egg-badge" aria-hidden="true">
<svg viewBox="0 0 160 160" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="{uid}Even" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#FFFFFF"/>
      {stops}
    </linearGradient>
    <filter id="{uid}Blur" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur stdDeviation="7"/>
    </filter>
  </defs>
  <circle cx="80" cy="82" r="64" fill="{g}" opacity="0.5"
          filter="url(#{uid}Blur)"/>
  <path d="{star}" transform="translate(0,4)" fill="#0A0713" opacity="0.7"/>
  <path d="{star}" fill="{g}" stroke="#150E24" stroke-width="3.5"
        stroke-linejoin="round"/>
  <path d="{star}" fill="none" stroke="#FFFFFF" stroke-opacity="0.5"
        stroke-width="1.2" stroke-linejoin="round"/>
  <circle cx="80" cy="84" r="38" fill="#0D0A17" fill-opacity="0.92"
          stroke="{g}" stroke-width="3"/>
  <circle cx="80" cy="84" r="38" fill="none" stroke="#FFFFFF"
          stroke-opacity="0.2" stroke-width="1"/>
  <text x="80" y="80" text-anchor="middle" font-size="28" font-weight="800"
        font-family="Microsoft YaHei,PingFang SC,sans-serif" fill="#FFFFFF"
        stroke="#150E24" stroke-width="2.5" paint-order="stroke">{BADGE_LINE1}</text>
  <text x="80" y="104" text-anchor="middle" font-size="19" font-weight="700"
        font-family="Microsoft YaHei,PingFang SC,sans-serif" fill="#F3ECFF"
        stroke="#150E24" stroke-width="2.5" paint-order="stroke"
        letter-spacing="0.5">{BADGE_EVEN_LINE2}</text>
  {_sparkle(20, 28, 11, 0.9)}
  {_sparkle(139, 34, 8, 0.75)}
  {_sparkle(137, 131, 7, 0.65)}
  {_sparkle(24, 137, 6, 0.6)}
</svg></div>'''


def badge_uid(row: dict, title: str | None = None) -> str:
    """稳定且唯一的渐变 id 后缀：同一活动每次出图得到同样的 HTML。"""
    key = str(row.get("activity_id") or title or row.get("name") or "egg")
    return "e" + hashlib.md5(key.encode("utf-8")).hexdigest()[:6]


# ------------------------------------------------------------------ 样式
EGG_CSS = """
/* 「完美渐加速」彩蛋：右上角徽章要给抬头让出位置，避免压住标题/运动标签。
   .page 是相对定位的 flex 容器，绝对定位子元素不占 flex 间隙。 */
.egg-badge{position:absolute;right:18px;top:10px;width:146px;height:146px;
  transform:rotate(9deg);z-index:6;pointer-events:none;
  filter:drop-shadow(0 10px 16px rgba(0,0,0,.55))}
.egg-badge svg{display:block;width:100%;height:100%}
.head.egg{padding-right:160px}
/* 分圈卡顶沿换成一条彩虹高光；不新增行高，截图裁边不受影响 */
.lp.egg::before{height:3px;opacity:1;
  background:linear-gradient(90deg,#FF5D73,#FFD84A,#63E6A0,#4FD8E8,#5C9CFF,#B981FF)}
.lp.egg{border-color:#3B4A60;box-shadow:0 0 38px -20px rgba(140,190,255,.85)}
.lp.egg .lrow .lpace{color:#F4F8FF;text-shadow:0 0 14px rgba(150,200,255,.45)}
.lp.egg .lbar i,.ivband[data-egg] .ivbar,.ivband[data-egg] .ivsb:not(.rest){
  box-shadow:0 0 12px rgba(255,255,255,.20)}
.ivband[data-egg]{border-color:#46536B;
  box-shadow:inset 0 0 40px -24px rgba(150,190,255,.8)}
.egg-sub{font-style:normal;font-weight:700;
  background:linear-gradient(90deg,#FF7A8A,#FFD84A,#5CE1A0,#5C9CFF,#B981FF);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}

/* 「完美匀速」：同族但换成白→紫，卡片描边也一起转淡紫，两枚一眼分得开 */
.lp.egg-even::before{height:3px;opacity:1;
  background:linear-gradient(90deg,#FFFFFF 0%,#DCC9FF 32%,#A46BFF 66%,#6520C9)}
.lp.egg-even{border-color:#5B3F8F;
  box-shadow:0 0 42px -18px rgba(150,90,255,.95)}
.lp.egg-even .lrow .lpace{color:#FBF7FF;
  text-shadow:0 0 14px rgba(185,140,255,.6)}
.lp.egg-even .lbar i{box-shadow:0 0 14px rgba(160,110,255,.5)}
/* 副标题是 13px 小字，压到 #6520C9 会糊在深底上：只用前两档，收在亮紫 */
.egg-even .egg-sub,
.egg-sub.even{background:linear-gradient(90deg,#FFFFFF 0%,#D6BEFF 30%,#A46BFF 70%,#8B4DFF);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
"""


def check() -> None:
    """正反例自检（`cli.py selftest` 会调）。"""
    ramp = [360.0, 352.0, 344.0, 336.0, 328.0, 320.0]
    assert is_perfect(ramp), ramp
    assert is_perfect([300.0, 300.0, 299.0, 298.0, 295.0]), "持平也算快于等于"
    assert is_perfect([360.0, 352.0, 352.6, 344.0, 336.0, 328.0]), \
        "1 s/km 内的抖动要容忍"
    assert not is_perfect(ramp[:4]), "少于 5 圈不触发"
    assert not is_perfect([360, 352, 356, 340, 330, 320]), "中间掉速即断"
    assert not is_perfect([300] * 6), "匀速跑不算渐加速"
    assert not is_perfect([300, 299, 298, 297, 296]), "首尾只快 4 s/km 以下不算"
    assert not is_perfect([360, 352, 344, 336, 328, 400]), "最后冲崩不算"

    # 匀速：8 圈都压在 5'20"~5'22"（用户 2026-12-02 那条真实分圈）
    assert is_even([322, 321, 322, 322, 322, 322, 320, 321]), \
        "差 2 秒的匀速跑必须命中（0.6% 在此配速只有 1.93 s，不能反过来收紧）"
    # 快配速同样至少给 2 秒：4'00" 的 0.6% 只有 1.44 s
    assert is_even([240, 242, 240, 241, 240]), "快配速别被 0.6% 卡到不可能命中"
    # 慢跑按倍率放宽：7'00" 的 0.6% 是 2.52 秒，差 2.4 秒该过（2 秒地板反而不够）。
    # 注：pace_s 由 dur/dist 取整到秒，实际数据里只可能出现整秒差，
    # 所以这条倍率只在浮点配速（导入的 GPX/第三方数据）时才真的起作用。
    assert is_even([420, 422.4, 421, 422, 420]), "慢跑的 0.6% 该是放宽"
    assert not is_even([322, 325, 320, 322, 321]), "差 3 秒以上不算匀速"
    assert not is_even([322, 321, 322, 322]), "少于 5 圈不触发"

    laps = [{"idx": i + 1, "dist_m": 1000.0, "pace_s": p,
             "dur_s": p, "is_partial": False} for i, p in enumerate(ramp)]
    assert evaluate(laps) == {"kind": "laps", "sets": 6, "gain_s": 40.0,
                              "first": 360.0, "last": 320.0}
    assert evaluate(laps + [{"idx": 7, "dist_m": 80.0,
                             "pace_s": 999.0, "dur_s": 80.0,
                             "is_partial": True}])["sets"] == 6, "残圈不参与"
    assert evaluate(laps[:4]) is None

    iv = {"order": [
        {"t0": i * 200.0, "spd": 1000.0 / p, "pace_s": p,
         "rest": False} if i % 2 == 0 else
        {"t0": i * 200.0 + 100.0, "spd": 1.0, "pace_s": None,
         "rest": True}
        for i, p in enumerate(sum(([p, p] for p in ramp), []))]}
    got = evaluate(laps[:2], iv)
    assert got and got["kind"] == "interval" and got["sets"] == 6, got
    assert "完美" in badge_html() and "渐加速" in badge_html()
    assert "linear-gradient(90deg,hsl(" in rainbow_bg(0, 6)
