"""单次活动图：把一次跑步渲染成一张竖版 PNG（画幅 1160 宽，成品 1080×1920）。

版式（自上而下）
----------------
1. 抬头：活动名 / 日期时间 / 地点天气
2. 主数字：配速 + 距离/用时/爬升/步频/步幅/心率
3. 左：无底图轨迹线；右：心率五区（彩色）+ 功率五区
4. 配速 + 心率双轴曲线
5. 跑步技术（步频/步幅/触地/垂直振幅）+ 负荷
6. 分圈横条（速度用长度与颜色两重编码）

宽度一律从版心反推
------------------
页面 1160 - 左右各 36 = 1088 的版心（原 1080/1008，加宽是为让内容比例
贴近 9:16 导出画幅），卡片再扣掉边框与内边距才是内容宽度。
早前把曲线按 1000px 硬写，比实际内容宽 42px，右侧刻度就被裁到卡片外面了；
现在统一用下面的常量算，SVG 不会溢出。

关于地图合规
------------
默认只画自己的 GPS 折线，不叠任何在线底图（腾讯/高德都不接），因此不涉及
地图数据资质问题。若在 `data/amap.json` 里配了高德 Web 服务 Key，轨迹卡会
改铺一张高德静态地图当底图——那是走持证服务商的在线接口，合规；但不能裁掉
它的水印，也不能把底图扒下来当素材分发。底图只在本地生成，不随日看板上线，
因为「轨迹 + 底图」等于更精确的个人位置信息。

底图由我们自己取景，折线也自己画
--------------------------------
`basemap.fit()` 用 `location`+`zoom` 定住画幅（不让高德自动取景——它留的内边距
是黑盒，叠自己的线必然错位），`to_px()` 因此能把经纬度算成画幅内像素。底图只当
背景（叠一层 SVG 滤镜压暗降饱和），发光轨迹仍由本文件绘制，两者共用同一条
`p' = p*s + t` 变换。踩过的三个坑写在 `basemap.py` 和 `_track_on_map()` 里：
坐标系要纠偏、高德一个 zoom 是 512×2^z、变换不能写成三段串联。

将来若要叠实拍照片做底图，放在 data/photos/<activity_id>.jpg 即可，代码会
自动取用；照片是用户自己的素材，同样不涉地图底图。

注意：轨迹是个人信息（会暴露常跑路线与居住区域），默认只出本地图，不自动
发布到线上站点。
"""
from __future__ import annotations

import datetime as dt
import html
import json
import math
import os
import re
import subprocess
from pathlib import Path

from . import brand as BR
from .activity import detail_track as _detail_track
from .activity import project, projector
from .activity import resolve_training as _resolve_training
from .card import _find_browser
from .exportspec import probe as _export_probe
from .metrics import num
from . import privacy as PV
# 间歇切分与彩蛋判定都在内核里（纯函数，App 与服务端同一份）。
from kernel import easteregg as EG
from kernel import focus as FOC
from kernel import interval as IV
from . import hrzones as HRZ
from . import exporttheme as _ET
from . import theme as _TH
from . import sports as SP
from . import runnersig as _RSIG

# 画幅宽 1080：内容高度约 1830（桌面/手机实测一致），裁掉页面留白后
# 比例 ≈ 1.81，与 9:16 的 1.778 只差 2%，contain 后四边几乎只剩安全带。
# 曾经试过加宽到 1160 想让比例更贴近，结果内容反而变「矮胖」（1.69），
# 上下留白被撑到 4.5%——画幅不是越宽越好，要跟内容高度配。
# 版心宽度必须由这里的常量驱动（见 CSS 里的 --page-w/--trk-w/--tw-w），
# 写死旧值会让卡片撑出 body 被裁掉，看起来就像「数据溢出边框」。
W, H = 1080, 2250
_EXPORT_PROBE = _export_probe()   # 手机端导出探针，桌面无头截图不调用

# ---- 几何常量：卡片内容宽度 = 版心 - 边框(2) - 左右内边距 ------------------
PAD = 36                       # 页面左右留白
INNER = W - PAD * 2            # 1008
GAP = 16                       # 卡片间距
TRK_W = 468                    # 轨迹卡外宽（占版心 46.4%）
ZC_W = INNER - TRK_W - GAP     # 分区卡外宽
TRK_CW = TRK_W - 2 - 22 * 2    # 轨迹卡内容宽
ZC_CW = ZC_W - 2 - 24 * 2      # 分区卡内容宽
CH_CW = INNER - 2 - 24 * 2     # 曲线卡内容宽
TRK_CH = 225                   # 轨迹画面高度（由分区卡内容反推，见 CSS .mid）
MID_H = 310                    # 轨迹 / 分区 两卡同高（去掉功率条后可以矮一截）
# 跑步技术 / 负荷 两卡：技术卡固定 1.18 份，负荷卡吃掉剩下的 1 份。
# 两卡总宽必须等于版心，否则右缘会比上面的卡片短一截（曾多减一个 GAP）。
TECH_W = INNER
TW_W = round(TECH_W * 1.18 / 2.18)
LD_W = TECH_W - TW_W
TW_CW = TW_W - 2 - 48          # 技术卡内容宽
LD_CW = LD_W - 2 - 48          # 负荷卡内容宽
TECH_H = 344                   # 两卡同高（1.6.1 起 +22：负荷卡多了参照与 TE 释义两行）
SPK_H = 140                    # 步频 / 步幅走势高度（原 96，去掉区间条后加高）


def track_box(row: dict | None = None) -> tuple[int, int]:
    """轨迹底图取景 / 显示用的画幅（px）。

    方舟皮肤跑步模板的轨迹框是 478×330（`arknights_card.TRK_W/H`），旧模板是
    `TRK_CW × TRK_CH`。`basemap.ensure` 里的 fit 与 `_track_on_map` 里的 frame
    必须用**同一套尺寸**；否则按旧模板的小框取景、再放进方舟的大框里画，会
    整张缩小还盖不满（2027-01-02 用户报「活动底图缩放比较小」）。
    """
    try:
        from . import arknights_card as _AKC, theme as _TH
        if _TH.current() == "arknights" and _AKC.can_handle(row or {}):
            return _AKC.TRK_W, _AKC.TRK_H
    except Exception:      # noqa: BLE001 - 判定失败就退回旧模板尺寸
        pass
    return TRK_CW, TRK_CH

BG = "#0F1319"
CARD = "#121E2C"
LINE = "#23364A"
TEXT = "#EDF1F5"
MUTED = "#8FA4BF"

# 五区配色：由冷到热，与表盘/常见运动 App 的语义一致
ZONE_COLORS = ["#5FA8E0", "#4FD6A6", "#E8C547", "#E8843A", "#E06A5F"]
# 曲线与坐标轴同色：主指标线跟随运动主题色（跑步青/骑行橙…），心率恒为橙，
# 不用读图例也知道哪条对应哪根轴
AXIS_HR = "#EE9A55"
# 海拔带用中性灰蓝：它是第三条泳道，但不是第三条主角线。
# 用主色会和配速混成一种颜色，用橙色又跟心率撞，灰色最不容易误读。
AXIS_ELE = "#8FA3B8"
# Z1–Z5 的中文副名统一走 hrzones：时长是佳明按账号里的心率区间算的，
# 名称也必须用佳明 Connect 那一套（config.json 的 hr_zone_names 可覆盖）。
# 旧版这里写死 E/M/I/T/R 训练强度名「恢复/有氧/节奏/阈值/无氧」，与 Z1–Z5
# 边界不重合，会和佳明 App 里的名称对不上。
ZONE_NAMES = list(HRZ.ZONE_LABELS)

# ---- 运动类型主题 -----------------------------------------------------------
# 一张活动图不该只有跑步一套皮。这里按 activityType.typeKey 给出：
#   tag  右上角标记的文案
#   acc  主色（轨迹折线、主数字渐变、配速/速度曲线、走势线）
#   acc2 辅色（渐变末端，让轨迹带一点方向感）
#   kind 主指标口径 pace=配速/km、speed=时速、pace100=配速/100m、duration=时长
# 配色按项目直觉分家：跑步青、骑行星橙、游泳蔚蓝、徒步草绿、力量紫。
# 0.6.9 把兜底色、分区首尾色、卡片/边框的灰黑换成品牌蓝青系，运动主色
# 仍按项目保留语义，只让「底」和 icon 的深空蓝 + 科技蓝协调。
SPORTS: dict[str, tuple[str, str, str, str]] = {
    "running": ("跑步", "#5CE1D0", "#3FA9F5", "pace"),
    "trail_running": ("越野跑", "#A8E063", "#4E9F3D", "pace"),
    "treadmill_running": ("跑步机", "#5CE1D0", "#3FA9F5", "pace"),
    "track_running": ("跑道跑", "#5CE1D0", "#3FA9F5", "pace"),
    "virtual_run": ("虚拟跑", "#5CE1D0", "#3FA9F5", "pace"),
    "cycling": ("骑行", "#FFC46B", "#F2794E", "speed"),
    "road_biking": ("公路骑行", "#FFC46B", "#F2794E", "speed"),
    "mountain_biking": ("山地骑行", "#C9E36B", "#4E9F3D", "speed"),
    "gravel_cycling": ("碎石骑行", "#D9CB7A", "#8E7A3A", "speed"),
    "indoor_cycling": ("室内骑行", "#FFB35C", "#E86A3C", "speed"),
    "swimming": ("游泳", "#7CD3FF", "#3B7BE0", "pace100"),
    "lap_swimming": ("泳池游泳", "#7CD3FF", "#3B7BE0", "pace100"),
    "open_water_swimming": ("公开水域", "#6FC3F0", "#2E6FD6", "pace100"),
    "hiking": ("徒步", "#9FE08A", "#3E9E63", "pace"),
    "walking": ("健走", "#9BE7C4", "#39A98A", "pace"),
    "strength_training": ("力量", "#C2A8FF", "#7C5CF6", "duration"),
    "indoor_cardio": ("室内有氧", "#C2A8FF", "#7C5CF6", "duration"),
    "yoga": ("瑜伽", "#F2A8D8", "#B85CF6", "duration"),
    "rowing": ("划船", "#7CD3FF", "#3B7BE0", "speed"),
    "indoor_rowing": ("划船机", "#7CD3FF", "#3B7BE0", "speed"),
    "skiing": ("滑雪", "#AFD7FF", "#4E7FBF", "speed"),
    "other": ("运动", "#9FB3C8", "#5B7A99", "pace"),
}
SPORT_FALLBACK = ("运动", "#5FA8E0", "#3B82F6", "pace")


def theme_for(activity_type: str | None) -> dict:
    """按运动类型取主题，顺带算好标签底/边的三档色阶（同一个主色压暗得来）。"""
    key = (activity_type or "").strip().lower()
    from .sports import family
    fallback = SPORTS["cycling"] if family(key) == "bike" else SPORTS["running"] if family(key) == "run" else SPORT_FALLBACK
    tag, acc, acc2, kind = SPORTS.get(key, fallback)
    # 皮肤可以让活动图的主色对跟着走（圣诞是浆果红），没定义就保持运动类型色
    from . import exporttheme as _ET
    from . import theme as _TH

    _ov = _ET.activity_accent(_TH.current())
    if _ov.get("acc"):
        acc, acc2 = _ov["acc"], _ov["acc2"]
    # arknights 下把跑步的青绿换成设计稿的钢青；骑行/游泳保留各自语义色
    if _TH.current() == "arknights" and family(key) == "run":
        acc, acc2 = "#4EC4D6", "#1B8399"
    return {
        "key": key or "other",
        "tag": tag, "acc": acc, "acc2": acc2, "kind": kind,
        "tag_bg": _mix(acc, BG, 0.86),      # 深底带一点主色
        "tag_bd": _mix(acc, BG, 0.52),      # 描边更亮一档
        "grad2": _mix(acc2, "#FFFFFF", 0.55),  # 主数字渐变的末端（跑步≈#9FD8FF，与旧版一致）
        "is_run": family(key) == "run",
    }


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


# 格式化（配速/时长/时速）与天气词表统一在 actfacts：活动图与照片海报共用
# 一份，避免「同一活动两张图数字格式不一样」。这里导入后仍以原名对外暴露。
from .actfacts import WIND_CN, WEATHER_CN, dur_txt, kmh, pace_txt  # noqa: E402


def _recent_load(row: dict) -> tuple[float, int, float] | None:
    """近 7 天（含本次）的累计负荷、次数、本次负荷。

    出图是本地行为，读的是同一台机器上的库，所以一次聚合查询就够。
    库里没有这条活动、或表结构不对，返回 None，卡片上就不显示这一行——
    宁可少一行，也不编一个「参照」出来。
    """
    d = str(row.get("date") or "")[:10]
    if not d:
        return None
    try:
        start = (dt.date.fromisoformat(d) - dt.timedelta(days=6)).isoformat()
    except ValueError:
        return None
    home = os.environ.get("GARMIN_HOME")
    base = Path(home).expanduser() if home else Path(__file__).resolve().parent.parent
    db = base / "data" / "garmin.db"
    if not db.exists():
        return None
    try:
        import sqlite3
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            got = c.execute(
                "SELECT COALESCE(SUM(load),0), COUNT(*) FROM activities"
                " WHERE date BETWEEN ? AND ? AND load > 0", (start, d)).fetchone()
        finally:
            c.close()
    except Exception:      # noqa: BLE001 - 读不到就当没有参照，不影响出图
        return None
    total, n = float(got[0] or 0), int(got[1] or 0)
    if n <= 0:
        return None
    return (total, n, float(num(row.get("load")) or 0))


def _hcell(v: str, u: str, wd: int = 0, tier: str = "") -> str:
    """hero 右侧的一格。

    `wd=1` 表示值是文字（如「主要益处」），字号要降一档。
    `tier` 是这一格的视觉等级：k2 = 本次训练的两个锚点（用时 / 平均心率），
    k3 = 辅助指标。六格同字号时用户扫不出主次，一眼看过去全是数字。
    """
    cls = " ".join(x for x in ("st", "wd" if wd else "", tier) if x)
    return f'<div class="{cls}"><b>{v}</b><span>{u}</span></div>'


# 主要益处：Garmin 的 trainingEffectLabel（Connect 里这一格就叫「主要益处」）。
# 只留 2~4 字，hero 右侧的格子窄，长词组会把整列撑开。
BENEFIT = {
    "RECOVERY": "恢复",
    "AEROBIC_BASE": "有氧基础",
    "TEMPO": "节奏",
    "LACTATE_THRESHOLD": "乳酸阈值",
    "VO2MAX": "最大摄氧",
    "ANAEROBIC_CAPACITY": "无氧能力",
    "SPEED": "速度",
    "MAINTAIN": "维持",
}


def benefit_te(te) -> str:
    """按有氧 TE 分级给一个保守说法（Garmin 缺标签、高驰没这字段都用它）。

    留「—」等于白占一格；TE 至少说明这次练到什么程度，而且是可解释的量化
    口径（<1 基本没效果、2~3 维持、3~4 提升）。
    """
    v = num(te) or 0.0
    for cut, txt in ((4.0, "大幅提升"), (3.0, "提升"), (2.0, "维持"), (1.0, "轻微")):
        if v >= cut:
            return txt
    return "热身"


def benefit(raw: dict) -> str:
    """Garmin 的 trainingEffectLabel；缺标签时按有氧 TE 兜底。"""
    lab = str(raw.get("trainingEffectLabel") or "").upper()
    if lab in BENEFIT:
        return BENEFIT[lab]
    return benefit_te(raw.get("aerobicTrainingEffect"))


def _pace_series(run: list, win: int = 8) -> list:
    """按**距离窗口**算配速（秒/公里）：窗口内的耗时 ÷ 窗口内的位移。

    以前是固定 8 个采样点（≈8 秒）：GPS 每秒的里程本身有 ±3 m 抖动，8 秒只
    走了 ~37 m，这点抖动直接变成 ±25 秒/公里的假尖峰——图上全是锯齿，而分圈
    却清一色 5'22"（真机 2026-12-01 那张 12 km 就是被问到的）。按距离切窗口，
    同样的抖动摊到 250 m 上就只剩 ±1 秒，曲线才反映真实起伏。
    """
    out = []
    if not run:
        return out
    meters = float(win) * 30.0        # win=8 → 240 m 左右
    k = 0
    for i, p in enumerate(run):
        d_i = p.get("dist") or 0.0
        # 窗口最多回看到上一个点：长活动落库时序被抽稀到几十秒一个点
        # （203 km 接力 600 点 ≈ 93 s/点，一步就 340 m > 240 m 窗口），
        # 原来会一路推到 k==i、dd=0 全部变 None，整条配速曲线成空白
        # （用户 2027-01-02 截图里「配速与心率」只剩零星几段就是这个）。
        while k + 1 < i and (d_i - (run[k].get("dist") or 0.0)) > meters:
            k += 1
        dd = d_i - (run[k].get("dist") or 0.0)
        dt = (p.get("t") or 0) - (run[k].get("t") or 0)
        # 位移太小（原地/GPS 打点漂移、起跑头几十米）就不给值，宁可断线也不画假数
        out.append(dt / (dd / 1000.0) if dt >= 10 and dd >= 40 else None)
    return out


