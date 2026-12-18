# -*- coding: utf-8 -*-
"""首页模块布局：用户选择显示哪些板块、按什么顺序。

存在 `data/home_layout.json`：

    {"order": ["hero", "load", ...], "off": ["reading", "group"],
     "expanded": ["hero", "meal"]}

为什么不用 localStorage：本地服务每次启动换端口，origin 跟着变，存不住
（serve.py 里那条登录提醒的注释已经踩过这个坑）。所以布局和运动设置一样，
落在本机数据目录，换手机走数据包一起带走。

模块分两类：
* **本地模块**（今日那七块、历史、工具）：渲染不联网，进首页立即出现；
* **远程模块**（AI 今日建议 / 教练点评 / 小组）：默认关闭，开启后首页先出
  占位，再由页面自己向 `/__block/...` 取片段。取数慢或失败都不拖首页。

兼容性约定：
* `order` 里只认注册表里有的 id，陌生的丢弃；
* 注册表里有、但 `order` 里没有的模块（升级后新增）自动追加到末尾；
  其中 `on=False` 的默认关闭；
* 老版本只存 `off`：已经存在的老模块保持原开关，本次新加的远程模块按默认关闭。
"""
from __future__ import annotations

import json
import uuid
from .appapi import HOME

# id、名称、说明、分类、默认显示。
# 默认显示只在「第一次安装/没有配置文件」和「升级后新增模块」时生效。
MODULES = (
    {"id": "hero", "name": "今日结论", "desc": "恢复度与今日训练建议",
     "cat": "今日", "on": True},
    {"id": "load", "name": "训练负荷", "desc": "7 天与 42 天负荷趋势",
     "cat": "今日", "on": True},
    {"id": "body", "name": "身体数据", "desc": "睡眠、HRV、静息心率与体重",
     "cat": "今日", "on": True},
    {"id": "plan", "name": "训练计划", "desc": "今天或下一次的训练安排",
     "cat": "今日", "on": True},
    {"id": "rest", "name": "今日休息",
     "desc": "一键切换今日休息或恢复课表",
     "cat": "训练", "on": False},
    {"id": "upcoming", "name": "赛事提醒", "desc": "临近比赛与待办事项",
     "cat": "今日", "on": True},
    {"id": "week", "name": "最近活动", "desc": "近 7 天里程与最近训练",
     "cat": "今日", "on": True},
    {"id": "ability", "name": "能力评估",
     "desc": "六维能力画像、短板与训练方向",
     "cat": "教练", "on": True},
    {"id": "reading", "name": "延伸阅读", "desc": "指标说明与赛事资讯，轻点切换",
     "cat": "今日", "on": True},

    {"id": "hist_overview", "name": "历史概览",
     "desc": "本月、本年、累计跑量与月度趋势",
     "cat": "历史", "on": False},
    {"id": "hist_recent", "name": "最近 5 条活动",
     "desc": "最近 5 条运动记录，点击查看详情",
     "cat": "历史", "on": False},

    {"id": "meal", "name": "饮食记录",
     "desc": "快捷记录常吃食物与每日热量",
     "cat": "饮食", "on": False},

    {"id": "nap", "name": "小睡补录",
     "desc": "快捷记录 15–90 分钟午睡",
     "cat": "睡眠", "on": False},
    {"id": "weight", "name": "记体重",
     "desc": "体脂秤未同步时手动记录",
     "cat": "身体", "on": False},

    {"id": "group", "name": "训练小组",
     "desc": "本周榜单、小组赛事与队友动态",
     "cat": "小组", "on": False, "lazy": True},

    {"id": "ai_today", "name": "AI 今日建议",
     "desc": "结合今日恢复与负荷的训练建议",
     "cat": "教练", "on": False, "lazy": True},
    {"id": "ai_coach", "name": "教练点评",
     "desc": "展示今日已生成的教练点评",
     "cat": "教练", "on": False, "lazy": True},

    {"id": "tools", "name": "常用工具",
     "desc": "看板出图、素材、底图与运动设置",
     "cat": "工具", "on": False},
)