def _median_filter(vals: list, window: int = 3) -> list:
    """中值滤波：干掉单点跳变，保留真实起伏。"""
    if window <= 1 or len(vals) < window:
        return vals
    half = window // 2
    out = []
    for i in range(len(vals)):
        if vals[i] is None:
            out.append(None)
            continue
        seg = [v for v in vals[max(0, i - half): i + half + 1] if v is not None]
        out.append(sorted(seg)[len(seg) // 2] if seg else None)
    return out


def _smooth(vals: list, window: int = 7) -> list:
    if window <= 1 or len(vals) < window:
        return vals
    out, half = [], window // 2
    for i in range(len(vals)):
        lo, hi = max(0, i - half), min(len(vals), i + half + 1)
        seg = [v for v in vals[lo:hi] if v is not None]
        out.append(sum(seg) / len(seg) if seg else None)
    return out


# ------------------------------------------------------------------ 轨迹
# 底图滤镜：高德返回的是浅底图，直接铺会跟深色看板打架。压饱和 + 压亮 +
# 略微提对比，让它退成「背景」，轨迹线才是主角。特意不做反相——反相会把
# 高德的水印一起改掉，那属于修改地图内容。
#
# 注意别用 CSS `filter:grayscale()...` 写 style：无头 Chrome 对 SVG <image>
# 的 CSS filter 函数串不生效（实测底图原样透出来，亮得跟看板打架），得用
# feColorMatrix + feComponentTransfer 这套原生原语。
MAP_BRIGHT = 0.46        # 整体压暗（越小白底图越暗）
MAP_CONTRAST = 1.18      # 提对比，免得压暗后道路全糊成一片
MAP_SAT = 0.22           # 去饱和，青绿路网褪成冷灰


def _map_filter() -> str:
    """把 brightness / contrast / saturate 换算成 fe 原语。

    CSS 的 brightness(b) 是乘 b，contrast(c) 是 (x-0.5)*c+0.5，串起来就是
    线性变换 slope=b*c、intercept=0.5*(1-c)，正好对应 feFuncX 的 linear。
    """
    slope = MAP_BRIGHT * MAP_CONTRAST
    bias = 0.5 * (1 - MAP_CONTRAST)
    funcs = "".join(
        f'<feFunc{c} type="linear" slope="{slope:.3f}" intercept="{bias:.3f}"/>'
        for c in "RGBA"[:3])
    return (f'<filter id="mapdim" color-interpolation-filters="sRGB">'
            f'<feColorMatrix type="saturate" values="{MAP_SAT}"/>'
            f'<feComponentTransfer>{funcs}</feComponentTransfer></filter>')


PIN_R = 5.0      # 起终点标记半径：绿圆点用 r，红方块用边长 2r，两者视觉尺寸一致


def _pins(pts: list, r: float = PIN_R) -> str:
    """起点绿圆点 / 终点红方块，**同一个尺寸**。

    早前为了处理「起终点几乎重合」，把绿点放大到 1.9 倍垫在下面，结果两个标记
    一大一小，看着像画错。现在统一：远就各画各的；真重合（绕圈跑，差距不到
    4px）时把两个标记叠成同心的一套——绿点在里、红方块只描边罩在外面，仍然
    是同一档尺寸，起终点都认得出。
    """
    sx, sy = pts[0]
    ex, ey = pts[-1]
    side = r * 2

    def disc(x: float, y: float, c: str) -> str:
        return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{c}" '
                f'stroke="#0F1319" stroke-width="1.8"/>')

    def block(x: float, y: float, c: str, size: float, rx: float = 1.0) -> str:
        hf = size / 2
        return (f'<rect x="{x - hf:.1f}" y="{y - hf:.1f}" width="{size}" height="{size}" '
                f'rx="{rx}" fill="{c}" stroke="#0F1319" stroke-width="1.8"/>')

    dist = math.hypot(ex - sx, ey - sy)
    # 距离小于一个标记的宽度就并成一个：红方块里嵌一颗绿点。硬画两个的话红方块
    # 会啃掉半个绿点，看着像画重了；并起来正好表达「起终点是同一个地方」。
    if dist < side + 1.5:
        mx, my = (sx + ex) / 2, (sy + ey) / 2
        box = side + 2
        hf = box / 2
        return (f'<rect x="{mx - hf:.1f}" y="{my - hf:.1f}" width="{box}" height="{box}" '
                f'rx="1.5" fill="#E05555" stroke="#0F1319" stroke-width="1.8"/>'
                f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="{r * 0.62:.2f}" fill="#4FD6A6" '
                f'stroke="#0F1319" stroke-width="1"/>')
    return disc(sx, sy, "#4FD6A6") + block(ex, ey, "#E05555", side)


_POI_COLOR = {"start": "#4FD6A6", "end": "#E05555", "stay": "#D6A75A",
              "flight": "#8CC2FF", "train": "#9FE7C8", "race": "#E06A5F"}


def _poi_pins(pins: list, xy, w: int, h: int) -> str:
    """俯视图上的标注点（起点 / 终点 / 住宿…）：带文字，点一下跳高德。

    `xy(lat, lon)` 是调用方给的投影函数，必须跟画轨迹那条线用**同一套**
    变换（底图版是 to_px 再 p'=p*s+t，矢量版是 projector）。少乘一次 s，
    标注就和轨迹错开，看着像「住宿标到山沟里了」。

    字号按 viewBox 给：这张图在手机上是等比缩到 ~340 px 宽显示的，
    720 里的 20 px 字实际只有 9 px，比这再小就认不出来了。
    """
    pts = []
    for p in pins:
        px, py = xy(p["lat"], p["lon"])
        pts.append((px, py, p))

    # 起终点几乎重合（绕圈赛道）时并成一个「起 / 终」，别画两坨叠在一起
    st = [x for x in pts if x[2].get("kind") == "start"]
    en = [x for x in pts if x[2].get("kind") == "end"]
    merged = None
    if st and en and math.hypot(st[0][0] - en[0][0], st[0][1] - en[0][1]) < 16:
        merged = (st[0][0], st[0][1])
        pts = [x for x in pts if x[2].get("kind") not in ("start", "end")]
        pts.append((merged[0], merged[1], {
            "kind": "start", "label": "起 / 终",
            "url": st[0][2].get("url") or en[0][2].get("url"),
            "act": st[0][2].get("act") or en[0][2].get("act")}))

    out = []
    for x, y, p in pts:
        if not (-20 <= x <= w + 20 and -20 <= y <= h + 20):
            continue          # 落在画幅外的（地址解析到几十公里外）不硬画
        color = _POI_COLOR.get(p.get("kind") or "", "#8CC2FF")
        label = str(p.get("label") or "")[:8]
        # 靠右边时把文字翻到左边，避免被裁掉
        flip = x > w - 110
        tx_ = x - 13 if flip else x + 13
        anchor = "end" if flip else "start"
        # 前面垫一个透明大圆：可见标记只有 r=9（手机上缩到 ~4px），
        # 没有这层命中区，手指根本点不中导航链接
        g = (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="28" fill="transparent"/>'
             f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="{color}" '
             f'stroke="#0B111A" stroke-width="2.5"/>'
             f'<text x="{tx_:.1f}" y="{y + 7:.1f}" fill="{color}" font-size="20" '
             f'font-weight="700" text-anchor="{anchor}" paint-order="stroke" '
             f'stroke="#0B111A" stroke-width="4">{esc(label)}</text>')
        url = p.get("url")
        act = p.get("act") or ""
        # href 是桌面浏览器 / 没装高德时的网页兜底；data-act 让 App 里的
        # JS 桥直接发 androidamap:// Intent（BRIDGE_JS 会 preventDefault）。
        if url or act:
            attrs = f' href="{esc(url)}"' if url else ""
            if act:
                attrs += f' data-act="{esc(act)}"'
            g = f"<a{attrs}>{g}</a>"
        out.append(g)
    return "".join(out)


def _track_on_map(track: list, w: int, h: int, bm: dict, theme: dict | None = None,
                  href: str | None = None, pins: list | None = None,
                  fluid: bool = False) -> str:
    """底图版轨迹：底图当背景，折线仍由我们画。

    取景是我们自己用 location+zoom 定的（见 basemap.fit），并且那张图是按
    「回缩后的画幅」取的（meta 的 w/h 是**图片**尺寸，不是卡片画幅），所以
    这里只有一个变换 p' = p*s + t：s 取 fit 定下的回缩比例（永远 ≤1，底图
    只缩不放），t 把轨迹外框的中心对到画幅中心，再夹住保证图四边盖满。
    这套几何在 `basemap.frame` 一处（新页的接口也用同一份）。
    """
    from . import basemap as B

    th = theme or theme_for(None)
    _xy, g = B.frame(track, bm["meta"], w, h)
    pts = g["pts"]
    iw, ih = g["w"], g["h"]
    # 底图**不再是 SVG `<image>`，改成 CSS 背景层**。
    # 原因：一批手机浏览器内核根本不加载 SVG 里的 `<image>`——不发请求、
    # 不报错，服务端日志里干干净净（2026-11-27 网页足迹页踩过，现在活动图
    # 又踩了一次）。CSS 背景图走普通的图片加载路径，这些内核都认。
    # 定位公式就是原来那条 p' = p*s + t：背景尺寸 = 图片尺寸 × s，
    # 背景位置 = (tx, ty)（CSS 的 background-position 从左上角起算，负值即偏出）。
    # 底图文件名是「活动 + bounds」的 hash：图重生成后名字不变，而浏览器
    # 缓存里可能正躺着一张坏图（当时生成失败 / 传输截断），同一个 URL 再也
    # 不回源——表现就是「底图永远空白」（2026-11-28 用户报的正是这个）。
    # 把版本号缀在 URL 上：图一变 URL 就变，一定重新下载。
    # 版本号由上层给（`appapi` 取文件 mtime 塞进 `bm["ver"]`）；拿不到就退回
    # 直接 stat 路径（App 内联图片那条路传的是真实路径）。
    _ver = bm.get("ver")
    if _ver is None:
        try:
            _ver = int(Path(str(bm.get("png") or "")).stat().st_mtime)
        except (OSError, ValueError):
            _ver = 0
    _bh = (href if href else str(bm["png"]))
    if _ver:
        _bh += ("&" if "?" in _bh else "?") + f"v={int(_ver)}"
    _ih = esc(_bh)
    gs, gtx, gty = g["s"], g["tx"], g["ty"]
    bw, bh = iw * gs, ih * gs
    # `fluid=True`：跟着容器宽度缩放（备赛页那类自适应页面用）。
    # 必须**底图也用百分比**：盒子一缩，px 尺寸就不跟着变，路网和轨迹会当场
    # 错位（2026-11-28 用户报「地图超出画面、缩放有问题」——那次连盒子都是
    # 720px 死宽，在 350px 的栏里右边被整块切掉）。
    # 百分比语义：`background-position:p%` 里的 p 是「(盒 - 图) 的百分比」，
    # 所以 p = tx / (w - bw)，与 px 版完全等价，缩放后依然对齐。
    # SVG 用 `height:auto`（靠 viewBox 的固有比例定高），不用 `height:100%`：
    # `aspect-ratio` 要 Chrome 88+，老 WebView 上撑不出高度，100% 会塌成 0。
    if fluid:
        _box = f'width:100%;aspect-ratio:{w}/{h}'
        _bs = f"{bw / w * 100:.3f}% {bh / h * 100:.3f}%"
        _bp = ("%.3f%% %.3f%%" % ((gtx / (w - bw) * 100) if (w - bw) else 0,
                                  (gty / (h - bh) * 100) if (h - bh) else 0))
    else:
        _box = f"width:{w}px;height:{h}px"
        _bs = f"{bw:.1f}px {bh:.1f}px"
        _bp = f"{gtx:.1f}px {gty:.1f}px"
    d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in pts)

    # 有带起终点的标注时不再画默认的绿点/红方块：同一个位置两套标记会打架
    has_se = bool(pins) and any(p.get("kind") in ("start", "end") for p in pins)
    marks = _poi_pins(pins, _xy, w, h) if has_se else _pins(pts)
    poi = "" if (has_se or not pins) else _poi_pins(pins, _xy, w, h)
    return f"""
<div style="position:relative;display:inline-block;{_box};
     border-radius:10px;overflow:hidden;background:#0E131A;vertical-align:top">
<div aria-hidden="true" style="position:absolute;inset:0;background-color:#0E131A;
     background-image:url('{_ih}');background-repeat:no-repeat;
     background-size:{_bs};
     background-position:{_bp};
     opacity:.9;
     filter:brightness({MAP_BRIGHT}) contrast({MAP_CONTRAST}) saturate({MAP_SAT})"></div>
<svg viewBox="0 0 {w} {h}" {'width="100%"' if fluid else f'width="{w}" height="{h}"'} style="position:relative;display:block;{'width:100%;height:auto' if fluid else f'width:{w}px;height:{h}px'}"
     xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">
  <defs>
    <clipPath id="trkclip"><rect x="0" y="0" width="{w}" height="{h}" rx="10"/></clipPath>
    <linearGradient id="mapVeil" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#101A26" stop-opacity="0.44"/>
      <stop offset="55%" stop-color="#101A26" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="#101A26" stop-opacity="0.50"/>
    </linearGradient>
    <linearGradient id="mtrk" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{th['acc']}"/><stop offset="100%" stop-color="{th['acc2']}"/>
    </linearGradient>
    <filter id="mglow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="5"/>
    </filter>
    {_map_filter()}
  </defs>
  <g clip-path="url(#trkclip)">
    <rect x="0" y="0" width="{w}" height="{h}" fill="url(#mapVeil)"/>
    {_trail_svg(d, "mtrk", w=9, glow=0.45, cw=w, ch=h, pick="m")}
    {marks}{poi}
    <text x="{w - 10}" y="{h - 9}" text-anchor="end" class="src">高德地图</text>
  </g>
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="10"
        fill="none" stroke="#2A3542" stroke-width="1"/>
</svg></div>"""


def _trail_svg(d: str, gid: str = "trk", *, w: float = 12,
               glow: float = 0.28, cw: float = 0, ch: float = 0,
               pick: str = "a") -> str:
    """轨迹的画法：默认渐变细线 + 辉光；皮肤声明 candy 时换拐杖糖。

    candy 用「红底 + 白虚线沿路径覆盖」，不用 pattern：pattern 按画布坐标
    铺，斜纹会横穿路线、拐弯处断掉；dash 是沿路径算的，S 弯也均匀。
    """
    if _ET.activity_accent(_TH.current()).get("trail") == "candy":
        # 斜条纹：手杖糖的纹路是绕在棍子上的，不是垂直的横杠。
        # 做法是「斜纹 pattern 铺满画布 + 用轨迹当 mask」——条纹是斜的，
        # 但只出现在轨迹里。dasharray 只能画垂直于路径的横条，做不出这个。
        # pattern 本身按画布坐标铺，直接当 fill 会横穿整张图，所以要 mask。
        band = max(8.0, w * 0.85)
        half = band / 2
        return (f'<defs>'
                f'<pattern id="rcCandy{pick}" width="{band:.1f}" '
                f'height="{band:.1f}" patternUnits="userSpaceOnUse" '
                f'patternTransform="rotate(38)">'
                f'<rect width="{band:.1f}" height="{band:.1f}" fill="#C8283C"/>'
                f'<rect width="{half:.1f}" height="{band:.1f}" fill="#FFF6EE"/>'
                f'</pattern>'
                f'<mask id="rcTm{pick}">'
                f'<path d="{d}" fill="none" stroke="#FFFFFF" stroke-width="{w}" '
                f'stroke-linecap="round" stroke-linejoin="round"/></mask>'
                f'</defs>'
                f'<rect x="0" y="0" width="{cw or 800}" height="{ch or 400}" '
                f'fill="url(#rcCandy{pick})" mask="url(#rcTm{pick})"/>')
    return (f'<path d="{d}" fill="none" stroke="url(#{gid})" stroke-width="{w}" '
            f'stroke-linecap="round" stroke-linejoin="round" opacity="{glow}" '
            f'filter="url(#{("mglow" if gid == "mtrk" else "glow")})"/>'
            f'<path d="{d}" fill="none" stroke="url(#{gid})" stroke-width="3.2" '
            f'stroke-linecap="round" stroke-linejoin="round"/>')


def track_svg(track: list, w: int, h: int, photo: str | None = None,
              basemap: dict | None = None, theme: dict | None = None,
              href: str | None = None, pins: list | None = None,
              fluid: bool = False) -> str:
    th = theme or theme_for(None)
    if basemap:
        # href 给的是「服务端能取到这张图」的 URL：WebView 里 file:// 会被拦，
        # 页面必须走同源的 /basemap/xxx.png
        return _track_on_map(track, w, h, basemap, th, href=href, pins=pins,
                             fluid=fluid)

    # 有标注时把 POI 一起塞进取景范围：只按轨迹算 bbox 的话，城里的酒店
    # 常常被甩到画幅外，标不上。轨迹的像素点仍只取前 len(track) 个。
    _poi_pts = [[p["lat"], p["lon"]] for p in (pins or [])]
    if _poi_pts:
        _all, _xy = projector(track + _poi_pts, w, h, pad=16)
        pts = _all[:len(track)]
    else:
        _xy = None
        pts = project(track, w, h, pad=16)
    if len(pts) < 2:
        return f'<div class="empty" style="width:{w}px;height:{h}px">无轨迹数据</div>'
    has_se = bool(pins) and any(p.get("kind") in ("start", "end") for p in pins)
    marks = _poi_pins(pins, _xy, w, h) if has_se else _pins(pts)
    poi = "" if (has_se or not pins) else _poi_pins(pins, _xy, w, h)
    d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    bg = ""
    if photo:
        _ph = esc(photo)
        bg = (f'<image href="{_ph}" xlink:href="{_ph}" x="0" y="0" '
              f'width="{w}" height="{h}" '
              f'preserveAspectRatio="xMidYMid slice" opacity="0.55"/>'
              f'<rect x="0" y="0" width="{w}" height="{h}" fill="url(#photoVeil)"/>')
    trail = _trail_svg(d, "trk", w=12, glow=0.28, cw=w, ch=h, pick="t")
    return f"""
<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}"
     xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">
  <defs>
    <linearGradient id="trk" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{th['acc']}"/><stop offset="100%" stop-color="{th['acc2']}"/>
    </linearGradient>
    <radialGradient id="photoVeil" cx="50%" cy="50%" r="75%">
      <stop offset="0%" stop-color="#0F1319" stop-opacity="0.35"/>
      <stop offset="100%" stop-color="#0F1319" stop-opacity="0.88"/>
    </radialGradient>
    <filter id="glow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="7"/>
    </filter>
  </defs>
  {bg}
  {trail}
  {marks}{poi}
</svg>"""


# ------------------------------------------------------------------ 曲线
def ele_span(points: list) -> tuple[float, float] | None:
    """海拔起伏的 (最低, 最高)；不够显著就返回 None。

    判据是「跨度 ≥ 12 m」：平路跑的海拔序列只会在几米内飘，画出来是一条直线，
    白占一条泳道的高度；越野/爬楼这种反复升降跨度轻松过 10 m，
    画出来是锯齿，层数一眼能数。
    图例与泳道必须用同一个判据，否则会出现「有图例没图」或反过来。
    """
    ev = [p.get("ele") for p in points if p.get("ele") is not None]
    if len(ev) < 8:
        return None
    lo, hi = min(ev), max(ev)
    if hi - lo < 12:
        return None
    return lo, hi


def chart_svg(points: list, w: int, h: int, theme: dict | None = None,
              km_axis: bool = True, show_pace: bool = True) -> str:
    """配速 + 心率双曲线。`show_pace=False` 时只画心率（+ 海拔）。

    爬楼课的「配速」是楼层折算距离除出来的，画上去等于把折算值当速度讲，
    所以那种课把配速泳道整条去掉，只留心率和海拔（海拔就是楼层累积）。
    """
    th = theme or theme_for(None)
    # 纵向刻度口径跟着运动走：跑步标配速，骑行/划船标时速
    if th["kind"] == "speed":
        vlab = lambda sec: (f"{kmh(sec):.1f}" if kmh(sec) else "—")
    else:
        vlab = pace_txt
    run = [p for p in points if p.get("t")]
    if len(run) < 8:
        return f'<div class="empty" style="width:{w}px;height:{h}px">无足够时序数据</div>'
    t0, t1 = run[0]["t"], run[-1]["t"]
    span = (t1 - t0) or 1
    # 配速用「一段距离 / 一段时间」算，而不是 1000/瞬时速度：
    # GPS 速度抖动会把瞬时配速放大成假的尖峰，滚动窗口能把它抹平。
    paces = ((_median_filter([1000 / p["spd"] if p.get("spd") else None for p in run], 3)
              if run[0].get("source") == "coros" else _median_filter(_pace_series(run, win=8), 3))
             if show_pace else [None] * len(run))
    # 心率平滑窗口跟着采样间隔走：1Hz / 十几秒一格的常规活动仍是 11 点；
    # 抽稀到 90 s/点的超长活动若还按 11 点，等于 17 分钟一个平均，起伏全抹平。
    _ts = [p["t"] for p in run]
    _gaps = sorted(b - a for a, b in zip(_ts, _ts[1:]) if b > a)
    _gap = _gaps[len(_gaps) // 2] if _gaps else 1.0
    _hw = 11 if _gap <= 20 else max(3, min(11, int(round(200.0 / _gap)) | 1))
    hrs = _smooth([p.get("hr") for p in run], _hw)
    # 海拔带：只在起伏够大时启用（判据与图例共用 ele_span）
    esp = ele_span(run)
    use_ele = esp is not None
    e_lo, e_hi = esp if esp else (0.0, 0.0)
    eles = [p.get("ele") for p in run]
    valid_p = [p for p in paces if p]
    if show_pace and not valid_p:
        label = "无速度数据" if th["kind"] == "speed" else "无配速数据"
        return f'<div class="empty" style="width:{w}px;height:{h}px">{label}</div>'
    # 纵向范围用 1.5×IQR 定界，不用 2%~98% 分位。
    # 分位会被「一段几分钟的慢速起跑」拉宽：11 km 那张曾把轴拉到 4'52"–7'49"，
    # 后面 50 分钟全挤在顶部 1/4，E 跑最该看的「后半程稳不稳」反而看不见。
    # 超出范围的点**不删也不夹**，走下面的 None 分支断开——原始数据一条不少，
    # 图上也能看出「这里有一段超出量程」。
    if not show_pace:
        valid_p = []
    sv = sorted(valid_p)
    if sv:
        q1 = sv[int(len(sv) * 0.25)]
        q3 = sv[int(len(sv) * 0.75)]
        iqr = max(1.0, q3 - q1)
        p_lo = max(sv[0], q1 - 1.5 * iqr)      # 最快
        p_hi = min(sv[-1], q3 + 1.5 * iqr)     # 最慢
        # IQR 很窄时会切掉太多点（曲线全是缺口），退回 5%–95% 兜底
        if sum(1 for v in sv if v < p_lo or v > p_hi) > len(sv) * 0.20:
            p_lo = sv[int(len(sv) * 0.05)]
            p_hi = sv[min(len(sv) - 1, int(len(sv) * 0.95))]
        # 量程上限不超过中位数的 2.2 倍。爬楼、室内这类含长时间停顿的活动，
        # p95 仍是几十分钟/km，轴一拉到那里，正常段就被压成一条直线。
        # 注意这仍然只是「可视范围」：超出的点断开，数据一个不删。
        _med = sv[len(sv) // 2]
        if _med > 0 and p_hi > _med * 2.2:
            p_hi = _med * 2.2
        if p_hi - p_lo < 20:
            mid = (p_hi + p_lo) / 2
            p_lo, p_hi = mid - 10, mid + 10
        pad = (p_hi - p_lo) * 0.10
        lo, hi = p_lo - pad, p_hi + pad      # lo=上边界(快) hi=下边界(慢)
    else:
        p_lo = p_hi = lo = hi = 0.0
    hr_valid = [v for v in hrs if v]
    if hr_valid:
        hs = sorted(hr_valid)
        hr_lo = hs[int(len(hs) * 0.02)] - 4
        hr_hi = hs[min(len(hs) - 1, int(len(hs) * 0.98))] + 4
        if hr_hi - hr_lo < 12:
            mid = (hr_hi + hr_lo) / 2
            hr_lo, hr_hi = mid - 6, mid + 6
    else:
        hr_lo, hr_hi = 0, 1

    top_pad, bot_pad = 8, 30
    plot_h = h - top_pad - bot_pad
    # 配速与心率两根刻度都放左侧：上泳道给配速、下泳道给心率，互不重叠，
    # 视线来回横跳的距离也短了一截。右侧只留一点出血量，曲线不贴卡片边。
    ax_l, ax_r = 62, 12
    x0 = ax_l
    pw = w - ax_l - ax_r
    # 上下泳道：上配速、下心率。叠在一张图里双轴会互相干扰，分开读更清楚。
    # 有海拔且起伏显著时再切出第三条窄带（40% / 24% / 26%），
    # 否则保持原来的两泳道比例——平路跑不该为一条直线让出高度。
    # 泳道之间按**像素**留 22px，不按比例：比例会随卡高缩水，有海拔那版
    # 0.38 / 0.42 只差 4%（约 8px），配速轴最下的刻度和心率轴最上的刻度
    # 直接糊在一起（爬楼那张的「49'57"」和「179」就是撞的）。
    band_gap = 30.0
    if not show_pace:
        # 只画心率（+ 海拔）：心率给大头，海拔是下带。没有配速就没有配速泳道。
        if use_ele:
            free = plot_h - band_gap
            h_h = free * 0.55
            e_h = free - h_h
            h_top = top_pad
            e_top = h_top + h_h + band_gap
            p_top = p_h = 0.0
        else:
            h_top, h_h = top_pad, plot_h
            e_top = e_h = p_top = p_h = 0.0
    elif use_ele:
        # 三条泳道：配速 / 心率 / 海拔。心率带最窄——它本来就只有两三档刻度，
        # 让出来的高度给海拔，锯齿的层数才数得清。
        free = plot_h - band_gap * 2
        p_h = free * 0.46
        h_h = free * 0.22
        e_h = free - p_h - h_h
        p_top = top_pad
        h_top = p_top + p_h + band_gap
        e_top = h_top + h_h + band_gap
    else:
        free = plot_h - band_gap
        p_h = free * 0.60
        h_h = free - p_h
        p_top = top_pad
        h_top = p_top + p_h + band_gap
        e_top = e_h = 0.0
    xs, ys, hy, ey = [], [], [], []
    for p, pc, hr, el in zip(run, paces, hrs, eles):
        x = x0 + (p["t"] - t0) / span * pw
        xs.append(x)
        # 配速数字越小越快，所以快在上、慢在下。超出分位范围的视为停顿，断开。
        if pc and lo <= pc <= hi:
            k = (pc - lo) / (hi - lo or 1)
            ys.append(p_top + k * p_h)
        else:
            ys.append(None)
        if hr:
            k = (hr_hi - hr) / (hr_hi - hr_lo or 1)
            hy.append(h_top + k * h_h)
        else:
            hy.append(None)
        if use_ele and el is not None:
            k = (e_hi - el) / ((e_hi - e_lo) or 1)
            ey.append(e_top + k * e_h)
        else:
            ey.append(None)

    seg_h = _path(xs, hy)
    # 关掉配速时连标签都不生成：空的 <path d=""> 留在 DOM 里既是垃圾，
    # 也会让「这张图有没有配速」变得不好判断。
    if show_pace:
        area_html = f'<path d="{_area(xs, ys, p_top + p_h)}" fill="url(#pfill)"/>'
        segp_html = (f'<path d="{_path(xs, ys)}" fill="none" stroke="{th["acc"]}" '
                     f'stroke-width="2.2" stroke-linejoin="round"/>')
    else:
        area_html = segp_html = ""
    seg_e = _path(xs, ey) if use_ele else ""
    area_e = _area(xs, ey, e_top + e_h) if use_ele else ""
    ticks = []
    # 爬楼这类「距离是楼层折算」的课不给公里刻度：4.69 km 不是真跑了 4.69 km，
    # 标上「1km/2km」等于把折算值当路程讲。调用方判定后传 km_axis=False。
    marks = _km_marks(run, t0, span) if km_axis else None
    if marks:
        grid = marks
    else:
        # 没有可信距离就退回时间轴，四分位
        grid = [(f, dur_txt(span * f, "0:00")) for f in (0, 0.25, 0.5, 0.75, 1.0)]
    for frac, lbl in grid:
        x = x0 + pw * frac
        anchor = ("start" if frac <= 0.02 else
                  "end" if frac >= 0.98 else "middle")
        ticks.append(f'<text x="{x:.0f}" y="{h - 6}" class="axis" '
                     f'text-anchor="{anchor}">{esc(lbl)}</text>')
        if 0.02 < frac < 0.98:
            ticks.append(f'<line x1="{x:.0f}" y1="{top_pad}" x2="{x:.0f}" y2="{top_pad + plot_h}" '
                         f'stroke="{LINE}" stroke-width="1" stroke-dasharray="3 5"/>')

    # 纵向刻度只标两端，中间留一条**不带字**的淡线做参照。
    # 三档时左侧会变成「4'52" / 6'21" / 7'49"」一列长文本，加上心率三档，
    # 六行小字挤在 62px 宽里，比没有刻度还难读。
    guides = []
    if show_pace:
        for pace in (p_lo, p_hi):
            y = p_top + (pace - lo) / (hi - lo or 1) * p_h
            guides.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" '
                          f'stroke="{LINE}" stroke-width="1" stroke-dasharray="2 6"/>')
            guides.append(f'<text x="{x0 - 12:.0f}" y="{y + 5:.1f}" class="axl" text-anchor="end" '
                          f'fill="{th["acc"]}">{vlab(pace)}</text>')
        _mid_pace = (p_lo + p_hi) / 2
        _my = p_top + (_mid_pace - lo) / (hi - lo or 1) * p_h
        guides.append(f'<line x1="{x0}" y1="{_my:.1f}" x2="{x0 + pw}" y2="{_my:.1f}" '
                      f'stroke="{LINE}" stroke-width="1" stroke-dasharray="2 6"/>')
    if hr_valid:
        for val in (hr_hi, hr_lo):
            y = h_top + (hr_hi - val) / (hr_hi - hr_lo or 1) * h_h
            guides.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" '
                          f'stroke="{LINE}" stroke-width="1" stroke-dasharray="2 6"/>')
            guides.append(f'<text x="{x0 - 12:.0f}" y="{y + 5:.1f}" class="axl" '
                          f'text-anchor="end" fill="{AXIS_HR}">{val:.0f}</text>')
    if use_ele:
        # 海拔只标最高/最低两档：这条带只有 50 px 高，三档刻度会跟心率挤在一起
        for val in (e_hi, e_lo):
            y = e_top + (e_hi - val) / ((e_hi - e_lo) or 1) * e_h
            guides.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" '
                          f'stroke="{LINE}" stroke-width="1" stroke-dasharray="2 6"/>')
            guides.append(f'<text x="{x0 - 12:.0f}" y="{y + 5:.1f}" class="axl" '
                          f'text-anchor="end" fill="{AXIS_ELE}">{val:.0f}m</text>')
    # 泳道分界：配速/心率之间一定有一条，有海拔时再加一条
    seps = ([h_top - 3] if show_pace else []) + ([e_top - 3] if use_ele else [])
    ele_layer = ""
    if use_ele:
        # 海拔带用中性灰蓝：不跟配速（主色）和心率（橙）抢眼，
        # 它的任务是「让锯齿和台阶形状可读」，不是当第三条主角线。
        ele_layer = (
            f'<path d="{area_e}" fill="{AXIS_ELE}" fill-opacity="0.13"/>'
            f'<path d="{seg_e}" fill="none" stroke="{AXIS_ELE}" stroke-width="1.6" '
            f'stroke-linejoin="round"/>')
    return f"""
<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="pfill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{th['acc']}" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="{th['acc']}" stop-opacity="0.02"/>
    </linearGradient>
    <clipPath id="plotclip"><rect x="{x0}" y="{top_pad}" width="{pw}" height="{plot_h + 1}"/></clipPath>
  </defs>
  {''.join(guides)}
  {''.join(ticks)}
  {''.join(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + pw}" y2="{y:.1f}" stroke="{LINE}" stroke-width="1"/>' for y in seps)}
  <g clip-path="url(#plotclip)">
  {area_html}
  {segp_html}
  <path d="{seg_h}" fill="none" stroke="#E8843A" stroke-width="1.9" stroke-linejoin="round"
        opacity="0.95"/>
  {ele_layer}
  </g>
</svg>"""


def _track_span_m(track: list) -> float:
    """轨迹包围盒的对角线长度（米）。0 表示没有可用轨迹。

    用来区分「楼里折返」和「山里往返」：两者都能切出爬升结构，
    但爬山的轨迹会横跨几公里，爬楼那张实测只有 878 m（含 GPS 漂移）。
    """
    if not track or len(track) < 8:
        return 0.0
    try:
        lats, lons = [], []
        for p in track:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                la, lo = p[0], p[1]
            else:
                la, lo = p.get("lat"), p.get("lon")
            if la and lo:
                lats.append(float(la))
                lons.append(float(lo))
        if len(lats) < 8:
            return 0.0
        dlat = (max(lats) - min(lats)) * 111320
        dlon = (max(lons) - min(lons)) * 111320 * math.cos(
            math.radians(sum(lats) / len(lats)))
        return math.hypot(dlat, dlon)
    except Exception:      # noqa: BLE001 - 轨迹坏了就当没有，不影响出图
        return 0.0


def _km_marks(run: list, t0: float, span: float) -> list[tuple[float, str]] | None:
    """x 轴刻度按公里给，而不是绝对时间。

    跑者读图时想的是「第 5 公里发生了什么」，不是「第 29 分钟」。
    距离缺失或不单调（跑步机、爬楼这种按楼层折算的）就返回 None，
    调用方退回时间刻度——不硬编一个假的公里数上去。
    """
    ds = [p.get("dist") for p in run]
    if len(ds) < 8 or any(d is None for d in ds):
        return None
    if any(b < a - 1 for a, b in zip(ds, ds[1:])):
        return None
    total = float(ds[-1])
    if total < 1000:
        return None
    km = total / 1000.0
    step = 50
    for cand in (1, 2, 5, 10, 20, 50):
        step = cand
        if km / cand <= 6:
            break
    out: list[tuple[float, str]] = []
    k = 0
    while k * step < km - 0.05:
        d = k * step * 1000.0
        idx = next((i for i, v in enumerate(ds) if v >= d), len(ds) - 1)
        t = run[idx].get("t")
        if not t:
            return None
        frac = (t - t0) / (span or 1)
        out.append((min(1.0, max(0.0, frac)), f"{k * step}km" if k else "0"))
        k += 1
    # 两个刻度落在同一点上（配速极慢时会出现）就没有意义
    if len(out) < 3 or len({round(f, 3) for f, _ in out}) != len(out):
        return None
    return out


def _path(xs: list, ys: list) -> str:
    parts, pen = [], False
    for x, y in zip(xs, ys):
        if y is None:
            pen = False
            continue
        parts.append(("L" if pen else "M") + f"{x:.1f},{y:.1f}")
        pen = True
    return " ".join(parts)


def _area(xs: list, ys: list, base: float) -> str:
    """按「连续段」分别填充，避免停顿处被连成一块假的面积。"""
    segs, cur = [], []
    for x, y in zip(xs, ys):
        if y is None:
            if len(cur) > 1:
                segs.append(cur)
            cur = []
        else:
            cur.append((x, y))
    if len(cur) > 1:
        segs.append(cur)
    parts = []
    for seg in segs:
        d = (f"M {seg[0][0]:.1f},{base:.1f} L "
             + " L ".join(f"{x:.1f},{y:.1f}" for x, y in seg)
             + f" L {seg[-1][0]:.1f},{base:.1f} Z")
        parts.append(d)
    return " ".join(parts)


# ------------------------------------------------------------------ 分区
def zone_times(raw: dict, prefix: str) -> list[float]:
    key = f"{prefix}TimeInZone_"
    return [num(raw.get(key + str(i))) or 0.0 for i in range(1, 6)]


def _zone_note(times: list[float], coros: bool = False) -> str:
    """一句分布结论。只陈述分布事实，不评价训练质量。

    「72% 在 Z3」还是数字，用户得自己判断好坏；「集中在 Z3（72%）· 阈值以上 0%」
    是可以直接读的结论。不写「练得不错」这类评价：那要看当天课表强度，
    而课表不一定有，猜错的定性比不写更糟。
    """
    total = sum(times) or 1
    pct = [t / total * 100 for t in times]
    order = sorted(range(len(pct)), key=lambda i: -pct[i])
    top = order[0]
    if pct[top] >= 45:
        head = f"集中在 Z{top + 1}（{pct[top]:.0f}%）"
    else:
        # 没有单档过半时，说占比最大的两档，别写「分布在 Z1–Z3」——
        # 下面明明有 Z4，一句话和明细互相矛盾。
        a, b = sorted(order[:2])
        head = f"Z{a + 1}+Z{b + 1} 合计 {pct[a] + pct[b]:.0f}%"
    # 阈值以上：佳明是 Z4+Z5，高驰六区的 Z5+Z6
    high = sum(pct[4:]) if coros else pct[3] + pct[4]
    tail = "阈值以上 0%" if high < 1 else f"阈值以上 {high:.0f}%"
    return f"{head} · {tail}"


def zone_block(times: list[float], title: str, unit_label: str = "", *,
               coros: bool = False, descriptions: list[str] | None = None) -> str:
    """心率分区条。

    `times` 是佳明 hrTimeInZone_1..5（或高驰自己的分区时长），`descriptions`
    缺省时从 hrzones 取佳明 Connect 的 Z1–Z5 名称。高驰是另一套六区口径，
    一律不显示中文副名，免得把佳明的名字贴到高驰数据上。
    """
    if not sum(times):
        return (f'<div class="zhead">{esc(title)}<span>{esc(unit_label)}</span></div>'
                f'<div class="zempty">本次未记录分区时长</div>')
    total = sum(times)
    from . import exporttheme as _ET
    from . import theme as _TH

    _zc = list(_ET.activity_accent(_TH.current()).get("zone") or ZONE_COLORS)
    colors = (["#778899"] + _zc) if coros else _zc
    names = [f"Z{i + 1}" for i in range(len(times))] if coros else ZONE_NAMES
    if coros:
        descriptions = ["恢复", "有氧耐力", "有氧动力", "阈值", "无氧耐力", "无氧动力"]
    else:
        src = descriptions if descriptions is not None else HRZ.zone_descriptions()
        descriptions = (list(src) + [""] * len(times))[:len(times)]
    bar = []
    for i, t in enumerate(times):
        pct = t / total * 100
        if pct < 0.4:
            continue
        bar.append(f'<i style="width:{pct:.2f}%;background:{colors[i]}"></i>')
    # 尾部连续为 0 的档合并成一行：Z4、Z5 都是 0:00 0% 时，两行只是把「没有」
    # 说了两遍，还占掉 60px。那 60px 用来写结论句更值。
    tail = 0
    for t in reversed(times):
        if t > 0:
            break
        tail += 1
    cut = len(times) - tail if tail >= 2 else len(times)
    rows = []
    for i, t in enumerate(times[:cut]):
        pct = t / total * 100
        rows.append(
            f'<div class="zrow">'
            f'<span class="zdot" style="background:{colors[i]}"></span>'
            f'<span class="zname">{names[i]}<em>{esc(descriptions[i])}</em></span>'
            f'<span class="zbar"><i style="width:{min(100, pct):.1f}%;background:{colors[i]}"></i></span>'
            f'<span class="zval">{dur_txt(t, "0:00")}</span>'
            f'<span class="zpct" style="color:{colors[i]}">{pct:.0f}%</span>'
            f'</div>')
    if cut < len(times):
        rows.append(
            f'<div class="zrow zmute">'
            f'<span class="zdot" style="background:{colors[cut]}"></span>'
            f'<span class="zname">Z{cut + 1}–Z{len(times)}</span>'
            f'<span class="zbar"></span>'
            f'<span class="zval">0:00</span>'
            f'<span class="zpct">0%</span>'
            f'</div>')
    # 本课重点：分区条回答「分布」，这一行回答「所以这课练的是什么」。
    # 高驰是六区口径，Z1–Z5 语义与佳明不同，不套这套三分法。
    foc = None if coros else FOC.of_times(times)
    ftxt, fcolor = "", ""
    if foc:
        ftxt = (f'本课重点 · {esc(foc["label"])}'
                f'<em>{esc(foc["range"])} · {foc["pct"] * 100:.0f}%</em>')
        fcolor = FOC.colors()[foc["key"]]
    return f"""
<div class="zblock{' zcoros' if coros else ''}">
  <div class="zhead">{esc(title)}<span>{esc(unit_label)}</span></div>
  <div class="zbar-stack">{''.join(bar)}</div>
  {f'<div class="zfoc"><i style="background:{fcolor}"></i>{ftxt}</div>' if ftxt else ''}
  <div class="znote">{esc(_zone_note(times, coros))}</div>
  {''.join(rows)}
</div>"""