IDS = tuple(m["id"] for m in MODULES)
DEFAULT_ORDER = IDS
KNOWN = frozenset(IDS)
META = {m["id"]: m for m in MODULES}
LABELS = {m["id"]: m["name"] for m in MODULES}
DESCS = {m["id"]: m["desc"] for m in MODULES}
CATS = {m["id"]: m["cat"] for m in MODULES}
DEFAULT_ON = frozenset(m["id"] for m in MODULES if m.get("on"))
DEFAULT_OFF = frozenset(IDS) - DEFAULT_ON
LAZY = frozenset(m["id"] for m in MODULES if m.get("lazy"))
PATH = HOME / "data" / "home_layout.json"


def _clean(seq) -> list[str]:
    """只留已知 id，去重，保持出现顺序。"""
    out: list[str] = []
    for x in seq or ():
        if isinstance(x, str) and x in KNOWN and x not in out:
            out.append(x)
    return out


def load() -> dict:
    """读布局。文件缺失/损坏/旧版本字段都回默认，不抛异常。

    返回的 `order` 一定包含全部已知模块；`off` 一定是已知 id 的子集。
    """
    raw: dict = {}
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data
    except (OSError, ValueError):
        pass
    saved = _clean(raw.get("order"))
    order = list(saved)
    if not order:
        order = list(DEFAULT_ORDER)
    for k in DEFAULT_ORDER:          # 升级后新增的模块补到末尾
        if k not in order:
            order.append(k)
    off = _clean(raw.get("off"))
    # 老配置里没出现过的模块 = 这次升级新加的：默认关闭的模块补进 off。
    # 已存在的老模块保持原开关，不被这里误关。
    for k in DEFAULT_OFF:
        if k not in saved and k not in off:
            off.append(k)
    # 展开状态只记 id；没存过的默认收起（首次升级后首页就是缩略卡片）
    expanded = _clean(raw.get("expanded"))
    return {"order": order, "off": off, "expanded": expanded}


def is_default(layout: dict) -> bool:
    """是否恰好是默认顺序与默认开关（决定要不要套宽屏栅格）。"""
    return (tuple(layout.get("order") or ()) == DEFAULT_ORDER
            and set(layout.get("off") or ()) == set(DEFAULT_OFF))


_UNSET = object()


def save(order, off=(), expanded=_UNSET) -> dict:
    """写布局。`order` 会补齐全部模块（缺的追加到末尾），返回值同 `load()`。

    `expanded` 不传时保留盘上已有的展开状态：设置页的排序/勾选自动保存
    不能顺手把「哪些卡展开了」清空。
    """
    if expanded is _UNSET:
        try:
            _raw = json.loads(PATH.read_text(encoding="utf-8"))
            expanded = _raw.get("expanded") if isinstance(_raw, dict) else []
        except (OSError, ValueError):
            expanded = []
    expanded = _clean(expanded)
    order = _clean(order)
    if not order:
        order = list(DEFAULT_ORDER)
    for k in DEFAULT_ORDER:
        if k not in order:
            order.append(k)
    off = [k for k in _clean(off) if k in order]
    data = {"order": order, "off": off, "expanded": expanded}
    # 让 OSError 冒到调用方（设置页要能说「保存失败」），这里只保证临时文件清理。
    PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = PATH.with_name(f".home_layout-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(PATH)
    finally:
        temporary.unlink(missing_ok=True)
    return data


def set_expanded(seq) -> dict:
    """只改展开状态，不动顺序与开关。"""
    lay = load()
    return save(lay["order"], lay["off"], seq)


def reset() -> None:
    """恢复默认：删掉配置文件，下次 `load()` 就是默认顺序与默认开关。"""
    try:
        PATH.unlink()
    except OSError:
        pass


def enabled(layout: dict) -> list[str]:
    """按顺序返回当前要显示的模块 id。"""
    off = set(layout.get("off") or ())
    return [k for k in layout.get("order") or () if k not in off]