def _runs(flags: list[bool], limit: int = 26) -> list[int]:
    """把连续的 True 合并成一段，返回每段中点的下标。

    逐个采样点点橙点的话，600 点里有 250 个被修正过，整条线都会被糊住；
    按「连续段」标一个点，读起来就是「这一段的数据翻转过」，清楚得多。
    """
    idx, i = [], 0
    while i < len(flags):
        if not flags[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(flags) and flags[j + 1]:
            j += 1
        idx.append((i + j) // 2)
        i = j + 1
    if len(idx) > limit:                     # 段太碎就均匀抽几个，别糊成一片
        step = len(idx) / limit
        idx = [idx[min(int(k * step), len(idx) - 1)] for k in range(limit)]
    return idx


def spark_svg(points: list, w: int, h: int, theme: dict | None = None,
              stair: bool = False) -> str:
    """走势小图：跑步看步频/步幅，其他运动看速度/心率。修正过的点单独标出来。

    `stair=True` 时第二条带换成心率：爬楼课的距离是楼层折算的，步幅（cm）
    跟着距离一起失真，但心率是真的。
    """
    th = theme or theme_for(None)
    if SP.family(th["key"]) == "bike":
        run = [p for p in points if p.get("pwr") is not None or p.get("cad") is not None]
        lack = "无踏频或功率时序"
    elif th["is_run"]:
        # 爬楼课平均速度只有 1.9 m/s 左右（8'39"/km），按 2.2 的门槛会把
        # 整段都滤掉，走势图变成「无步态时序」。这类课放宽到 0.8。
        floor = 0.8 if stair else 2.2
        run = [p for p in points
               if p.get("cad") and (p.get("source") == "coros"
                                    or (p.get("spd") or 0) >= floor)]
        lack = "无步态时序"
    else:
        # 骑行/划船/泳池外这些没有步频，速度门槛也放低（步走/慢骑都算在动）
        run = [p for p in points if (p.get("spd") or 0) > 0.5]
        lack = "无速度时序"
    if len(run) < 10:
        return f'<div class="empty" style="width:{w}px;height:{h}px">{lack}</div>'
    # 图筛完只剩一条窄带时，600 个 1Hz 采样挤在不到 500px 里，逐点画出来全是毛刺；
    # 先中值去跳变，再按样本量自适应滑动平均，留下的才是「走势」。
    win = max(5, min(23, len(run) // 26)) | 1
    cad = _smooth(_median_filter([p["cad"] for p in run], 5), win) if th["is_run"] else []
    st = _smooth(_median_filter([p.get("stride") for p in run], 5), win) if th["is_run"] else []
    spd = [round(p["spd"] * 3.6, 1) if p.get("spd") else None for p in run]
    hrs = _smooth([p.get("hr") for p in run], win)
    fixed = [bool(p.get("fixed")) for p in run]
    marks = set(_runs(fixed))
    lab_w = 46
    plot_w = w - lab_w - 74          # 右侧留出区间标签的位置

    def band(vals, top, height, color, label, unit, cid):
        ok = sorted(v for v in vals if v)
        if not ok:
            return ""
        # 上下各留 6% 余量：只有极少数跳变点会碰到边界，不必靠 clip 硬切，
        # 线也就不会贴着框走成一截直线。
        q_lo = ok[int(len(ok) * 0.01)]
        q_hi = ok[min(len(ok) - 1, int(len(ok) * 0.99))]
        edge = (q_hi - q_lo) * 0.06 or 1
        lo, hi = q_lo - edge, q_hi + edge
        rng = (hi - lo) or 1
        box_t, box_h = top + 3, height - 6      # 线宽与圆点也要留出来
        n = len(vals) - 1 or 1
        xs = [i / n * plot_w + lab_w for i in range(len(vals))]
        ys = [box_t + min(1.0, max(0.0, (hi - v) / rng)) * box_h if v else None
              for v in vals]
        path = _path(xs, ys)
        dots = "".join(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.2" fill="#FF7A59" opacity="0.9"/>'
            for i, (x, y) in enumerate(zip(xs, ys)) if i in marks and y)
        head = (f'<text x="0" y="{top + height / 2 + 4:.0f}" class="spklab">{label}</text>'
                f'<text x="{w}" y="{top + height / 2 + 4:.0f}" class="spkval" '
                f'text-anchor="end">{lo:.0f}–{hi:.0f}{unit}</text>')
        # 超出范围的极端值已被 clamp 在框内，clip 只作为兜底
        return head + (f'<g clip-path="url(#{cid})">'
                       f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2.2" '
                       f'stroke-linejoin="round" opacity="0.85"/>' + dots + '</g>')

    # 两行等高，上下各留 10px、中间隔 20px。高度不再写死比例，卡片给多少
    # 就按多少摊开——区间条删掉以后多出来的高度全给走势，曲线不必挤成窄带。
    pad_t, gap = 10, 20
    band_h = (h - pad_t * 2 - gap) / 2
    y1 = pad_t
    y2 = pad_t + band_h + gap
    b1 = band(cad, y1, band_h, th["acc"], "步频", "", "spk1")
    b2 = band(st, y2, band_h, "#E8C547", "步幅", "", "spk2")
    if stair:
        # 上带步频保留（爬楼时步频真、疲劳会掉），下带换心率替掉步幅
        b2 = band(hrs, y2, band_h, AXIS_HR, "心率", " bpm", "spk2")
    elif not th["is_run"]:
        b1 = band(spd, y1, band_h, th["acc"], "速度", " km/h", "spk1")
        b2 = band(hrs, y2, band_h, AXIS_HR, "心率", " bpm", "spk2")
    if SP.family(th["key"]) == "bike":
        b1 = band([p.get("pwr") for p in run], y1, band_h, th["acc"], "功率", " W", "spk1")
        b2 = band([p.get("cad") for p in run], y2, band_h, "#E8C547", "踏频", " rpm", "spk2")
    return f"""
<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <clipPath id="spk1"><rect x="0" y="{y1}" width="{w}" height="{band_h:.0f}"/></clipPath>
    <clipPath id="spk2"><rect x="0" y="{y2:.0f}" width="{w}" height="{band_h:.0f}"/></clipPath>
  </defs>
  {b1}{b2}
</svg>"""


# ------------------------------------------------------------------ 分圈
# 分圈表行数上限：一图流长图靠 App 离屏 WebView 按内容高度延展，高度上限
# 6000 CSS px，且 2× 超采样下太高的页面（203 圈的接力/超马，实测 8700+ px）
# 会超出 WebView 能画出的范围，后半截直接变空白（2027-01-01 用户报
# 「2027西电跑协元旦接力」后边的数据不显示了）。≤60 圈维持原口径一图一流
# 出全部圈（和佳明 1:1）；超过 60 圈按「每 k 圈合并」压到 ≤32 行，并在
# 副标题里写明合并粒度，绝不偷偷合并成看不懂的圈号。
LAP_ALL_ROWS = 60
LAP_GROUP_ROWS = 32


def group_laps(laps: list[dict], max_rows: int = 11) -> list[dict]:
    """圈数过多时按整数圈合并，避免 42km 的 42 行把版面撑爆。"""
    real = [l for l in laps if (l.get("pace_s") or 0) > 0]
    if len(real) <= max_rows:
        return real
    k = math.ceil(len(real) / max_rows)
    out = []
    for i in range(0, len(real), k):
        seg = real[i:i + k]
        dist = sum(l["dist_m"] for l in seg)
        dur = sum(l["dur_s"] for l in seg)
        def weighted(key):
            valid = [l for l in seg if l.get(key) is not None and l["dur_s"] > 0]
            return (sum(l[key] * l["dur_s"] for l in valid) /
                    sum(l["dur_s"] for l in valid)) if valid else None
        out.append({
            "idx": seg[0]["idx"] if len(seg) == 1 else f"{seg[0]['idx']}-{seg[-1]['idx']}",
            "dist_m": dist, "dur_s": dur,
            "pace_s": dur / (dist / 1000) if dist > 50 else None,
            "hr_avg": weighted("hr_avg"),
            "cad": weighted("cad"),
            "is_partial": False,
        })
    return out


# 自定义「按距离分圈」：分享弹窗选每 N 公里一段（0 = 跟随手表原始分圈）。
# 范围只管住离谱值（小于 0.5 km 已细过多数手表圈、大于 100 km 一段都切不出），
# 非法值当没传——宁可画原始分圈，也不画一张乱掉的表。
LAP_KM_MIN = 0.5
LAP_KM_MAX = 100.0


def _fmt_km(km: float) -> str:
    return f"{km:g}"


def _norm_lap_km(v) -> float:
    try:
        x = float(v or 0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(x) or x < LAP_KM_MIN or x > LAP_KM_MAX:
        return 0.0
    return x


def group_laps_by_km(laps: list[dict], km: float) -> list[dict] | None:
    """把佳明分圈按累计距离每 `km` 公里合成一段（最后零头单独一段）。

    只在「手表圈比目标距离细得多」时拼：自动 1 km 圈按 5 km 一段就是
    5 个手表圈求和，用时/距离/心率/步频都来自手表原值，配速 = 总用时 /
    总距离，和手表自己的圈对得上。手动计圈的粗圈拆不开、或拼出来的段长
    偏离目标超过 15%（圈粒度对不齐）→ 返回 None，让调用方换时序点或
    保持原始分圈，绝不硬画一张对不上的表。距离不够超过一段也不切。
    """
    real = [l for l in laps
            if (l.get("pace_s") or 0) > 0 and (l.get("dist_m") or 0) > 0
            and (l.get("dur_s") or 0) > 0]
    if len(real) < 2 or not km or km <= 0:
        return None
    target = km * 1000.0
    total = sum(l["dist_m"] for l in real)
    if total < target + 300:
        # 不到一段多一点：切出来只有「整段 + 一丁点零头」，不如原始圈有信息
        return None
    # 手表圈本身就约等于目标距离（手动按 5 km 计圈，或目标 1 km 对上自动圈）：
    # 每圈已经是现成的一段，只重编号，不必再拼/再拆
    _ok_all = all(abs(l["dist_m"] - target) <= target * 0.15 for l in real[:-1])
    _ok_last = (abs(real[-1]["dist_m"] - target) <= target * 0.15
                or real[-1]["dist_m"] < target)
    if _ok_all and _ok_last:
        return [{
            "idx": str(i + 1),
            "dist_m": l["dist_m"], "dur_s": l["dur_s"],
            "pace_s": l["pace_s"],
            "hr_avg": l.get("hr_avg"), "cad": l.get("cad"),
            "is_partial": bool(l["dist_m"] < target * 0.5),
        } for i, l in enumerate(real)]
    if max(l["dist_m"] for l in real) > target * 0.5:
        # 单圈比半段还长，拼不出目标边界
        return None
    groups: list[list[dict]] = []
    cur: list[dict] = []
    cur_d = 0.0
    for l in real:
        cur.append(l)
        cur_d += l["dist_m"]
        # 手表圈的落库距离有 ±几米误差（5×999.6 = 4998 不是 5000），
        # 按 98% 就算满一段，否则 5 km 会被多吃一圈变成「6.00 km」。
        if cur_d >= target * 0.98:
            groups.append(cur)
            cur, cur_d = [], 0.0
    if cur:
        groups.append(cur)
    if len(groups) < 2:
        return None
    # 除最后零头外，每段长度必须落在目标 ±15% 内：对不齐说明圈粒度太粗
    for g in groups[:-1]:
        gd = sum(l["dist_m"] for l in g)
        if abs(gd - target) > target * 0.15:
            return None
    out: list[dict] = []
    for i, g in enumerate(groups):
        dist = sum(l["dist_m"] for l in g)
        dur = sum(l["dur_s"] for l in g)
        def weighted(key):
            valid = [l for l in g if l.get(key) is not None and l["dur_s"] > 0]
            return (sum(l[key] * l["dur_s"] for l in valid) /
                    sum(l["dur_s"] for l in valid)) if valid else None
        last = i == len(groups) - 1
        out.append({
            "idx": str(i + 1),
            "dist_m": dist, "dur_s": dur,
            "pace_s": dur / (dist / 1000) if dist > 50 else None,
            "hr_avg": weighted("hr_avg"),
            "cad": weighted("cad"),
            # 最后零头不足半段才标残段（不参与最快/最慢，和佳明残圈同义）
            "is_partial": bool(last and dist < target * 0.5),
        })
    return out


def _laps_by_series(points: list[dict], km: float) -> list[dict] | None:
    """用时序点按累计距离每 `km` 公里切段（手表圈粒度对不齐目标时用）。

    点位入库前抽稀到约 600 个，但每点都带累计距离与时间，在目标里程处
    线性插值出穿越时间；段内配速 = 段用时 / 段距离。没有距离/时间、点太少、
    或采样间隔超过目标 1/4（边界时间插值误差大）→ None，宁可退回原始圈。
    """
    pts = [(float(p["dist"]), float(p["t"]), p) for p in points
           if p.get("dist") is not None and p.get("t") is not None]
    if len(pts) < 20 or not km or km <= 0:
        return None
    pts.sort(key=lambda x: x[0])
    d0 = pts[0][0]
    d1 = pts[-1][0]
    total = d1 - d0
    target = km * 1000.0
    if total < target + 300:
        return None
    gaps = [pts[i + 1][0] - pts[i][0] for i in range(len(pts) - 1)]
    if max(gaps) > target * 0.25:
        return None

    def _time_at(d: float) -> float:
        lo, hi = 0, len(pts) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if pts[mid][0] < d:
                lo = mid + 1
            else:
                hi = mid
        if lo == 0:
            return pts[0][1]
        da, ta, _ = pts[lo - 1]
        db, tb, _ = pts[lo]
        return tb if db <= da else ta + (tb - ta) * (d - da) / (db - da)

    # 末尾零头太短（<5% 段长）就并进最后一段：不单独出一行 0.0x km
    tail_min = max(100.0, target * 0.05)
    bounds = [d0]
    k = 1
    while d0 + k * target < d1 - tail_min:
        bounds.append(d0 + k * target)
        k += 1
    bounds.append(d1)
    if len(bounds) < 3:
        return None
    out: list[dict] = []
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        t_a, t_b = _time_at(a), _time_at(b)
        dist = b - a
        dur = max(0.0, t_b - t_a)
        seg = [p for (dd, _t, p) in pts if a <= dd <= b]
        hrs = [num(p.get("hr")) for p in seg if num(p.get("hr"))]
        cads = [num(p.get("cad")) for p in seg
                if num(p.get("cad")) and (num(p.get("spd")) or 0) >= 0.5]
        last = i == len(bounds) - 2
        out.append({
            "idx": str(i + 1),
            "dist_m": round(dist, 1), "dur_s": round(dur, 1),
            "pace_s": round(dur / (dist / 1000), 1) if dist > 50 else None,
            "hr_avg": round(sum(hrs) / len(hrs)) if hrs else None,
            "cad": round(sum(cads) / len(cads), 1) if cads else None,
            "is_partial": bool(last and dist < target * 0.5),
        })
    return out


def custom_laps(laps: list[dict], km, points: list[dict] | None = None
                ) -> tuple[list[dict] | None, float]:
    """按用户选的 km 重切分圈，返回 (段列表, 实际段长 km)。

    先拼手表圈（和手表口径一致），拼不齐（手动粗圈/非整公里目标）再退时序点。
    段数超过长图上限时按整数倍再合并（否则又会被 App 导出截断），实际段长
    如实返回，副标题里写明。切不出来返回 (None, 0.0)，调用方保持原始分圈。
    """
    km = _norm_lap_km(km)
    if not km:
        return None, 0.0
    rows = group_laps_by_km(laps, km) or _laps_by_series(points or [], km)
    if not rows or len(rows) < 2:
        return None, 0.0
    if len(rows) > LAP_ALL_ROWS:
        k = math.ceil(len(rows) / LAP_GROUP_ROWS)
        eff = km * k
        rows2 = group_laps_by_km(laps, eff) or _laps_by_series(points or [], eff)
        if not rows2:
            return None, 0.0
        rows, km = rows2, eff
    return rows, km


def lap_rows(laps: list[dict], theme: dict | None = None,
             egg: dict | None = None, even: dict | None = None,
             unit: str = "圈") -> str:
    """分圈表。`egg` 命中换彩虹，`even` 命中换白紫星（判定见 easteregg.py）。

    **不再合并圈**：10 圈以内一屏排得下，更多就向下堆叠（2026-12-01 用户要求）。
    合并的代价是「圈号变成 3-4」、配速和心率被加权平均，看起来像分圈错了；
    宁可让图变长一点，也要和佳明 App 的圈一一对应。
    """
    th = theme or theme_for(None)
    real = [l for l in laps if (l.get("pace_s") or 0) > 0]
    if not real:
        return '<div class="empty">无分圈数据</div>'
    paces = [l["pace_s"] for l in real]
    fast, slow = min(paces), max(paces)
    # 最快/最慢只在**完整圈**里评：最后一段常是 1.1 km 的零头，距离短配速天然快，
    # 标成「最快段」会误导（11 km 那张的最后 1.1 km 就是 4'57"）。
    full = [l for l in real if not l.get("is_partial")]
    f_idx = s_idx = None
    if len(full) >= 3:
        f_idx = min(full, key=lambda x: x["pace_s"])
        s_idx = max(full, key=lambda x: x["pace_s"])
    total_dist = sum(l["dist_m"] for l in real)
    avg = sum(l["dur_s"] for l in real) * 1000 / total_dist if total_dist else None
    # 视觉量程要有**下限**：6 个 2 km 分段都在 5'22"~5'23" 时真实跨度只有 1 秒，
    # 按 1 秒归一化就会把「差 1 秒」画成「差一倍」——柱子从 22% 跳到 100%，
    # 用户看到的就是「配速明明差不多，柱子却长短不一」（2026-12-01 报的）。
    # 取 3%（或 8 秒）作量程地板：1 秒的差异只剩一点点，柱子自然接近；
    # 真有间歇（差 60 秒）时仍然拉满，对比照样看得出来。
    span = max((slow - fast), max(8.0, fast * 0.03))
    # 名义圈长：Garmin 自动计圈按 2.00 km 切，实际落库是 1999.4 / 2001.2 这种，
    # 直接 %.2f 就会在表里出现「1.99 / 2.00」交替，看着像分圈错乱（用户报的）。
    # 与名义值差 2% 以内就按名义值显示——数字更可信，配速仍用真实距离算。
    _fd = sorted(l["dist_m"] for l in full if l.get("dist_m"))
    nominal = _fd[len(_fd) // 2] if _fd else 0.0
    out = []
    for i, l in enumerate(real):
        k = min(1.0, max(0.0, (l["pace_s"] - fast) / span))   # 0=最快 1=最慢
        # 快 = 短条 + 冷色；慢 = 长条 + 暖色
        # 量程地板之后柱子不会再有 22% 那么空：给一个 40 的起点，
        # 全表接近时是一排等长的「水平条」，而不是一片空槽。
        width = 40 + k * 60
        # 彩蛋：不再按快慢配色，按「第几圈」沿色带走，越到后段越偏紫蓝。
        # 判定用的是原始圈（group_laps 合并过的行不再重判），所以超过 10 圈的
        # 活动合并成几行后，彩虹依然落在同一张表里。
        if even:
            _lp = _ET.activity_accent(_TH.current()).get("lap")
            color = (f"linear-gradient(90deg,{_lp[0]},{_lp[1]})" if _lp
                     else EG.even_bg(i, len(real)))
        elif egg:
            _lp2 = _ET.activity_accent(_TH.current()).get("lap")
            color = (f"linear-gradient(90deg,{_lp2[0]},{_lp2[1]})" if _lp2
                     else EG.rainbow_bg(i, len(real)))
        else:
            _lap = _ET.activity_accent(_TH.current()).get("lap") or ("#4FD6A6", "#E8843A")
            color = _mix(_lap[0], _lap[1], k)
        _dm = l["dist_m"]
        if nominal and not l.get("is_partial") and abs(_dm - nominal) <= nominal * 0.02:
            _dm = nominal
        dist = f"{_dm / 1000:.2f}"
        cad = f"{l['cad']:.0f}" if l.get("cad") else "—"
        hr = f"{l['hr_avg']:.0f}" if l.get("hr_avg") else "—"
        main = (f"{kmh(l['pace_s']):.1f}" if th["kind"] == "speed"
                else pace_txt(l["pace_s"]))
        row_cls = "lrow"
        if len(real) > 10:
            row_cls += " tight"
        if l.get("is_partial"):
            row_cls += " partial"
        # 只加行底色和圈号颜色，**不动任何列宽**：改宽度会让整张表错位
        elif l is f_idx:
            row_cls += " fast"
        elif l is s_idx:
            row_cls += " slow"
        out.append(
            f'<div class="{row_cls}">'
            f'<span class="lid">{l["idx"]}</span>'
            f'<span class="ldist">{dist} km</span>'
            f'<span class="lbar"><i style="width:{width:.1f}%;background:{color}"></i></span>'
            f'<span class="lpace">{main}</span>'
            f'<span class="lhr">{hr}</span>'
            f'<span class="lcad">{cad}</span>'
            f'</div>')
    if th["kind"] == "speed":
        head = ('<div class="lhead"><span class="lid">段</span><span class="ldist">距离</span>'
                '<span class="lbar"></span><span class="lpace">速度</span>'
                '<span class="lhr">心率</span><span class="lcad">踏频</span></div>')
        note = (f'平均 {kmh(avg):.1f}｜最快 {kmh(fast):.1f}｜最慢 {kmh(slow):.1f} km/h')
    else:
        head = (f'<div class="lhead"><span class="lid">{unit}</span><span class="ldist">距离</span>'
                '<span class="lbar"></span><span class="lpace">配速</span>'
                '<span class="lhr">心率</span><span class="lcad">步频</span></div>')
        # 底部文字必须和行内标记同一口径：否则「最快 4'57"」会指向那行
        # 被淡化、也没标记的零头段，自相矛盾。用「段」不用「圈」——
        # 圈数超过 10 会按整数圈合并，合并后的一行未必是整圈。
        _f = min(l["pace_s"] for l in full) if full else fast
        _s2 = max(l["pace_s"] for l in full) if full else slow
        note = (f'平均 {pace_txt(avg)} · 最快段 {pace_txt(_f)} · '
                f'最慢段 {pace_txt(_s2)}')
    return head + ''.join(out) + f'<div class="lnote">{note}</div>'


# 强度带的配色，按「快 → 慢」取；恢复档单独一色（比慢档更灰）。
BAND_COLORS = ("#5CE1D0", "#5FA8E0", "#E8B44A", "#C4753F")
REST_COLOR = "#3C4956"
# 柱下逐组标注（配速/时间/距离）最多支持多少组：1080 宽下每组约 60px，
# 再多三行数字就挤不下，退化为纯结构条 + 逐档汇总。
MAX_LABEL_COLS = 16

# 爬楼降级解析：拿不到佳明的按组分圈时，用序列高程自己切往复。
# 阈值取「一趟 12 层约 40 m」的一半，既不会被气压噪声触发，也不会漏掉
# 只爬了 6 层的短趟。
STAIR_MIN_GAIN_M = 15.0
STAIR_MIN_SETS = 3
STAIR_SMOOTH = 5


def _stair_series_iv(detail: dict) -> dict | None:
    """佳明还没补按组分圈时，用 `series.points` 的高程自己切「上楼—下楼」。

    为什么需要这一条
    ----------------
    佳明对爬楼课是**事后**补分圈的：刚跑完只给 1 km 自动圈，过一阵才换成
    上/下楼的短圈。补的时候如果续签被拒（403 /userprofile-service/socialProfile），
    这节课就永远停在自动圈，卡片只能写「自动圈 9 个 · 佳明待补全」——
    用户看到的是自己的分组「丢了」。

    其实逐点高程一直有：12 层一趟约 40 m，往复结构在 ele 序列里一眼可辨。
    实测四条历史课（12层×2 / ×3 / 楼梯4趟），这里切出的每组爬升 45–49 m，
    与佳明事后补全的 43–48 m 吻合，组数也对得上。

    只在「名字像爬楼 + 分圈还是自动圈」时才调用，避免把普通起伏当间歇。
    """
    pts = [p for p in ((detail.get("series") or {}).get("points") or [])
           if p.get("t") is not None and p.get("ele") is not None]
    if len(pts) < 40:
        return None
    t = [float(p["t"]) for p in pts]
    n = len(pts)
    w = STAIR_SMOOTH
    ele: list[float] = []
    for i in range(n):
        a, b = max(0, i - w), min(n, i + w + 1)
        ele.append(sum(float(pts[j]["ele"]) for j in range(a, b)) / (b - a))

    # 局部极值（窗口内最高/最低），再合并相邻同类点
    ext: list[tuple[int, float, bool]] = []      # (idx, ele, 是否峰)
    for i in range(2, n - 2):
        a, b = max(0, i - w), min(n, i + w + 1)
        seg = ele[a:b]
        if ele[i] >= max(seg) and ele[i] > min(seg):
            ext.append((i, ele[i], True))
        elif ele[i] <= min(seg) and ele[i] < max(seg):
            ext.append((i, ele[i], False))
    merged: list[tuple[int, float, bool]] = []
    for i, v, peak in ext:
        if merged and merged[-1][2] == peak:
            if (peak and v >= merged[-1][1]) or (not peak and v <= merged[-1][1]):
                merged[-1] = (i, v, peak)
        else:
            merged.append((i, v, peak))

    # 折成段，丢掉幅度不足的；丢完可能连续同类，再合并一次保证「上-下」交替
    raw: list[dict] = []
    for (i0, v0, _), (i1, v1, _) in zip(merged, merged[1:]):
        if abs(v1 - v0) < STAIR_MIN_GAIN_M:
            continue
        dur = t[i1] - t[i0]
        if dur < 10:
            continue
        raw.append({"i0": i0, "i1": i1, "up": v1 > v0,
                    "gain": abs(v1 - v0), "dur": dur})
    segs: list[dict] = []
    for s in raw:
        if segs and segs[-1]["up"] == s["up"]:
            if s["gain"] > segs[-1]["gain"]:
                segs[-1] = s
        else:
            segs.append(s)
    ups = [s for s in segs if s["up"]]
    if len(ups) < STAIR_MIN_SETS:
        return None
    # 每趟高度要稳：爬楼是同一段楼梯来回，组间差太大说明是山路起伏
    gs = sorted(s["gain"] for s in ups)
    med = gs[len(gs) // 2]
    if med < 20 or (gs[-1] - gs[0]) > max(12.0, med * 0.55):
        return None

    def _mk(s: dict, up: bool) -> dict:
        d0 = float(pts[s["i0"]].get("dist") or 0)
        d1 = float(pts[s["i1"]].get("dist") or 0)
        hrs = [float(pts[j].get("hr") or 0) for j in range(s["i0"], s["i1"] + 1)
               if pts[j].get("hr")]
        return {
            "t0": t[s["i0"]],
            "dist_m": max(0.0, d1 - d0),
            "dur_s": s["dur"],
            "spd": max(0.05, max(0.0, d1 - d0) / max(1.0, s["dur"])),
            "ele_gain": s["gain"] if up else 0.0,
            "hr_avg": round(sum(hrs) / len(hrs)) if hrs else None,
            "cad": None,
            "gain_raw": s["gain"],
            "rest": not up,
        }

    order = [_mk(s, s["up"]) for s in segs]
    work = [o for o in order if not o["rest"]]
    rest = [o for o in order if o["rest"]]
    if not rest:
        return None

    def _band(label: str, picked: list[dict], is_rest: bool) -> dict:
        dist = sum(o["dist_m"] for o in picked)
        dur = sum(o["dur_s"] for o in picked)
        hrs = [o["hr_avg"] for o in picked if o.get("hr_avg")]
        return {
            "label": label, "name": label, "sets": len(picked),
            "dist_m": round(dist, 1), "dur_s": round(dur, 1),
            "spd": dist / dur if dur else 0.0,
            "pace_s": round(dur / (dist / 1000)) if dist > 50 else None,
            "recover_s": round(dur / max(1, len(picked))),
            "rest": is_rest, "jog": False,
            "hr_avg": round(sum(hrs) / len(hrs)) if hrs else None,
            "cad": None,
            "gain_m": round(sum(o["ele_gain"] for o in picked), 1),
            "segs": picked,
        }

    return {
        "source": "series:stairs",
        "mode": "stair-series",
        "sets": len(work),
        "ratio": 1.0,
        "slow_share": 0.0,
        "forced": True,
        "bands": [_band("爬升", work, False), _band("恢复", rest, True)],
        "order": order,
    }



def _reps_of(order: list[dict]) -> list[dict]:
    """把时序段折成「组」：一跑 + 紧随其后的恢复算一组（无恢复时一段一组）。

    结构条要给每根柱标注配速/时间/距离，柱子必须是「组」而不是「段」——
    15×400 m 是 30 段（快+休息各 15），按段标注会挤成 32px 一列、数字全被截。
    """
    reps: list[dict] = []
    for o in order:
        if o.get("rest"):
            if reps and reps[-1].get("rest") is None:
                reps[-1]["rest"] = o
            elif reps:
                r = reps[-1]["rest"]
                r["dur_s"] = (r.get("dur_s") or 0) + (o.get("dur_s") or 0)
                r["dist_m"] = (r.get("dist_m") or 0) + (o.get("dist_m") or 0)
            else:
                reps.append({"seg": None, "rest": o})
        else:
            reps.append({"seg": o, "rest": None})
    return reps


def interval_bands(iv: dict, theme: dict | None = None,
                   egg: dict | None = None, climb: bool | None = None) -> str:
    """间歇版式（2~4 档通用）：上结构条，下逐档汇总。

    为什么统一成这一种
    ------------------
    「快慢双栏」只是 N=2 的特例，而真实训练里三段课（400 快 + 200 中 +
    200 慢）、金字塔、变速跑都常见，中段塞进哪一栏都是错的。这里统一按
    **时间顺序**画柱，柱数 = 组数：柱高表示相对速度、颜色表示强度档，
    组间恢复是贴底的细灰条。两段课因此也走这一版式，只是只有两档颜色。

    每根柱下面标三行（配速 / 时间 / 距离）——跑者复盘时看的就是这三个数。
    组数太多（>16）时空间不够逐组标注，退化为纯结构条 + 逐档汇总。
    """
    th = theme or theme_for(None)
    speed = th["kind"] == "speed"
    bands = iv.get("bands") or []
    order = iv.get("order") or []
    reps = _reps_of(order)
    # 爬楼/楼梯机：配速和距离全是 GPS 虚数（上行的位移被下行抵消），
    # 这张卡改看「爬升 / 时长 / 心率」。不切的话会显示 17'34"/km 这种
    # 根本不存在的配速，柱高也没有意义。
    if climb is None:
        climb = any((b.get("name") == "爬升") for b in bands)

    def main(pace: float | None) -> str:
        if not pace:
            return "—"
        return f"{kmh(pace):.1f}" if speed else pace_txt(pace)

    def dist_txt(m: float | None) -> str:
        m = m or 0
        return f"{m / 1000:.2f} km" if m >= 1000 else f"{m:.0f} m"

    spds = [r["seg"]["spd"] for r in reps
            if r.get("seg") and not r["seg"].get("rest")]
    hi = max(spds) if spds else 0.0

    def bar_h(spd: float) -> float:
        # 高 = 快，但**不再按本课最快/最慢拉伸到满量程**：以前 min-max 归一，
        # 3'51" 与 3'53" 只差 0.9% 速度，却被画成 100% 对 26%（4 倍柱高），
        # 大小一样的组看着高低乱七八糟（2026-12-22 截图反馈）。改成固定量程：
        # 最快 = 100%，每慢 12% 速度降一段、最多降到 26% 地板；近似同配速的组
        # 柱高就几乎一样，真有强度差（快/慢组差 10%+）才会明显变矮。
        if hi <= 0:
            return 63.0
        k = max(0.0, 1.0 - (hi - spd) / (hi * 0.12))
        return 26 + k * 74           # 26%~100%，快的柱更高

    # 爬升模式下柱高按单组爬升量算
    gains = [(r["seg"].get("ele_gain") or 0) for r in reps if r.get("seg")]
    g_max = max(gains) if gains else 0.0

    def gain_h(g: float) -> float:
        return 40 + (g / g_max) * 60 if g_max > 0 else 60

    labeled = 1 < len(reps) <= MAX_LABEL_COLS
    if labeled:
        cols: list[str] = []
        # 彩蛋按「第几组强度」沿色带走，恢复柱和空格不计入序号
        work_total = len([r for r in reps if r.get("seg")])
        wi = 0
        for r in reps:
            seg, rest = r.get("seg"), r.get("rest")
            if seg:
                color = (EG.rainbow_bg(wi, work_total) if egg else
                         BAND_COLORS[min(seg.get("band") or 0,
                                         len(BAND_COLORS) - 1)])
                wi += 1
                h = gain_h(seg.get("ele_gain") or 0) if climb else bar_h(seg["spd"])
                body = (f'<i class="ivbar" style="height:{h:.0f}%;'
                        f'background:{color}"></i>')
                if climb:
                    lab = (f'<b>+{seg.get("ele_gain") or 0:.0f} m</b>'
                           f'<span>{dur_txt(seg.get("dur_s"))}</span>'
                           f'<em>HR {seg.get("hr_avg") or 0:.0f}</em>')
                else:
                    lab = (f'<b>{main(seg.get("pace_s"))}</b>'
                           f'<span>{dur_txt(seg.get("dur_s"))}</span>'
                           f'<em>{dist_txt(seg.get("dist_m"))}</em>')
            else:
                body, lab = "", ('<b>—</b><span>—</span><em>—</em>')
            if rest:
                body += '<i class="ivrest"></i>'
            cols.append(f'<div class="ivc"><div class="ivcb">{body}</div>'
                        f'<div class="ivcl">{lab}</div></div>')
        strip_html = f'<div class="ivcols">{"".join(cols)}</div>'
    else:
        # 组数太多：按段的时长控制柱宽，只给结构形状，不逐组标注
        bars: list[str] = []
        work_total = len([o for o in order if not o.get("rest")])
        wi = 0
        for o in order:
            width = max(6.0, min(60.0, (o.get("dur_s") or 0) / 3.0))
            if o.get("rest"):
                bars.append(f'<i class="ivsb rest" style="flex:{width:.0f} 0 0;'
                            f'height:12%"></i>')
                continue
            color = (EG.rainbow_bg(wi, work_total) if egg else
                     BAND_COLORS[min(o.get("band") or 0, len(BAND_COLORS) - 1)])
            wi += 1
            bars.append(f'<i class="ivsb" style="flex:{width:.0f} 0 0;'
                        f'height:{bar_h(o["spd"]):.0f}%;background:{color}"></i>')
        strip_html = f'<div class="ivstrip">{"".join(bars)}</div>'

    rows: list[str] = []
    work_bands = len([b for b in bands if not b.get("rest")])
    bi = 0
    for i, b in enumerate(bands):
        if b.get("rest"):
            color = REST_COLOR
        elif egg:
            color = EG.rainbow_hex(bi, work_bands)
            bi += 1
        else:
            color = BAND_COLORS[min(i, len(BAND_COLORS) - 1)]
        if b.get("rest"):
            # 爬楼课的「恢复」是下楼：它不是慢跑，给配速（8'01"/km）会被读成
            # 「我下楼怎么这么慢」。只报每组恢复多久。
            if climb:
                val, val_lab = dur_txt(b.get("recover_s")), "平均恢复"
            # 站桩恢复没有「配速」可言，给平均恢复时长；慢跑恢复给配速
            elif b.get("jog"):
                val, val_lab = main(b.get("pace_s")), "恢复配速"
            else:
                val, val_lab = dur_txt(b.get("recover_s")), "平均恢复"
        else:
            if climb and b.get("gain_m") is not None:
                val = f'+{b["gain_m"]:.0f} m'
                val_lab = "累计爬升"
            else:
                val = main(b.get("pace_s"))
                val_lab = "平均速度" if speed else "平均配速"
        hr = f'{b["hr_avg"]:.0f}' if b.get("hr_avg") else "—"
        if climb and not b.get("rest"):
            # 爬升组的「组距」是 GPS 虚数，改说每组爬升多少
            per_txt = (f'{b["sets"]} 组 · 每组 '
                       f'+{(b.get("gain_m") or 0) / max(1, b["sets"]):.0f} m')
        else:
            per = (b["dist_m"] / max(1, b["sets"])) if b.get("dist_m") else 0
            per_txt = f'{b["sets"]} 组 · {per:.0f} m'
        rows.append(
            '<div class="ivbr">'
            f'<i style="background:{color}"></i>'
            f'<b>{b["label"]}</b>'
            f'<span>{per_txt}</span>'
            f'<em>{val}<u>{val_lab}</u></em>'
            f'<em>{hr}<u>心率</u></em>'
            '</div>')
    # 彩蛋只加 data 属性、不改 class：老断言里 `class="ivband"` 是版式契约，
    # 换成 "ivband egg" 会让「间歇版式是否生效」的检查全部失效。
    egg_attr = ' data-egg="1"' if egg else ''
    return (f'<div class="ivband"{egg_attr}>'
            f'{strip_html}'
            f'<div class="ivbrows">{"".join(rows)}</div>'
            '</div>')


def _mix(c1: str, c2: str, k: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a[i] + (b[i] - a[i]) * k):02x}" for i in range(3))


# ------------------------------------------------------------------ 地形
def terrain_card(row: dict, detail: dict, theme: dict) -> str:
    """越野特征 + 每 5 km 衰减。两件事共用一条卡，平路长距离只出衰减那一半。"""
    from kernel import terrain as T

    info = T.summary(row, detail)
    if not info:
        return ""
    km = (num(row.get("distance_m")) or 0) / 1000.0
    trail = T.trail_like(row)
    # 越野不做「衰减」：上下坡交替时 GAP 修正太粗，算出来常常是负的
    # （下坡段拉快），叫「衰减」只会误导。越野看地形三项就够。
    dec = info.get("decay") if (km >= 10 and not trail) else None
    # 衰减超过 ±60% 基本都是「停了很久」而不是掉速，宁可空着也不给个吓人的数
    if dec and abs(dec["pct"]) > 60:
        dec = None
    if not trail and not dec:
        return ""

    cells = []
    if trail:
        cells.append((f"{info['gain_km']:.0f}", "每公里爬升 m"))
        cells.append((f"{info['descent']:.0f}" if info.get("descent") else "—",
                      "累计下降 m"))
        cells.append((f"{info['high']:.0f}" if info.get("high") is not None else "—",
                      "最高点 m"))
    grid = ("<div class=\"g\">" + "".join(
        f'<div class="t"><b>{esc(v)}</b><span>{esc(k)}</span></div>'
        for v, k in cells) + "</div>") if cells else ""

    bars = ""
    note = ""
    if dec:
        bl = [b for b in (info.get("blocks") or []) if b.get("gap")]
        if bl:
            gaps = [b["gap"] for b in bl]
            lo, hi = min(gaps), max(gaps)
            span = (hi - lo) or 1.0
            items = "".join(
                f'<i class="{"out" if b.get("outlier") else ""}" '
                f'style="height:{18 + (hi - b["gap"]) / span * 66:.0f}%"></i>'
                for b in bl)
            bars = f'<div class="decb">{items}</div>'
            note = (f'第 1 块 {pace_txt(dec["first"])} → 第 {dec["n"]} 块 '
                    f'{pace_txt(dec["last"])}')
    head = "越野特征" if trail else "后半程"
    sub = (f'每 5 km {dec["per_block"]:+.1f}%' if dec
           else ("GAP 已按爬升修正" if trail else ""))
    return (f'<div class="card terr"><div class="ctitle">{esc(head)}'
            f'<span>{esc(sub)}</span></div>{grid}{bars}'
            + (f'<div class="dnote">{esc(note)}</div>' if note else "")
            + '</div>')


# ------------------------------------------------------------------ 组装
def build_html(row: dict, detail: dict, photo: str | None = None,
               basemap: dict | None = None, title: str | None = None,
               privacy: str = PV.MODE_NONE, laps_pending: bool = False,
               laps_login: bool = False, lap_km: float = 0.0) -> str:
    """组装活动图 HTML。`privacy` 是分享脱敏档位，默认原图，绝不改旧调用方行为。

    `laps_pending` 只影响分圈卡的副标题（「自动圈 N 圈 · 待佳明补全」）：
    佳明对按组切的课是事后补分圈的，刚跑完那一刻只有 1 km 自动圈。
    不传时行为与以前完全一致。

    `lap_km` 是分享弹窗选的「每 N 公里分圈」：只重画分圈表（不影响总距离/配速/
    轨迹），0 = 跟随手表原始分圈；切不出来（粗圈/距离不够）时保持原样。
    """
    mode = PV.normalize(privacy)
    _lap_km_in = _norm_lap_km(lap_km)
    row = SP.merged_row(row, detail)
    # 只有 arknights 皮肤下，跑步类才走设计稿模板；其他皮肤保持各自的导出图，
    # 这也是皮肤页那句「只影响界面；导出图片配色不变」的另一半：
    # 选了什么皮肤，导出图就是什么语言。
    from . import arknights_card as _AKC
    from . import theme as _THx
    if _THx.current() == "arknights" and _AKC.can_handle(row):
        return _AKC.build(row, detail, photo, basemap=basemap, privacy=mode,
                          lap_km=_lap_km_in)
    source_label = "COROS 高驰" if detail.get("source") == "coros" else "Garmin"
    raw = row.get("raw")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    raw = raw or {}
    s = detail.get("summary") or {}
    w = detail.get("weather") or {}
    laps = detail.get("laps") or []
    raw_laps = laps
    points = ((detail.get("series") or {}).get("points")) or []
    # 自定义按距离分圈：只在能真的切出目标段时替换显示用的 laps，
    # 原始圈留给彩蛋判定/间歇识别（「每公里」口径的规则不能拿 5 km 段去套）。
    lap_km_req = _lap_km_in
    lap_custom = 0.0
    if _lap_km_in:
        _cl, _ck = custom_laps(raw_laps, _lap_km_in, points)
        if _cl:
            laps, lap_custom = _cl, _ck
    # 图例跟着泳道走：没有海拔带就别挂「海拔」两个字
    ele_lg = '　<em class="lg ele"></em>海拔' if ele_span(points) else ""
    # 脱敏在组装 HTML 之前做完：底图（含真实坐标）和照片（可能带位置）也一律不叠。
    # 出完 PNG 再打码是没用的——原始折线仍会留在 output/*.html 里。
    track, mask_info = PV.mask_track(_detail_track(detail), mode)
    if mode != PV.MODE_NONE:
        # trim 只是裁掉首尾，底图由调用方按**裁剪后**的轨迹取景，起终点不会入图；
        # hide 档完全隐藏轨迹，底图必须一起清掉。
        if mode == PV.MODE_HIDE:
            basemap = None
        photo = None

    dist_km = (num(row.get("distance_m")) or 0) / 1000
    dur = num(row.get("duration_s")) or 0
    from .sports import pace_seconds
    pace = pace_seconds(row)
    th = theme_for(row.get("type"))
    # hide 档连精确起跑时刻也去掉：固定作息 + 日期同样能缩小常跑地点范围
    start = "" if mode == PV.MODE_HIDE else (row.get("start_ts") or "")[11:16]
    date_txt = (row.get("date") or "")
    wd = ""
    try:
        wd = "周" + "一二三四五六日"[dt.date.fromisoformat(date_txt).weekday()]
    except Exception:
        pass
    is_coros = detail.get("source") == "coros"
    hr_z = ([z["seconds"] for z in detail.get("hr_zones") or []]
            if is_coros else zone_times(raw, "hr"))
    drift = s.get("drift") or {}

    weather_txt = ""
    if w:
        bits = []
        if w.get("temp_c") is not None:
            bits.append(f"{w['temp_c']:.0f}℃")
        if w.get("humidity") is not None:
            bits.append(f"湿度 {w['humidity']:g}%")
        if w.get("text"):
            bits.append(WEATHER_CN.get(str(w["text"]), str(w["text"])))
        if w.get("wind_dir"):
            key = str(w["wind_dir"]).upper()
            name = WIND_CN.get(key, f"{key} 风")
            spd = num(w.get("wind_speed"))
            bits.append(f"{name} {spd:.0f} km/h" if spd is not None else name)
        elif num(w.get("wind_speed")) is not None:
            bits.append(f"风速 {num(w['wind_speed']):.0f} km/h")
        weather_txt = " · ".join(bits)

    te_a = f'{num(row["aerobic_te"]):.1f}' if num(row.get("aerobic_te")) is not None else "—"
    te_n = f'{num(row["anaerobic_te"]):.1f}' if num(row.get("anaerobic_te")) is not None else "—"
    # 负荷参照：孤立一个「91」看不出高低，补上近 7 天累计和占比
    _ref = _recent_load(row)
    ldref = ""
    if _ref and _ref[1] >= 2:
        _tot, _n, _mine = _ref
        _share = _mine / _tot * 100 if _tot else 0
        ldref = f'近 7 天 {_tot:.0f} / {_n} 次 · 本次 {_share:.0f}%'
    elif _ref:
        ldref = "近 7 天只有这一次"
    # TE 对多数人是个陌生缩写，给个极简对照
    te_hint = "TE≥3 算练到" if (te_a != "—" or te_n != "—") else ""
    # 说明区只留「近 7 天」这一行；TE 释义挪到卡标题右侧（那里本来就是注释位），
    # 三样东西挤在 412px 宽的内容区里必然贴边。
    ldnote = ldref
    # 佳明在活动列表 raw 里带这两个字段；高驰的跑步动态在明细 summary 里，
    # 由 coros_activity.dynamics() 归一成 ms / cm 后放在 gct_ms、vo_cm。
    gct = (num(s.get("gct_ms")) if is_coros else
           num(raw.get("avgGroundContactTime")) or num(s.get("gct_ms")))
    vo = (num(s.get("vo_cm")) if is_coros else
          num(raw.get("avgVerticalOscillation")) or num(s.get("vo_cm")))
    n_real = len([l for l in laps if (l.get("pace_s") or 0) > 0])
    _lk = 0   # 分圈合并粒度（仅超过 LAP_ALL_ROWS 时非 0）
    # 间歇版式的唯一依据是佳明的训练模式标记（hasIntensityIntervals）：
    # 训练里设置了间歇才切「底部双栏」，其余一律走原来的分圈表。
    # **活动列表 raw 优先**：单活动接口不返回这个标记，明细里缓存的 training
    # 可能是「未知」甚至历史版本写死的 False（真机删数据重拉后正好是这种），
    # 只在「缺键」时回填会漏掉后一种，导致 10-21 的 15×400 m 永远默认版式。
    # 高驰没有这个标记 —— 走「手动计圈结构」判定（interval.detect_coros）。
    # 爬楼课的「名字」也要算进来：App 上手动计圈的爬楼课，佳明**不会**打
    # hasIntensityIntervals 标记（用户没在表上执行结构化训练），于是间歇结构
    # 切不出来，整张卡退回跑步版式——配速/步幅/每公里对爬楼全是没意义的数。
    # 真机例子：「西安市 - W4 周四 12层×2」，12 个手动圈，raw 里没有标记。
    # 所以名字像爬楼时，再用「手动计圈结构」判一次（detect_coros 那套）。
    _hint_src = " ".join(str(x or "") for x in
                         (row.get("name"), raw.get("activityName")))
    _stair_hint = bool(re.search(r"爬楼|楼梯|跑楼|楼层|层[x×*]|\dstair|flights?",
                                 _hint_src, re.I))
    bike_iv = None
    if SP.family(row.get("type")) == "bike":
        from .cycling import intervals
        bike_iv = intervals(detail)
        iv = None
    elif is_coros:
        iv = IV.detect_coros(detail)
    else:
        detail = {**detail, "training": _resolve_training(detail, raw)}
        iv = IV.detect(detail)
        if not iv:
            # 佳明没打间歇标记，但这次是**手动计圈**：用户按 lap 就是在分组，
            # 就该按间歇版式画（爬楼/变速课尤其明显：配速和步幅对它没意义）。
            iv = IV.detect_manual(detail)
        if not iv and _stair_hint and IV.auto_laps(detail.get("laps") or [],
                                                   detail.get("lap_distance_m")):
            # 爬楼课刚跑完，佳明只给 1 km 自动圈（按组分圈是事后才补的）。
            # 补的时候如果续签被拒，这节课就永远停在自动圈——用逐点高程
            # 自己切「上楼—下楼」，至少能把组数和每趟爬升还给用户。
            iv = _stair_series_iv(detail)
    # 彩蛋：只看这一张图要画的那种「圈」——间歇卡用强度组，普通卡用分圈。
    # 判定放在渲染之前，两条路径共用同一枚徽章。
    # 自动圈（佳明还没补全按组分圈）上不判彩蛋：那几圈不是用户分的组，
    # 「N 圈完美匀速」只会把「待佳明补全」的提示挤掉。
    egg = (EG.evaluate(raw_laps, iv)
           if not laps_pending and not lap_custom else None)
    # 「完美匀速」只在普通分圈卡上判：间歇课本来就该有快有慢，套「匀速」没意义；
    # 自定义按距离分圈也不套（徽章写「N 圈」，和 5 km 一段的表格对不上）。
    even = (EG.evaluate_even(raw_laps)
            if (not iv and not egg and not laps_pending and not lap_custom)
            else None)
    # 爬楼课：距离是楼层折算的，配速/步幅/每公里这些口径对它没有意义。
    # 判据是间歇结构首档叫「爬升」——不是靠活动名或运动类型猜。
    stair = False
    if iv:
        # 2~4 档统一走「结构条 + 逐档汇总」：双栏只是两档的特例，
        # 而两段课同样需要逐组看配速/时间/距离，所以不再单独保留双栏。
        lap_title = "间歇结构"
        bands = iv.get("bands") or []
        sets_total = sum(b["sets"] for b in bands if not b.get("rest"))
        work_b0 = next((b for b in bands if not b.get("rest")), {})
        # 看「首档是不是叫爬升」，或者名字已经明说是爬楼（_stair_hint）。
        # 后者是为手动计圈的爬楼课准备的：结构能切出来，但档名是「快/慢」。
        if (work_b0.get("name") == "爬升" or _stair_hint) and th["is_run"]:
            # 「爬升课」= 以爬升区分工作与恢复的**往复**课（爬楼、楼梯机、跑坡重复）。
            # 只对跑步类生效：徒步（非 run）同样可能切出爬升结构，但它有真实配速，
            # 不该被套上爬楼版式。骑行不会走到这里（bike 分支里 iv 是 None）。
            #
            # 再加一道空间约束：越野跑手动计圈也可能切出「上坡-下坡」结构，
            # 但它的轨迹横跨几公里。爬楼那张实测 878 m，取 2 km 作界。
            # 没有轨迹（楼梯机）时照旧降级——它本来就该走这套版式。
            _span = _track_span_m(track)
            stair = _span <= 2000
            # 本地解析出来的要标一下：用户会和佳明 App 对照，不给来源会以为
            # 是佳明补全的分圈，数字差一两米就变成「你们算错了」。
            _src = "本地解析" if iv.get("mode") == "stair-series" else ""
            lap_sub = (f'{sets_total} 组爬升 · 累计 +{work_b0.get("gain_m") or 0:.0f} m'
                       + (f' · {_src}' if _src else ''))
        elif len(bands) > 2:
            lap_sub = f'{len(bands)} 档强度 · {sets_total} 组'
        elif any(b.get("rest") for b in bands):
            per = next((b["dist_m"] / max(1, b["sets"]) for b in bands
                        if not b.get("rest")), 0)
            rest_b = next((b for b in bands if b.get("rest")), {})
            lap_sub = (f'{sets_total} 组 × {per:.0f} m · 组间恢复 '
                       f'{dur_txt(rest_b.get("recover_s"))}')
        else:
            lap_sub = f'{sets_total} 组快慢交替 · 速度差 {iv["ratio"]:.2f}×'
        # 放在 stair 判完之后再画：爬楼时柱子的标签/高度、逐档汇总全改看
        # 爬升与时长，而不是配速和 GPS 距离（那些数在往复路线上不存在）。
        lap_html = interval_bands(iv, th, egg=egg, climb=stair)
    else:
        # 12 而不是 10：10 公里跑者正好 11 圈，卡在阈值上会被合成「每 2 圈」，
        # 和佳明 App 的每公里对不上（用户报「分圈配速和佳明不一样」，先从这里来）。
        _lk = (math.ceil(n_real / LAP_GROUP_ROWS)
               if n_real > LAP_ALL_ROWS and not lap_custom else 0)
        if lap_custom:
            lap_title = "分圈"
            lap_sub = f"每 {_fmt_km(lap_custom)} km · {n_real} 段"
            if lap_custom > lap_km_req + 1e-6:
                # 段数超长图上限时按整数倍再合并：如实写出来，不偷偷改粒度
                lap_sub += f"（{_fmt_km(lap_km_req)} km 超出画布，自动合并）"
        elif laps_pending:
            # 用户按组掐了表，但佳明还没把这节课的分圈补全（只有 1 km 自动圈）。
            # 直说「这是自动圈、还在等佳明」比默默画成「每公里」好——否则
            # 用户以为我们把他的分组弄丢了（2026-12-03 报的就是这个）。
            lap_title = "分圈"
            lap_sub = ("佳明登录已过期 · 去「我的」重登" if laps_login
                       else f"自动圈 {n_real} 个 · 佳明待补全")
            if _lk:
                lap_sub += f" · 每 {_lk} 圈合并"
        elif _lk:
            lap_title, lap_sub = "分圈", f"{n_real} 圈 · 每 {_lk} 圈合并"
        elif n_real > 10:
            # 超过 10 圈不合并，直接向下堆叠；行距收窄（.tight）保证还能读
            lap_title, lap_sub = "分圈", f"{n_real} 圈"
        elif n_real <= 1:
            # 单圈活动（骑行代步、短距离）按「每公里」标题会显得莫名其妙
            lap_title, lap_sub = "全程", "未分段"
        else:
            lap_title, lap_sub = ("分圈" if SP.family(row.get("type")) == "bike" else "每公里"), f"{n_real} 圈"
        if is_coros and detail.get("lap_distance_m") != 1000 and n_real > 1 \
                and not _lk and not lap_custom:
            lap_title, lap_sub = "分圈", f"{n_real} 圈"
        lap_html = lap_rows(
            group_laps(laps, max_rows=LAP_GROUP_ROWS) if _lk else laps,
            th, egg=egg, even=even, unit="段" if lap_custom else "圈")
    if bike_iv:
        from .cycling import interval_html
        lap_title, lap_sub = "骑行功率间歇", f'{bike_iv["sets"]} 组 · 按功率区分工作与恢复'
        lap_html = interval_html(bike_iv)
    if egg:
        unit = "组" if egg["kind"] == "interval" else "圈"
        # 副标题整句换掉，不再拼「10 圈 · 10 圈完美渐加速」那种重复
        lap_sub = f'<em class="egg-sub">{egg["sets"]} {unit}完美渐加速</em>'
    elif even:
        lap_sub = f'<em class="egg-sub">{even["sets"]} 圈完美匀速跑</em>'
    head_cls = "head egg" if (egg or even) else "head"
    lp_cls = ("card lp egg egg-even" if even
              else ("card lp egg" if egg else "card lp"))
    if _lk:
        lp_cls += " merged"
    if even:
        egg_badge = EG.even_badge_html(EG.badge_uid(row, title))
    elif egg:
        egg_badge = EG.badge_html(EG.badge_uid(row, title))
    else:
        egg_badge = ""
    # 图上只用橙点标出被校准过的采样点，不再在页脚写「修正了多少点」——
    # 那是数据处理的中间量，看板上不需要（问起来反而要解释）。
    cad_avg = s.get("cad_avg")
    stride_avg = s.get("stride_avg")
    hr_avg = (num(row.get("avg_hr")) if is_coros else
              s.get("hr_run_avg") or num(row.get("avg_hr")))
    # 只有真的标了橙点才写图例，否则会出现「有图例没点」的尴尬
    fix_hint = "橙点为校准点" if any(p.get("fixed") for p in points) else ""
    css = _CSS

    # ---- 分享脱敏：轨迹区要么画裁过的折线，要么换成同尺寸占位块 ----------
    time_txt = (f" · {esc(start)} {esc('起跑' if th['is_run'] else '开始')}"
                if start else " · 时间已隐藏")
    trk_badge = PV.badge(mode, mask_info)
    trk_meta = trk_badge or (
        esc((basemap or {}).get("meta", {}).get("region") or "")
        if basemap else "无底图 · 自 GPS")
    if mode != PV.MODE_NONE and len(track) < 2:
        trk_body = PV.placeholder(mode, mask_info, TRK_CW, TRK_CH)
    else:
        trk_body = track_svg(track, TRK_CW, TRK_CH, photo, basemap, th)

    # ---- 主指标口径：跑步说配速，骑车说时速，游泳说每 100 米，力量课说时长 ----
    kind = th["kind"]
    if kind == "speed":
        hero_lab, hero_sub = "平均速度", "公里/小时"
        hero_val = f"{kmh(pace):.1f}" if kmh(pace) else "—"
        chart_title, chart_lg = "速度与心率", "速度"
    elif kind == "pace100":
        s100 = dur / (dist_km * 10) if dist_km else None
        hero_lab, hero_sub = "平均配速", "每 100 米"
        hero_val = pace_txt(s100)
        chart_title, chart_lg = "配速与心率", "配速"
    elif kind == "duration":
        hero_lab, hero_sub = "总时长", "时:分:秒"
        hero_val = dur_txt(dur)
        chart_title, chart_lg = "速度与心率", "速度"
    else:
        hero_lab, hero_sub = "平均配速", "每公里"
        hero_val = pace_txt(pace)
        chart_title, chart_lg = "配速与心率", "配速"

    # 高驰活动列表的 maxSpeed 多数是 0，最快速度要从明细 summary 换算后注入 row
    max_spd = num(row.get("max_speed_mps")) or (None if is_coros else num(raw.get("maxSpeed"))) or None  # m/s
    kcal = num(row.get("calories")) or 0
    asc = num(row.get("ascent")) or 0
    # 爬楼课的几个数从间歇结构里取，全部是本课的实测值
    _sw = next((b for b in (iv.get("bands") or []) if not b.get("rest")), {}) if stair else {}
    _sr = next((b for b in (iv.get("bands") or []) if b.get("rest")), {}) if stair else {}
    stair_sets = max(1, int(_sw.get("sets") or 1))
    stair_gain = num(_sw.get("gain_m")) or 0
    stair_wdur = num(_sw.get("dur_s")) or 0
    stair_recover = num(_sr.get("recover_s")) or 0
    stair_per_gain = stair_gain / stair_sets if stair_sets else 0
    stair_per_dur = stair_wdur / stair_sets if stair_sets else 0
    # 爬升速率只看爬升段（不含组间恢复），否则会被休息时间稀释
    stair_rate = (stair_gain / (stair_wdur / 60)) if stair_wdur else 0

    if stair:
        stat2 = [(f"{stair_sets}", "组数", 0),
                 (dur_txt(stair_per_dur), "单组用时", 0),
                 (dur_txt(stair_recover), "组间恢复", 0),
                 (f"{cad_avg:.0f}" if cad_avg else "—", "步频 spm", 0)]
        tech_title = "爬升效率"
        tech_cells = [(f"{stair_rate:.1f}", "爬升 m/min"),
                      (f"{stair_per_gain:.0f}", "单组爬升 m"),
                      (f"{hr_avg:.0f}" if hr_avg else "—", "平均心率 bpm"),
                      (f"{cad_avg:.0f}" if cad_avg else "—", "步频 spm")]
    elif th["is_run"]:
        stat2 = [(f"{cad_avg:.0f}" if cad_avg else "—", "步频 spm", 0),
                 (f"{stride_avg:.0f}" if stride_avg else "—", "步幅 cm", 0),
                 (f"{hr_avg:.0f}" if hr_avg else "—", "心率 bpm", 0)]
        tech_title = "跑步技术"
        tech_cells = [(f"{cad_avg:.0f}" if cad_avg else "—", "步频 spm"),
                      (f"{stride_avg:.0f}" if stride_avg else "—", "步幅 cm"),
                      (f"{gct:.0f}" if gct else "—", "触地"),
                      (f"{vo:.1f}" if vo else "—", "垂直振幅")]
    else:
        load_v = num(row.get("load")) or 0
        stat2 = [(f"{max_spd * 3.6:.1f}" if max_spd else "—", "最高 km/h", 0),
                 (f"{load_v:.0f}", "训练负荷", 0),
                 (f"{hr_avg:.0f}" if hr_avg else "—", "心率 bpm", 0)]
        tech_title = "速度与心率"
        tech_cells = [(f"{kmh(pace):.1f}" if kmh(pace) else "—", "平均 km/h"),
                      (f"{max_spd * 3.6:.1f}" if max_spd else "—", "最高 km/h"),
                      (f"{asc:.0f}", "爬升 m"),
                      (f"{hr_avg:.0f}" if hr_avg else "—", "心率 bpm")]
    from .sports import family
    power_note = ""
    chart_html = None
    if family(row.get("type")) == "bike":
        from .cycling import for_detail
        cm = for_detail(detail)
        if not any((num(p.get("spd")) or 0) > 0 for p in points) and any(p.get("pwr") is not None for p in points):
            from .cycling import power_chart
            chart_title, chart_lg = "功率与心率", "功率"
            chart_html = power_chart(points, CH_CW, 262)
        if not dist_km and cm.get("avg_power_w") is not None:
            hero_lab, hero_sub = "平均功率", "瓦 W"
            hero_val = f'{cm["avg_power_w"]:.0f}'
        tech_title = "骑行踏频与功率"
        def pv(key, digits=0):
            value = cm.get(key)
            return f"{value:.{digits}f}" if value is not None else "—"
        tech_cells = [(f"{cad_avg:.0f}" if cad_avg is not None else pv("cad_avg"), "踏频 rpm"),
                      (pv("avg_power_w"), "平均功率 W"), (pv("normalized_power_w"), "标准化功率 W"),
                      (pv("intensity_factor", 2), "强度系数")]
        power_note = (f'标准化功率（NP）{pv("normalized_power_w")} W · 强度系数（IF）{pv("intensity_factor", 2)} · 训练压力分数（TSS）{pv("tss", 1)}'
                      f'<br>功率数据覆盖 {cm.get("power_coverage", 0) * 100:.0f}% · '
                      + (f'FTP {cm["ftp_w"]:.0f} W' if cm.get("ftp_w") else '设置骑行 FTP 后可查看强度系数和训练压力分数'))
        zs = cm.get("power_zones") or []
        ztotal = sum(z["seconds"] for z in zs)
        if ztotal:
            colors = ("#778899", "#4DA3FF", "#4ADE80", "#E8C547", "#FF9E62", "#F87171", "#C2A8FF")
            bar = ''.join(f'<i title="Z{z["zone"]} {z["seconds"] / 60:.1f} 分钟" style="display:block;width:{z["seconds"] / ztotal * 100:.2f}%;background:{colors[z["zone"] - 1]}"></i>' for z in zs)
            power_note += '<br>功率区间（Z1–Z7）<div style="display:flex;height:10px;margin-top:5px;border-radius:5px;overflow:hidden">' + bar + '</div>'
    if stair:
        # 配速对爬楼没有意义，曲线只留心率 + 海拔（海拔就是楼层累积）
        chart_title, chart_lg = "心率与海拔", ""
    if chart_html is None:
        chart_html = chart_svg(points, CH_CW, 262, th,
                               km_axis=not stair, show_pace=not stair)
    # hero 右侧固定「上 3 下 3」：用时 / 爬升 / 主要益处，然后技术三项。
    # 距离已经提到左侧大数字，不再重复占格。
    # 高驰没有 Garmin 的 trainingEffectLabel，但给了有氧/无氧 TE；
    # 以前这里固定写「—」，用户看着像数据没取到。现在按 TE 分级兜底。
    head3 = [(dur_txt(dur), "用时", 0), (f"{asc:.0f}", "爬升 m", 0),
             (benefit_te(row.get("aerobic_te")) if is_coros else benefit(raw),
              "主要益处", 1)]
    if kind == "duration":
        # 力量课这类主指标本身就是时长，右侧再来一格「用时」就是同一个数写两遍
        head3[0] = (f"{kcal:.0f}", "千卡", 0)
    # 六格分两级：用时和平均心率是这次训练的两个锚点（跑了多久、心率落在哪），
    # 其余是辅助。原来六格同字号同灰度，扫屏分不出先看哪个——有氧课最该配对
    # 看的就是「配速 + 心率」，心率却排在第二行最后一格。
    if stair:
        hero_cells = [
            (head3[0][0], head3[0][1], 0, "k2"),
            (f"{hr_avg:.0f}" if hr_avg else "—", "平均心率 bpm", 0, "k2"),
            (f"{stair_sets}", "组数", 0, "k3"),
            (dur_txt(stair_per_dur), "单组用时", 0, "k3"),
            (dur_txt(stair_recover), "组间恢复", 0, "k3"),
            (f"{cad_avg:.0f}" if cad_avg else "—", "步频 spm", 0, "k3"),
        ]
    elif th["is_run"]:
        hero_cells = [
            (head3[0][0], head3[0][1], 0, "k2"),
            (f"{hr_avg:.0f}" if hr_avg else "—", "平均心率 bpm", 0, "k2"),
            (head3[1][0], head3[1][1], 0, "k3"),
            (stat2[0][0], stat2[0][1], 0, "k3"),
            (stat2[1][0], stat2[1][1], 0, "k3"),
            (head3[2][0], head3[2][1], 1, "k3"),
        ]
    else:
        hero_cells = [
            (head3[0][0], head3[0][1], 0, "k3"),
            (head3[1][0], head3[1][1], 0, "k3"),
            (head3[2][0], head3[2][1], 1, "k3"),
            (stat2[0][0], stat2[0][1], 0, "k3"),
            (stat2[1][0], stat2[1][1], 0, "k3"),
            (stat2[2][0], stat2[2][1], 0, "k2"),
        ]
    stat_html = ''.join(_hcell(*c) for c in hero_cells)
    tech_html = ''.join(f'<div class="t"><b>{v}</b><span>{u}</span></div>' for v, u in tech_cells)
    # 主题变量必须排在 _CSS 之后：两处都写 :root，靠后的一条才生效
    css = _CSS + (f":root{{--acc:{th['acc']};--acc2:{th['acc2']};--grad2:{th['grad2']};"
                  f"--tagfg:{th['acc']};--tagbg:{th['tag_bg']};--tagbd:{th['tag_bd']};"
                  # 版心几何从常量注入，CSS 里不再写死——加宽画幅时只改一处
                  f"--page-w:{W}px;--pad:{PAD}px;--trk-w:{TRK_W}px;--tw-w:{TW_W}px}}")
    # 内容盒里的渐进与辉光跟随当前运动主色：跑步青、骑行橙、游泳蓝，
    # 品牌图形本身不变，一张图里不会出现两套互不相干的光源。
    # 注意不能改 body 背景（裁边契约见 brand.glow_overlay_css 的说明）。
    css += BR.glow_overlay_css("30px 36px 40px",
                               g1=BR.rgba(th["acc"], 0.16),
                               g2=BR.rgba(th["acc2"], 0.10))
    if _TH.current() == "arknights":
        css += _ARKNIGHTS_CARD

    # 距离升成和配速同级的第二个大数字，放最左——跑者第一眼要「跑了多远 + 多快」，
    # 距离缩在右侧小格里等于没强调。室内/力量课没有距离，就只留主指标一块。
    dist_block = ""
    if stair and asc > 0:
        # 主指标换成爬升：这张图的 4.69 km 是楼层折算出来的，不是跑了 4.69 km。
        # 左侧「累计爬升」、第二个数字「单组爬升」，一对口径相同的数。
        dist_block = ('<div class="hbig"><div class="hlab">累计爬升</div>'
                      f'<div class="hval">{asc:.0f}</div>'
                      '<div class="hsub2">米</div></div>')
        hero_lab, hero_sub = "单组爬升", "米"
        hero_val = f"{stair_per_gain:.0f}"
    elif dist_km >= 0.05:
        dist_block = ('<div class="hbig"><div class="hlab">距离</div>'
                      f'<div class="hval">{dist_km:.2f}</div>'
                      '<div class="hsub2">公里</div></div>')

    # 轨迹卡整块先拼好，爬楼课直接不给：楼里的 GPS 折线既不是路线，
    # 也读不出信息，留着只会被当成「这次跑的形状」。
    trk_card = "" if stair else (
        '<div class="card trk">'
        f'<div class="ctitle">轨迹<span>{trk_meta}</span></div>'
        f'{trk_body}</div>')

    htag_html = esc(th["tag"])
    # 图例跟着泳道走：没有配速线就别挂「配速」两个字
    chart_legend = ((f'<em class="lg hr"></em>心率{ele_lg}') if stair else
                    (f'<em class="lg pace"></em>{esc(chart_lg)}　'
                     f'<em class="lg hr"></em>心率{ele_lg}'))

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width={W},initial-scale=1,viewport-fit=cover">
<style>{css}</style></head>
<body><div class="rc-glow"></div>{BR.watermark_html(400)}
<div class="page" data-gc-canvas data-gc-privacy="{mode}">
  {egg_badge}
  <div class="{head_cls}">
    <div class="hsig">{_RSIG.html(2, name_color="#D3DBE4", name_size=22, max_name_px=168, gap=10)}</div>
    <div class="hleft">
      <div class="hname">{esc(title or row.get("name"))}</div>
      <div class="hsub">{esc(date_txt)} {esc(wd)}{time_txt}{(' · <span class="env">' + esc(weather_txt) + '</span>') if weather_txt else ''}</div>
    </div>
    <div class="htag">{htag_html}</div>
  </div>

  <div class="hero">
    <div class="hduo">
      {dist_block}
      <div class="hbig">
        <div class="hlab">{esc(hero_lab)}</div>
        <div class="hval">{hero_val}</div>
        <div class="hsub2">{esc(hero_sub)}</div>
      </div>
    </div>
    <div class="hstats">
      {stat_html}
    </div>
  </div>

  <div class="mid{' solo' if stair else ''}">
    {trk_card}
    <div class="card zc">
      {zone_block(hr_z, "心率分区", "占比 / 时长", coros=is_coros, descriptions=HRZ.zone_descriptions(sport=row.get("type") or ""))}
    </div>
  </div>

  <div class="card ch">
    <div class="ctitle">{esc(chart_title)}<span>{chart_legend}</span></div>
    {chart_html}
  </div>

  <div class="tech">
    <div class="card tw">
      <div class="ctitle">{esc(tech_title)}<span>{fix_hint}</span></div>
      <div class="grid">
        {tech_html}
      </div>
      <div class="spkdiv"></div>
      <div class="spark">{spark_svg(points, TW_CW, SPK_H, th, stair=stair)}</div>
    </div>
    <div class="card ld">
      <div class="ctitle">负荷<span>{te_hint}</span></div>
      <div class="grid2">
        <div class="t"><b>{num(row.get("load")) or 0:.0f}</b><span>训练负荷</span></div>
        <div class="t"><b>{kcal:.0f}</b><span>千卡</span></div>
        <div class="t"><b>{te_a}</b><span>有氧 TE</span></div>
        <div class="t"><b>{te_n}</b><span>无氧 TE</span></div>
      </div>
      {f'<div class="ldnote">{ldnote}</div>' if ldnote else ''}
      <div class="drift{' power-note' if power_note else ''}">{power_note or ("—" if is_coros else _drift_txt(drift, s, th))}</div>
    </div>
  </div>

  {terrain_card(row, detail, th)}

  <div class="{lp_cls}">
    <div class="ctitle">{lap_title}<span>{lap_sub}</span></div>
    {lap_html}
  </div>

  <div class="foot"><span class="rc-foot">{BR.badge_html(18, glow_color=th['acc'])}RunnerCoach</span> · 数据 {source_label}</div>
</div>
<script>
/* hero 自适应：长距离 + 带小时的用时（42.54 / 3:14:53）会把右上六格挤到换行，
   与其写死字号，不如量一次——横向放不下就按 4% 一档缩 --hs，直到刚好放得下。
   注意不能只看 scrollWidth：两块内容溢进卡片 padding 时它仍是 clientWidth，
   所以要按「子元素宽度和 + gap」跟内容盒宽度比。同步执行，赶在首次绘制前生效。 */
(function () {{
  var hero = document.querySelector('.hero');
  if (!hero) return;
  var root = document.documentElement, cs = getComputedStyle(hero);
  var inner = hero.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  var gap = parseFloat(cs.columnGap || cs.gap) || 0;
  var kids = hero.children, n = kids.length;
  function need() {{
    var t = gap * (n - 1);
    for (var i = 0; i < n; i++) t += kids[i].getBoundingClientRect().width;
    return t;
  }}
  var s = 1;
  for (var k = 0; k < 12 && s > 0.62; k++) {{
    if (need() <= inner + 0.5) break;
    s -= 0.04;
    root.style.setProperty('--hs', s.toFixed(3));
  }}
}})();
</script>
{_EXPORT_PROBE}
</body></html>"""
    return html


def _drift_txt(drift: dict, s: dict, theme: dict | None = None) -> str:
    th = theme or theme_for(None)
    if not drift:
        return "前后半程数据不足"
    dh = drift["hr_second"] - drift["hr_first"]
    dp = drift["pace_second"] - drift["pace_first"]
    if th["kind"] == "speed":
        # 骑行看时速：数字变大才是变快，跟配速的语义正好相反
        trend = "速度提升" if dp < -3 else ("速度下降" if dp > 3 else "速度持平")
        f_txt = lambda sec: f"{kmh(sec):.1f}km/h" if kmh(sec) else "—"
    else:
        trend = "配速加快" if dp < -3 else ("配速放慢" if dp > 3 else "配速持平")
        f_txt = pace_txt
    # 结论前置：先给「这次漂移大不大」，数据和趋势退到第二行。
    # 原来先摆四个数再说「上浮 14 bpm」，读的人得自己判断这算不算多。
    # 口径按百分比：前半程心率做分母，>8% 明显、>4% 偏大（有氧漂移的常用界线）。
    base = max(1, int(drift["hr_first"]))
    pct = dh / base * 100
    if abs(dh) <= 3:
        head = "心率稳定"
    elif pct >= 8:
        head = f'心率漂移明显（{pct:+.0f}%）'
    elif pct >= 4:
        head = f'心率漂移偏大（{pct:+.0f}%）'
    else:
        head = f'心率基本稳定（{pct:+.0f}%）'
    return (f'<b>{head}</b><br>'
            f'前 {f_txt(drift["pace_first"])}/{drift["hr_first"]} → '
            f'后 {f_txt(drift["pace_second"])}/{drift["hr_second"]}，{trend}')


_CSS = """
*{margin:0;padding:0;box-sizing:border-box}
/* 版心宽度必须跟着 Python 侧的常量走：加宽画幅时这里若是写死的旧值，
   中间几块卡（.mid / .tech）会撑出 body 被裁掉，右侧看着就像「数据溢出边框」。
   --page-w / --pad / --trk-w / --tw-w 由 build_html 从 W/PAD/TRK_W/TW_W 注入。 */
:root{--acc:#5CE1D0;--acc2:#3FA9F5;--grad2:#9FD8FF;--tagfg:#5CE1D0;
  --tagbg:#142234;--tagbd:#2A4056;--page-w:1080px;--pad:36px;
  --trk-w:468px;--tw-w:537px}
body{width:var(--page-w);overflow:hidden;background:#0F1319;
  font-family:"Microsoft YaHei","PingFang SC",sans-serif;color:#EDF1F5}
.page{width:var(--page-w);padding:30px var(--pad) 40px;
  display:flex;flex-direction:column;gap:16px}
/* 底部补 10px：成图正好 1080×1920，和每日看板同一个 9:16 画幅。
   之前是 1910，各家长图预览/分享缩略图对非标比例的裁切规则不一致，
   统一到标准竖屏尺寸后，微信/相册/分享面板都不会再多切一刀。 */
/* 标题与参数都可能很长（比赛名 + 日期 + 时段 + 天气）。旧版 .hleft 没有
   min-width:0，flex 子项按 max-content 撑开，右侧标签被直接挤出卡片。
   这里不用 -webkit-line-clamp（个别 WebView 版本上 display:-webkit-box 会让
   行高/换行表现不一致），改成 max-height + overflow:hidden，行为稳定。
   0.6.10：抬头的角标去掉（页脚左下角保留），左侧只剩标题与副标题；
   nowrap + min-width:0 仍让长标题自己收缩/换行，标签固定在原位。 */
.head{display:flex;align-items:center;justify-content:space-between;
  gap:16px;flex-wrap:nowrap}
.hleft{flex:1 1 460px;min-width:0}
.hname{font-size:36px;font-weight:700;letter-spacing:.5px;line-height:1.3;
  overflow-wrap:anywhere;word-break:break-word;
  max-height:calc(36px * 1.3 * 2);overflow:hidden}
/* 副标题分两级：日期/周几/起跑是一件事，天气是另一件事。
   原来 7 个字段同为 21px 挤在一行，和 36px 的标题只差 1.7 倍，
   环境参数抢了「这是什么课」的注意力。 */
.hsub{font-size:19px;color:#939FAD;margin-top:9px;line-height:1.5;
  overflow-wrap:anywhere;word-break:break-word;
  max-height:calc(19px * 1.5 * 2);overflow:hidden}
.hsub .env{font-size:17px;color:#7C8A99}
.hsig{flex:none;display:flex;align-items:center}
.htag{flex:none;white-space:nowrap;font-size:19px;color:var(--tagfg);
  border:1px solid var(--tagbd);background:var(--tagbg);
  padding:7px 16px;border-radius:24px}
/* hero 内部一律按 --hs 缩放：左上大数字宽度随距离/配速的位数变化，
   42.54 + 3:14:53 这种长值会把右上六格挤到换行（「步幅 cm」折成两行）。
   截图前用一小段脚本量一次 scrollWidth，撑了就调小 --hs，见页尾 autofit。 */
.hero{display:flex;align-items:center;justify-content:space-between;gap:calc(32px * var(--hs,1));
  background:#121E2C;border:1px solid #23364A;border-radius:18px;padding:22px 30px}
/* 距离与配速并排两个大数字，左侧一组 */
.hduo{display:flex;align-items:flex-start;gap:calc(96px * var(--hs,1));flex:none}
.hval{font-size:calc(88px * var(--hs,1));font-weight:800;line-height:1;letter-spacing:-2px;
  background:linear-gradient(180deg,#FFFFFF,var(--grad2));-webkit-background-clip:text;
  -webkit-text-fill-color:transparent}
.hlab{font-size:calc(21px * var(--hs,1));color:#939FAD;margin-bottom:9px}
.hsub2{font-size:calc(19px * var(--hs,1));color:#76838F;margin-top:10px}
/* 右上角六项：用时/爬升/主要益处 一行，步频/步幅/心率 一行。
   max-content + flex:none：宁可让 autofit 缩字号，也不让轨道被挤到折行。 */
.hstats{display:grid;grid-template-columns:repeat(3,max-content);
  gap:calc(14px * var(--hs,1)) calc(26px * var(--hs,1));
  justify-content:end;align-items:end;flex:none}
.st{text-align:right}
.st b{display:block;font-size:calc(37px * var(--hs,1));font-weight:700;line-height:1.1;
  letter-spacing:-.5px}
.st span{font-size:calc(19px * var(--hs,1));color:#939FAD;white-space:nowrap}
/* 两级：k2 = 本次训练的两个锚点（用时 / 平均心率），k3 = 辅助指标。
   同一排里字号差 1.4 倍，扫屏时先看到「跑了多久、心率多少」。
   原来六格同字号同灰度，有氧课最该配对看的配速和心率反而离得最远。 */
.st.k2 b{font-size:calc(44px * var(--hs,1))}
.st.k3 b{font-size:calc(32px * var(--hs,1))}
.st.k3 span{font-size:calc(17px * var(--hs,1))}
/* 文字型取值（主要益处）降一档字号：4 个字按 37px 排会把整列撑开。
   nowrap 必须有——"乳酸阈值"折成两行会把行高顶起来，下面那一行被挤出卡片。
   line-height 按 37×1.1 反算，保证行盒高度和数字格一致，基线不会跳。 */
.st.wd b{font-size:calc(30px * var(--hs,1));font-weight:600;letter-spacing:0;
  line-height:1.36;white-space:nowrap}
.mid{display:flex;gap:16px;height:310px}
.card{background:#121E2C;border:1px solid #23364A;border-radius:18px;padding:20px 24px}
.trk{width:var(--trk-w);display:flex;flex-direction:column;padding:18px 22px}
.zc{flex:1;display:flex;flex-direction:column;justify-content:center}
/* 爬楼课没有轨迹卡，分区卡独占整行：加内边距，5 行不用拉满 1000px */
.mid.solo .zc{padding:22px 56px}
.ctitle{font-size:24px;color:#D3DBE4;font-weight:600;margin-bottom:14px;
  display:flex;justify-content:space-between;align-items:baseline}
.ctitle span{font-size:18px;color:#76838F;font-weight:400}
.empty{display:flex;align-items:center;justify-content:center;color:#64707E;font-size:19px}
.gc-private{display:flex;flex-direction:column;align-items:center;justify-content:center;
  gap:9px;border:1px dashed #2C3B4A;border-radius:14px;color:#8593A3;
  font-size:18px;text-align:center;box-sizing:border-box}
.gc-private b{color:#5CE1D0;font-size:23px;font-weight:600;letter-spacing:1px}
.gc-private small{font-size:14px;color:#64707E;line-height:1.6}
.src{font-size:13px;fill:#DCE6F0;opacity:0.75;paint-order:stroke;
  stroke:#101A26;stroke-width:1.2}
.pin{font-size:19px;font-weight:700;paint-order:stroke;
  stroke:#101A26;stroke-width:3.4;stroke-linejoin:round}
.ch{height:360px}
.lp{margin-top:0}
.tech{display:flex;gap:16px;height:344px}
.tw{width:var(--tw-w);display:flex;flex-direction:column}
.ld{flex:1;display:flex;flex-direction:column}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.grid2{display:grid;grid-template-columns:repeat(2,1fr);gap:12px 18px}
.t b{display:block;font-size:38px;font-weight:700;line-height:1.15;letter-spacing:-.5px}
.t span{font-size:16px;color:#939FAD}
/* 走势图沉到卡片底部：少几行内容时多出来的空白落在分隔线上方，不会吊在半空 */
.spkdiv{height:1px;background:#23364A;margin-top:auto}
.spark{padding-top:12px}
.spklab{font-size:17px;fill:#939FAD}
.spkval{font-size:16px;fill:#76838F;font-variant-numeric:tabular-nums}
/* 与左侧技术卡对齐：底部一段「文字说明」用同一条分隔线起头，
   两卡并排时结构一致，也不会让负荷卡中间空出一大块 */
/* 负荷卡的说明区：**一个字号打底**（16px），层级靠字重和颜色。
   原来参照 15px、TE 14px、漂移 19px 三档字号四行，读起来像三段不相干的话。 */
.terr .g{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px 14px}
.terr .g b{display:block;font-size:30px;font-weight:700;line-height:1.15;
  letter-spacing:-.6px}
.terr .g span{font-size:15px;color:#939FAD}
.terr .decb{display:flex;align-items:flex-end;gap:7px;height:58px;margin-top:14px}
.terr .decb i{flex:1 1 0;border-radius:4px 4px 1px 1px;min-width:6px;
  background:linear-gradient(180deg,rgba(92,225,208,.95),rgba(92,225,208,.35))}
.terr .decb i.out{background:#2A3543}
.terr .dnote{font-size:15px;color:#8FA4BF;margin-top:9px}
.ldnote{font-size:16px;color:#8FA4BF;margin-top:10px;line-height:1.45;
  font-variant-numeric:tabular-nums}
.drift{font-size:16px;color:#8FA4BF;line-height:1.5;margin-top:auto;
  padding-top:12px;border-top:1px solid #23364A}
.drift b{color:#D3DBE4;font-weight:600}
.drift.power-note{font-size:16px;line-height:1.35;padding-top:10px}
.foot{font-size:16px;color:#5A6675;text-align:center;letter-spacing:.4px}
.zhead{font-size:22px;color:#D3DBE4;font-weight:600;display:flex;justify-content:space-between;
  margin-bottom:10px}
.zhead span{font-size:17px;color:#76838F;font-weight:400}
/* 心率与功率共用同一条堆叠条：同宽、同粗、同圆角，两卡并排才不显得错位 */
.zbar-stack{display:flex;height:22px;border-radius:7px;overflow:hidden;background:#10161C}
.zbar-stack i{display:block}
/* 分区结论：一句分布事实，夹在条和明细之间。字号比明细大一档、颜色比灰字亮
   一档，让它是「读完条之后的一句话」而不是又一行数据。 */
.zfoc{display:flex;align-items:center;gap:8px;font-size:19px;color:#EDF1F5;
  font-weight:600;margin:9px 0 2px}
.zfoc i{width:9px;height:9px;border-radius:2px;flex:none}
.zfoc em{font-style:normal;font-weight:400;font-size:16px;color:#8FA4BF;
  margin-left:auto}
.znote{font-size:18px;color:#A9B8C9;margin-top:8px;line-height:1.4;
  font-variant-numeric:tabular-nums}
.zrow{display:flex;align-items:center;gap:10px;margin-top:10px}
.zrow.zmute{opacity:.5}
.zrow.zmute .zname{font-weight:400}
.zdot{width:12px;height:12px;border-radius:3px;flex:none}
.zname{width:86px;font-size:20px;color:#D3DBE4;flex:none;white-space:nowrap}
.zname em{font-style:normal;font-size:15px;color:#76838F;margin-left:5px;
          display:inline-block;max-width:52px;overflow:hidden;
          text-overflow:ellipsis;white-space:nowrap}
.zcoros .zname{width:120px}
.zcoros .zname em{max-width:none}
.zbar{flex:1;height:10px;background:#10161C;border-radius:5px;overflow:hidden}
.zbar i{display:block;height:100%;border-radius:5px}
.zval{width:74px;text-align:right;font-size:19px;color:#939FAD;font-variant-numeric:tabular-nums}
.zpct{width:58px;text-align:right;font-size:20px;font-weight:700}
.zempty{font-size:19px;color:#64707E;padding:12px 0 4px}
.lhead,.lrow{display:flex;align-items:center;gap:10px}
.lhead{font-size:16px;color:#76838F;padding-bottom:8px;border-bottom:1px solid #23364A}
/* 表头里的条形格子只是占位，用来和下面的数据行对齐，不能画成一条空数据条 */
.lhead .lbar{background:none}
/* 最快/最慢段：行底色 + 圈号提色。底部那行文字仍给精确值，
   这里只是让 12 行扫下来能一眼定位到哪一行。 */
.lrow{padding:5px 0;border-radius:5px}
/* 11 行（10 公里跑者）时压一点行距：画布高度固定，多一行会顶到页脚 */
.lrow.tight{padding:2px 0}
.lrow.fast{background:linear-gradient(90deg,rgba(79,214,166,.07),transparent 52%)}
.lrow.slow{background:linear-gradient(90deg,rgba(232,132,58,.07),transparent 52%)}
.lrow.fast .lid{color:#4FD6A6;font-weight:700}
.lrow.slow .lid{color:#E8843A;font-weight:700}
.lid{width:64px;text-align:right;font-size:19px;color:#939FAD;flex:none}
/* 超多圈数合并后的圈号是「151-156」这种区间，64px 会折行撑高每一行 */
.lp.merged .lid{width:114px;font-size:17px;white-space:nowrap}
.ldist{width:82px;font-size:19px;color:#939FAD;flex:none}
.lbar{flex:1;height:12px;background:#10161C;border-radius:6px;overflow:hidden}
.lbar i{display:block;height:100%;border-radius:6px}
.lpace{width:80px;text-align:right;font-size:23px;font-weight:600;flex:none}
.lhr{width:58px;text-align:right;font-size:19px;color:#E8843A;flex:none}
.lcad{width:64px;text-align:right;font-size:19px;color:#939FAD;flex:none}
.lrow.partial{opacity:.45}
.lnote{font-size:16px;color:#76838F;margin-top:10px}
.axis{font-size:15px;fill:#64707E;font-family:"Microsoft YaHei",sans-serif}
.axl{font-size:16px;font-family:"Microsoft YaHei",sans-serif;
  font-variant-numeric:tabular-nums}
.lg{display:inline-block;width:13px;height:4px;border-radius:2px;margin-right:6px;
  vertical-align:middle}
.lg.pace{background:var(--acc)}
.lg.hr{background:#E8843A}
.lg.ele{background:#8FA3B8}
/* 间歇结构：柱 = 一组（间歇 + 组间恢复），柱下三行标注配速/时间/距离。
   组数是「间歇组数」：15×400 m 是 15 根柱，恢复画成柱底细灰条。 */
.ivband{background:#10161C;border:1px solid #23364A;border-radius:14px;padding:14px 16px}
.ivcols{display:flex;gap:5px;align-items:stretch;padding-bottom:10px;
  border-bottom:1px solid #1C2A38;margin-bottom:12px}
.ivc{flex:1 1 0;min-width:0;display:flex;flex-direction:column;justify-content:flex-end}
.ivcb{height:120px;display:flex;flex-direction:column-reverse;align-items:center;
  gap:3px;justify-content:flex-start}
.ivcb i{display:block;width:62%;border-radius:4px 4px 2px 2px}
.ivcb .ivrest{height:7px;background:#3C4956;border-radius:2px}
.ivcl{margin-top:7px;text-align:center;line-height:1.3;white-space:nowrap;
  overflow:hidden}
.ivcl b{display:block;font-size:16px;font-weight:700;color:#D3DBE4;
  font-variant-numeric:tabular-nums}
.ivcl span{display:block;font-size:13px;color:#939FAD;
  font-variant-numeric:tabular-nums}
.ivcl em{display:block;font-style:normal;font-size:13px;color:#76838F;
  font-variant-numeric:tabular-nums}
/* 组数超过 16 时退化为纯结构条（柱宽按时长） */
.ivstrip{display:flex;align-items:flex-end;gap:4px;height:132px;padding-bottom:10px;
  border-bottom:1px solid #1C2A38;margin-bottom:12px}
.ivsb{display:block;border-radius:4px 4px 2px 2px;min-width:5px}
.ivsb.rest{background:#3C4956;border-radius:2px}
.ivband{background:#10161C;border:1px solid #23364A;border-radius:14px;padding:14px 16px}
.ivstrip{display:flex;align-items:flex-end;gap:4px;height:132px;padding-bottom:10px;
  border-bottom:1px solid #1C2A38;margin-bottom:12px}
.ivsb{display:block;border-radius:4px 4px 2px 2px;min-width:5px}
.ivsb.rest{background:#3C4956;border-radius:2px}
.ivbrows{display:flex;flex-direction:column;gap:9px}
.ivbr{display:flex;align-items:center;gap:10px;font-size:18px}
.ivbr>i{width:14px;height:14px;border-radius:4px;flex:none}
.ivbr>b{width:44px;font-size:20px;font-weight:700;color:#D3DBE4;flex:none}
.ivbr>span{flex:1;color:#939FAD;min-width:0;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.ivbr>em{width:104px;text-align:right;font-style:normal;font-size:21px;flex:none;
  font-variant-numeric:tabular-nums}
.ivbr>em u{display:block;font-size:14px;color:#76838F;text-decoration:none}
""" + BR.BRAND_CSS + BR.card_css(".card", top="#18202A", bottom="#141A22") + """
/* 品牌化：卡片顶沿高光、抬头角标、右下角水印、页脚字标。
   背景渐进与辉光由 build_html 按运动主色注入，见 surface_css。 */
.card{position:relative}
.card::before{content:"";position:absolute;left:0;right:0;top:0;height:1px;
  background:linear-gradient(90deg,transparent,rgba(96,165,250,.40),transparent)}
.page{position:relative;z-index:1}
.rc-wm{right:36px;bottom:70px;opacity:.055}
.foot .rc-foot{margin-right:6px;color:#93A3B5}
.foot .rc-foot .rc-badge{width:18px;height:18px}
""" + EG.EGG_CSS


# ------------------------------------------------------------------ 出图
def shoot(html_path: Path, png_path: Path, w: int = W, h: int = H) -> Path:
    browser = _find_browser()
    if not browser:
        raise RuntimeError("找不到 Chrome / Edge，无法生成图片")
    png_path.parent.mkdir(parents=True, exist_ok=True)
    if png_path.exists():
        png_path.unlink()
    cmd = [
        browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--force-device-scale-factor=1", "--default-background-color=00000000",
        # 页面高度随内容自适应，这里给足画布，事后按实际内容高度裁掉底部空白。
        # （Windows 上无头窗口的视口比 --window-size 少 95px，所以多给一些）
        f"--window-size={w},{h + 420}", f"--screenshot={png_path.resolve()}",
        html_path.resolve().as_uri(),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=90)
    if not png_path.exists():
        raise RuntimeError("浏览器没有产出图片：" +
                           (proc.stderr or b"").decode("utf-8", "ignore")[:300])
    from .exportspec import BG_ACT
    from .pngutil import fit_to_frame, trim_bg
    # 四边裁掉页面自带的底色留白（全部贴边，不留呼吸垫），再收进 9:16：
    # 页面 padding 经缩放后仍是成品最大的「边框」来源，先裁掉内容才能
    # 贴着安全带排，四边只剩安全带和 contain 的微差。
    trim_bg(png_path, bg=BG_ACT)
    fit_to_frame(png_path, bg=BG_ACT)
    return png_path


def render(row: dict, detail: dict, out_png: Path, photo: Path | None = None,
           use_map: bool = True, title: str | None = None,
           privacy: str = PV.MODE_NONE) -> Path:
    out_png = Path(out_png)
    html_path = out_png.with_suffix(".html")
    html_path.parent.mkdir(parents=True, exist_ok=True)
    mode = PV.normalize(privacy)
    # 脱敏版不碰底图缓存：ensure() 会把真实坐标发给高德并落盘 PNG
    photo_uri = None if mode != PV.MODE_NONE else (
        photo.resolve().as_uri() if photo and Path(photo).exists() else None)
    # 底图与隐私档位解耦：hide 不取；trim 用裁剪后的轨迹取景（起终点不入图），
    # 缓存键带档位后缀，避免与「原图」的底图混用。
    mapinfo = None
    m_track, _ = PV.mask_track(_detail_track(detail), mode)
    if (mode != PV.MODE_HIDE and use_map and len(m_track) >= 2
            and os.environ.get("GARMIN_MAP", "1") != "0"):
        from . import basemap as _bm
        ident = str(row.get("activity_id") or "act")
        if mode != PV.MODE_NONE:
            ident += f"-{mode}"
        got = _bm.ensure(m_track, *track_box(row), ident)
        if got:
            mapinfo = {"png": Path(got["png"]).resolve().as_uri(), "meta": got["meta"]}
    html_path.write_text(
        build_html(row, detail, photo_uri, mapinfo, title, privacy=mode),
        encoding="utf-8")
    return shoot(html_path, out_png)

# arknights 导出图样式层：原模板的结构与排版不动，只换外框、编号与图表底板。
# 切角描边的做法与界面一致：边框色铺 border-box、卡面铺 padding-box，
# clip-path 切角时斜边自然露出 1px 亮线（单层 border 会被裁掉）。
_ARKNIGHTS_CARD = """
body{background:#080D11 !important;counter-reset:sec}
.page{background:#080D11 !important}
.page::before{content:"";position:absolute;inset:0;pointer-events:none;z-index:0;
  background-image:linear-gradient(to right,rgba(126,205,224,.030) 1px,transparent 1px),
                   linear-gradient(to bottom,rgba(126,205,224,.030) 1px,transparent 1px);
  background-size:54px 54px}
.card{position:relative;counter-increment:sec;
  background:
    linear-gradient(#6FE0EF,#6FE0EF) left 9px top 9px/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left 9px top 9px/1px 10px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right 9px top 9px/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right 9px top 9px/1px 10px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left 9px bottom 9px/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left 9px bottom 9px/1px 10px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right 9px bottom 9px/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right 9px bottom 9px/1px 10px no-repeat,
    repeating-linear-gradient(0deg,rgba(126,205,224,.045) 0 1px,transparent 1px 3px) padding-box,
    linear-gradient(to right,rgba(126,205,224,.030) 1px,transparent 1px) padding-box,
    linear-gradient(to bottom,rgba(126,205,224,.030) 1px,transparent 1px) padding-box,
    radial-gradient(120% 130% at 50% -20%,rgba(43,78,92,.55),rgba(10,16,21,.95) 70%) padding-box,
    rgba(126,205,224,.34) border-box !important;
  background-size:10px 1px,1px 10px,10px 1px,1px 10px,10px 1px,1px 10px,10px 1px,1px 10px,
    auto,46px 46px,46px 46px,auto,auto !important;
  border:1px solid transparent !important;border-radius:0 !important;
  box-shadow:inset 0 2px 0 rgba(27,131,153,.85) !important;
  clip-path:polygon(0 0,100% 0,100% calc(100% - 22px),calc(100% - 22px) 100%,0 100%)}
/* 这里原来是右上角 16px 几何框（多余，用户反馈过），改成右下切角的斜边描线：
   双层背景的 border-box 在斜边处被 padding-box 卡面盖住，看不到线。 */
.card::after{content:"";position:absolute;right:0;bottom:0;width:22px;height:22px;
  z-index:5;pointer-events:none;
  background:linear-gradient(to bottom right,
    transparent calc(50% - .7px),rgba(126,205,224,.55) calc(50% - .7px),
    rgba(126,205,224,.55) calc(50% + .7px),transparent calc(50% + .7px))}
.card::before{content:"";position:absolute;inset:8px;z-index:4;pointer-events:none;opacity:.55;
  background:
    linear-gradient(#6FE0EF,#6FE0EF) left top/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left top/1px 10px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right top/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right top/1px 10px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left bottom/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) left bottom/1px 10px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right bottom/10px 1px no-repeat,
    linear-gradient(#6FE0EF,#6FE0EF) right bottom/1px 10px no-repeat}
.ctitle,.zhead{color:#C9DFE7 !important;letter-spacing:3px;
  justify-content:flex-start !important}
.ctitle span:last-child,.zhead span:last-child{margin-left:auto}
.ctitle::before,.zhead::before{content:"";display:inline-block;flex:none;
  width:4px;height:18px;background:#1B8399;margin-right:10px;vertical-align:-3px}
.cnum{display:inline-block;vertical-align:3px;margin-right:10px;padding:2px 7px 3px;
  font-size:16px;line-height:1.2;font-style:normal;color:#08151B;background:#4EC4D6;
  clip-path:polygon(0 0,100% 0,100% 100%,6px 100%,0 calc(100% - 6px))}
.ctitle span{color:#6E8C9A !important}
.lbar{background:rgba(126,205,224,.10) !important;border-radius:0 !important}
.lbar i{border-radius:0 !important}
.zbar,.zline{border-radius:0 !important}
.trk,.zc{background:transparent !important}
.page [class*="badge"],.page .tag{border-radius:0 !important;
  clip-path:polygon(0 0,100% 0,100% 100%,8px 100%,0 calc(100% - 8px))}
"""


def _num_titles(html: str) -> str:
    """给每张卡的 .ctitle 插一个编号块（CSS counter 在这个模板里不生效）。"""
    n = 0

    def rep(_m):
        nonlocal n
        n += 1
        return f'<div class="ctitle"><i class="cnum">{n:02d}</i>'

    return re.sub(r'<div class="(?:ctitle|zhead)">', rep, html)
