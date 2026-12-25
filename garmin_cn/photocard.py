# -*- coding: utf-8 -*-
"""照片海报（照片叠底分享图）：数据模型、存储、组件 SVG 与成图 HTML。

设计见 docs/照片叠底分享图设计.md。这里只做纯计算/渲染（方便单测）：
* 数值全部来自 `actfacts.facts(row, detail, privacy=...)`（与活动图同一份口径）；
* 坐标归一化到 0..1，渲染时乘 1080×1350 逻辑像素；编辑器与成图共用本模块
  的 CSS 与 `widget_inner()`，所以「预览 == 导出的 HTML」；
* 照片裁切公式：base cover `w0=max(W,H*ar)`、显示 `w=w0*zoom`、
  `left=W/2-cx*w`，并把 cx/cy 夹紧保证不露白边；
* 存储：`data/photo_share.json`（全局默认布局）、`data/photo_share/<aid>.json`
  （本次草稿）、`data/photos/share/<aid>-<hash8>.jpg`（派生底图，JPEG 无 EXIF）。
"""
from __future__ import annotations

import copy
import hashlib
import html
import json
import os
import re
import time
from pathlib import Path

from . import actfacts
from . import holocard as HC
from . import privacy as PV

W, H = 1080, 1350
SAFE = 64
CANVAS = "4x5"
SCHEMA_V = 1
BG = "#0B1018"

SIZES_NUM = ("sm", "md", "lg", "xl")
SIZES_SMALL = ("sm", "md", "lg")
SCRIMS = ("auto", "soft", "dark", "none")
STYLES = ("clean", "glass")

# 顺序即叠放顺序（数字 → 图表 → 文字 → 水印）；编辑器按同一顺序建 DOM。
WIDGET_ORDER = [
    "distance", "pace", "duration", "elevation", "hr", "calories", "cadence",
    "load", "track", "pacecurve", "hrcurve", "elevcurve", "hrzones",
    "datetime", "weather", "title", "caption", "brand",
]

WIDGETS = {
    "distance": {"g": "num", "kind": "num", "name": "距离", "sizes": SIZES_NUM},
    "pace": {"g": "num", "kind": "num", "name": "平均配速", "sizes": SIZES_NUM},
    "duration": {"g": "num", "kind": "num", "name": "用时", "sizes": SIZES_NUM},
    "elevation": {"g": "num", "kind": "num", "name": "累计爬升", "sizes": SIZES_NUM},
    "hr": {"g": "num", "kind": "num", "name": "平均心率", "sizes": SIZES_NUM},
    "calories": {"g": "num", "kind": "num", "name": "消耗", "sizes": SIZES_NUM},
    "cadence": {"g": "num", "kind": "num", "name": "平均步频", "sizes": SIZES_NUM},
    "load": {"g": "num", "kind": "num", "name": "训练负荷", "sizes": SIZES_NUM},
    "track": {"g": "chart", "kind": "chart", "name": "轨迹", "sizes": SIZES_SMALL},
    "pacecurve": {"g": "chart", "kind": "chart", "name": "配速曲线", "sizes": SIZES_SMALL},
    "hrcurve": {"g": "chart", "kind": "chart", "name": "心率曲线", "sizes": SIZES_SMALL},
    "elevcurve": {"g": "chart", "kind": "chart", "name": "海拔剖面", "sizes": SIZES_SMALL},
    "hrzones": {"g": "chart", "kind": "chart", "name": "心率区间", "sizes": SIZES_SMALL},
    "datetime": {"g": "text", "kind": "meta", "name": "日期时间", "sizes": SIZES_SMALL},
    "weather": {"g": "text", "kind": "meta", "name": "天气", "sizes": SIZES_SMALL},
    "title": {"g": "text", "kind": "title", "name": "活动名", "sizes": SIZES_SMALL},
    "caption": {"g": "text", "kind": "caption", "name": "一句话", "sizes": SIZES_SMALL},
    "brand": {"g": "text", "kind": "brand", "name": "水印", "sizes": ("sm",)},
}

# 默认模板：日期左上 / 轨迹右上 / 距离 XL / 配速·用时·爬升一行 / 水印右下
DEFAULT_WIDGETS = {
    "datetime": {"on": True, "x": 0.0593, "y": 0.052, "size": "sm", "style": "clean"},
    "track": {"on": True, "x": 0.70, "y": 0.045, "size": "md", "style": "clean"},
    "distance": {"on": True, "x": 0.0593, "y": 0.662, "size": "xl", "style": "clean"},
    "pace": {"on": True, "x": 0.0593, "y": 0.842, "size": "md", "style": "clean"},
    "duration": {"on": True, "x": 0.3704, "y": 0.842, "size": "md", "style": "clean"},
    "elevation": {"on": True, "x": 0.648, "y": 0.842, "size": "md", "style": "clean"},
    "brand": {"on": True, "x": 0.745, "y": 0.94, "size": "sm", "style": "clean"},
    "hr": {"on": False, "x": 0.73, "y": 0.7, "size": "md", "style": "clean"},
    "calories": {"on": False, "x": 0.73, "y": 0.78, "size": "md", "style": "clean"},
    "cadence": {"on": False, "x": 0.73, "y": 0.86, "size": "md", "style": "clean"},
    "load": {"on": False, "x": 0.06, "y": 0.94, "size": "sm", "style": "clean"},
    "title": {"on": False, "x": 0.0593, "y": 0.12, "size": "lg", "style": "clean"},
    "weather": {"on": False, "x": 0.0593, "y": 0.108, "size": "sm", "style": "clean"},
    "caption": {"on": False, "x": 0.0593, "y": 0.6, "size": "md", "style": "clean"},
    "pacecurve": {"on": False, "x": 0.63, "y": 0.4, "size": "md", "style": "clean"},
    "hrcurve": {"on": False, "x": 0.63, "y": 0.55, "size": "md", "style": "clean"},
    "elevcurve": {"on": False, "x": 0.63, "y": 0.7, "size": "md", "style": "clean"},
    "hrzones": {"on": False, "x": 0.0593, "y": 0.45, "size": "md", "style": "clean"},
}

def _tpl_widgets(over: dict) -> dict:
    """模板只写用到的组件（x, y, size[, style]）；其余沿用默认坐标但关闭。"""
    out = {}
    for k in WIDGET_ORDER:
        base = copy.deepcopy(DEFAULT_WIDGETS.get(k) or {
            "on": False, "x": 0.06, "y": 0.1,
            "size": WIDGETS[k]["sizes"][0], "style": "clean"})
        base["on"] = False
        base["style"] = "clean"
        if k in over:
            got = over[k]
            base.update({"on": True, "x": got[0], "y": got[1], "size": got[2],
                         "style": got[3] if len(got) > 3 else "clean"})
            if WIDGETS[k]["kind"] in ("meta", "brand") or base["size"] not in WIDGETS[k]["sizes"]:
                base["style"] = "clean"
        out[k] = base
    return out


# 模板：只决定组件排布与蒙版（底图/裁切/文字不跟着换）。第一套即默认模板。
TEMPLATES = [
    {"id": "classic", "name": "经典", "scrim": "auto",
     "desc": "日期与轨迹在上、距离大字在下：最稳妥的默认排布",
     "widgets": copy.deepcopy(DEFAULT_WIDGETS)},
    {"id": "morning", "name": "晨跑日常", "scrim": "soft",
     "desc": "留白清爽：天气 + 大距离 + 配速/用时/步频",
     "widgets": _tpl_widgets({
         "datetime": (0.0593, 0.049, "sm"),
         "weather": (0.0593, 0.081, "sm"),
         "distance": (0.0593, 0.665, "lg"),
         "pace": (0.0593, 0.795, "md"),
         "duration": (0.3704, 0.795, "md"),
         "cadence": (0.66, 0.795, "md"),
         "brand": (0.745, 0.94, "sm"),
     })},
    {"id": "race", "name": "比赛日", "scrim": "dark",
     "desc": "活动名 + 超大距离 + 玻璃数据牌 + 配速曲线",
     "widgets": _tpl_widgets({
         "datetime": (0.0593, 0.045, "sm"),
         "title": (0.0593, 0.086, "lg"),
         "distance": (0.0593, 0.415, "xl"),
         "pace": (0.0593, 0.60, "md", "glass"),
         "duration": (0.36, 0.60, "md", "glass"),
         "elevation": (0.63, 0.60, "md", "glass"),
         "hr": (0.0593, 0.735, "md", "glass"),
         "pacecurve": (0.36, 0.735, "md", "glass"),
         "brand": (0.745, 0.94, "sm"),
     })},
    {"id": "trail", "name": "越野爬升", "scrim": "auto",
     "desc": "累计爬升大号 + 海拔剖面主图 + 轨迹与平均心率",
     "widgets": _tpl_widgets({
         "datetime": (0.0593, 0.045, "sm"),
         "track": (0.70, 0.04, "md"),
         "elevation": (0.0593, 0.44, "xl"),
         "pace": (0.0593, 0.625, "md"),
         "duration": (0.3704, 0.625, "md"),
         "hr": (0.648, 0.625, "md"),
         "elevcurve": (0.0593, 0.715, "lg", "glass"),
         "brand": (0.745, 0.94, "sm"),
     })},
]
_TEMPLATE_IDS = tuple(t["id"] for t in TEMPLATES)

_FILE_RE = re.compile(r"^[A-Za-z0-9_-]{1,56}\.jpg$")
_MAX_PHOTO = 12 * 1024 * 1024


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def _clamp(v, lo, hi, default=0.0):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if x != x:                     # NaN
        return default
    return max(lo, min(hi, x))


# ---------------------------------------------------------------- 布局
def default_layout(row: dict | None = None) -> dict:
    title = str((row or {}).get("name") or "").strip()[:40]
    return {
        "v": SCHEMA_V, "canvas": CANVAS,
        "photo": {"file": "", "cx": 0.5, "cy": 0.5, "zoom": 1.12,
                  "ar": 1.0, "scrim": "auto"},
        "widgets": copy.deepcopy(DEFAULT_WIDGETS),
        "text": {"title": title, "caption": ""},
        "holo": HC.normalize_params(None),
    }


def normalize_layout(raw, base: dict | None = None) -> dict:
    """把任意来源的布局收成合法结构：枚举回退、坐标夹紧、未知 key 丢弃。"""
    out = copy.deepcopy(base if isinstance(base, dict) else default_layout())
    if not isinstance(raw, dict):
        return out
    ph_raw = raw.get("photo")
    if isinstance(ph_raw, dict):
        ph = out["photo"]
        f = str(ph_raw.get("file") or "")
        if _FILE_RE.fullmatch(f):
            ph["file"] = f
        ph["cx"] = _clamp(ph_raw.get("cx"), 0.0, 1.0, ph.get("cx", 0.5))
        ph["cy"] = _clamp(ph_raw.get("cy"), 0.0, 1.0, ph.get("cy", 0.5))
        ph["zoom"] = _clamp(ph_raw.get("zoom"), 1.0, 2.6, ph.get("zoom", 1.12))
        ph["ar"] = _clamp(ph_raw.get("ar"), 0.2, 5.0, ph.get("ar", 1.0))
        sc = str(ph_raw.get("scrim") or "")
        if sc in SCRIMS:
            ph["scrim"] = sc
    w_raw = raw.get("widgets")
    if isinstance(w_raw, dict):
        for k, meta in WIDGETS.items():
            got = w_raw.get(k)
            if not isinstance(got, dict):
                continue
            w = out["widgets"].setdefault(
                k, {"on": False, "x": 0.06, "y": 0.1,
                    "size": meta["sizes"][0], "style": "clean"})
            w["on"] = bool(got.get("on"))
            w["x"] = _clamp(got.get("x"), 0.0, 1.0, w.get("x", 0.06))
            w["y"] = _clamp(got.get("y"), 0.0, 1.0, w.get("y", 0.1))
            sz = str(got.get("size") or "")
            if sz in meta["sizes"]:
                w["size"] = sz
            stl = str(got.get("style") or "")
            if stl in STYLES and meta["kind"] not in ("meta", "brand"):
                w["style"] = stl
            else:
                w["style"] = "clean"
    tx_raw = raw.get("text")
    if isinstance(tx_raw, dict):
        if "title" in tx_raw:
            out["text"]["title"] = str(tx_raw.get("title") or "").strip()[:40]
        if "caption" in tx_raw:
            out["text"]["caption"] = str(tx_raw.get("caption") or "").strip()[:40]
    h_raw = raw.get("holo")
    if isinstance(h_raw, dict):
        out["holo"] = HC.normalize_params(h_raw, on=bool(h_raw.get("on")))
    out["v"] = SCHEMA_V
    out["canvas"] = CANVAS
    return out


# ---------------------------------------------------------------- 模板
_TPL_MAX = 10                 # 自定义模板上限
_TPL_NAME_MAX = 12
_TPL_ID_RE = re.compile(r"^u[0-9a-f]{8}$")


def _all_templates(home=None) -> list:
    """内置 4 套 + 全息投影 + 本机存的自定义模板（id 形如 u<8位hex>，user=True）。"""
    out = [{"id": t["id"], "name": t["name"], "desc": t["desc"],
            "scrim": t["scrim"], "widgets": t["widgets"], "user": False}
           for t in TEMPLATES]
    out.append({"id": HC.TEMPLATE["id"], "name": HC.TEMPLATE["name"],
                "desc": HC.TEMPLATE["desc"], "scrim": HC.TEMPLATE["scrim"],
                "widgets": None, "holo": True, "user": False})
    for u in load_user_templates(home):
        on = sum(1 for w in u["widgets"].values() if w.get("on"))
        out.append({"id": u["id"], "name": u["name"],
                    "desc": f"自定义 · {on} 个组件",
                    "scrim": u["scrim"], "widgets": u["widgets"], "user": True})
    return out


def templates_meta(home=None) -> list:
    return [{"id": t["id"], "name": t["name"], "desc": t["desc"],
             "user": bool(t["user"])}
            for t in _all_templates(home)]


def _find_template(tpl_id: str, home=None) -> dict | None:
    return next((t for t in _all_templates(home) if t["id"] == tpl_id), None)


def template_layout(tpl_id: str, row: dict | None = None,
                    home=None) -> dict | None:
    t = _find_template(str(tpl_id or ""), home)
    if t is None:
        return None
    lay = default_layout(row)
    if t.get("holo"):
        lay["photo"]["scrim"] = "none"
        lay["holo"] = HC.normalize_params(None, on=True)
        return lay
    lay["widgets"] = copy.deepcopy(t["widgets"])
    lay["photo"]["scrim"] = t["scrim"]
    return lay


def with_template(tpl_id: str, row: dict | None = None,
                  keep: dict | None = None, home=None) -> dict | None:
    """套模板：只换组件排布与蒙版；保留底图/裁切与文字（keep 为当前布局）。"""
    lay = template_layout(tpl_id, row, home)
    if lay is None:
        return None
    if isinstance(keep, dict):
        old = normalize_layout(keep, lay)
        ph, oph = lay["photo"], old["photo"]
        for k in ("file", "cx", "cy", "zoom", "ar"):
            ph[k] = oph.get(k, ph[k])
        lay["text"] = dict(old.get("text") or lay["text"])
    return lay


def _same_widgets(a: dict, b: dict, tol: float = 1e-4) -> bool:
    for k in WIDGET_ORDER:
        x = a.get(k) or {}
        y = b.get(k) or {}
        if bool(x.get("on")) != bool(y.get("on")):
            return False
        if not x.get("on"):
            continue
        for f in ("x", "y"):
            if abs(float(x.get(f) or 0) - float(y.get(f) or 0)) > tol:
                return False
        if x.get("size") != y.get("size"):
            return False
        if (x.get("style") or "clean") != (y.get("style") or "clean"):
            return False
    return True


def match_template(layout, row: dict | None = None, home=None) -> str:
    """当前布局正好等于哪套模板（只看开着的组件与蒙版）；都不是返回空串。"""
    lay = normalize_layout(layout, default_layout(row) if row else None)
    if HC.is_holo(lay):
        return HC.TEMPLATE["id"]
    sc = lay["photo"].get("scrim")
    # 内置优先：自定义模板保存时不许与内置完全一样，所以不会歧义
    for t in _all_templates(home):
        if t.get("holo"):
            continue
        if sc == t["scrim"] and _same_widgets(lay["widgets"], t["widgets"]):
            return t["id"]
    return ""


def _tpl_name(name) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip())[:_TPL_NAME_MAX]


# ---------------------------------------------------------------- 存储
def home_dir(home=None) -> Path:
    if home is not None:
        return Path(home)
    env = os.environ.get("GARMIN_HOME")
    return Path(env).expanduser() if env else Path(__file__).resolve().parent.parent


def _safe_aid(aid) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]", "_", str(aid or "").strip())
    return (s or "act")[:40]


def _read_json(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except Exception:              # noqa: BLE001
        return None


def _write_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _default_path(home: Path) -> Path:
    return home / "data" / "photo_share.json"


def _layout_path(home: Path, aid: str) -> Path:
    return home / "data" / "photo_share" / f"{_safe_aid(aid)}.json"


def photo_dir(home: Path) -> Path:
    return home / "data" / "photos" / "share"


def load_layout(home, aid, row: dict | None = None) -> dict:
    base = default_layout(row)
    g = _read_json(_default_path(Path(home)))
    if g:
        base = normalize_layout(g, base)
        base["photo"]["file"] = ""          # 全局默认只带排布，不带照片
        base["text"] = {"title": str((row or {}).get("name") or "").strip()[:40],
                        "caption": ""}
    p = _read_json(_layout_path(Path(home), aid))
    if p:
        # 草稿覆盖：照片/组件/文字都在草稿里；缺字段沿用全局默认（不含照片）
        base = normalize_layout(p, base)
    return base


def save_layout(home, aid, layout, row: dict | None = None) -> dict:
    out = normalize_layout(layout)
    _write_json(_layout_path(Path(home), aid), out)
    return out


def save_default(home, layout) -> dict:
    out = normalize_layout(layout)
    slim = {"v": SCHEMA_V, "canvas": CANVAS,
            "photo": {"scrim": out["photo"]["scrim"]},
            "widgets": out["widgets"],
            "text": {"title": "", "caption": ""},
            "holo": HC.normalize_params(None)}
    _write_json(_default_path(Path(home)), slim)
    return slim


# ---------------------------------------------------------------- 自定义模板（本机）
def _user_tpl_path(home: Path) -> Path:
    return Path(home) / "data" / "photo_share_templates.json"


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def load_user_templates(home=None) -> list:
    """读自定义模板；每条都过一遍规范化（枚举回退、坐标夹紧、坏条目丢弃）。"""
    d = _read_json(_user_tpl_path(home_dir(home))) or {}
    raw = d.get("items") if isinstance(d.get("items"), list) else []
    out = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        tid = str(it.get("id") or "")
        nm = _tpl_name(it.get("name"))
        if not _TPL_ID_RE.fullmatch(tid) or not nm:
            continue
        lay = normalize_layout({"widgets": it.get("widgets"),
                                "photo": {"scrim": it.get("scrim")}})
        out.append({"id": tid, "name": nm, "scrim": lay["photo"]["scrim"],
                    "widgets": lay["widgets"], "at": str(it.get("at") or "")[:10]})
        if len(out) >= _TPL_MAX:
            break
    return out


def _write_user_templates(home, items) -> None:
    _write_json(_user_tpl_path(home_dir(home)),
                {"v": 1, "items": list(items)[:_TPL_MAX]})


def save_user_template(home, name, layout) -> dict:
    """把当前排布存成自定义模板（只存组件+蒙版，不含照片/文字）。

    同名 → 覆盖该模板的排布；排布与已有自定义模板相同 → 只改名；
    与内置模板完全一样 → 拒绝（不用另存）。
    """
    nm = _tpl_name(name)
    if not nm:
        return {"ok": False, "error": "先给模板起个名字（12 字内）"}
    if not isinstance(layout, dict):
        return {"ok": False, "error": "缺少布局"}
    lay = normalize_layout(layout)
    if HC.is_holo(lay):
        return {"ok": False, "error": "全息投影模板不支持另存为自定义模板"}
    widgets, scrim = lay["widgets"], lay["photo"]["scrim"]
    for b in TEMPLATES:
        if scrim == b["scrim"] and _same_widgets(widgets, b["widgets"]):
            return {"ok": False, "error": f"这套排布和内置「{b['name']}」完全一样，调整后再存"}
    items = load_user_templates(home)
    same = next((t for t in items if t["name"] == nm), None)
    dup = next((t for t in items if t["scrim"] == scrim
                and _same_widgets(t["widgets"], widgets)), None)
    updated = False
    if same:
        same.update({"widgets": widgets, "scrim": scrim, "at": _today()})
        tgt, updated = same, True
    elif dup:
        dup.update({"name": nm, "at": _today()})
        tgt, updated = dup, True
    else:
        if len(items) >= _TPL_MAX:
            return {"ok": False,
                    "error": f"最多存 {_TPL_MAX} 个自定义模板，先删掉不用的"}
        seed = f"{nm}|{scrim}|{time.time()}"
        tid = "u" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:8]
        while any(t["id"] == tid for t in items):
            tid = "u" + hashlib.md5((tid + seed).encode("utf-8")).hexdigest()[:8]
        tgt = {"id": tid, "name": nm, "scrim": scrim,
               "widgets": widgets, "at": _today()}
        items.append(tgt)
    _write_user_templates(home, items)
    return {"ok": True, "id": tgt["id"], "name": tgt["name"],
            "updated": updated, "items": len(items)}


def rename_user_template(home, tid, name) -> dict:
    nm = _tpl_name(name)
    if not nm:
        return {"ok": False, "error": "模板名不能为空（12 字内）"}
    items = load_user_templates(home)
    t = next((x for x in items if x["id"] == str(tid or "")), None)
    if t is None:
        return {"ok": False, "error": "没有这个自定义模板"}
    if any(x["id"] != t["id"] and x["name"] == nm for x in items):
        return {"ok": False, "error": f"已有同名模板「{nm}」"}
    t["name"] = nm
    _write_user_templates(home, items)
    return {"ok": True, "id": t["id"], "name": nm, "items": len(items)}


def delete_user_template(home, tid) -> dict:
    items = load_user_templates(home)
    keep = [x for x in items if x["id"] != str(tid or "")]
    if len(keep) == len(items):
        return {"ok": False, "error": "没有这个自定义模板"}
    _write_user_templates(home, keep)
    return {"ok": True, "id": str(tid), "items": len(keep)}


def _jpeg_size(data: bytes) -> tuple[int, int]:
    """从 JPEG 的 SOF 段读宽高（纯标准库）。"""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return 0, 0
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        mk = data[i + 1]
        if mk in (0xD8, 0xD9):
            i += 2
            continue
        if mk == 0xFF:
            i += 1
            continue
        ln = int.from_bytes(data[i + 2:i + 4], "big")
        if ln < 2:
            break
        if mk in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                  0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return w, h
        i += 2 + ln
    return 0, 0


def save_photo(home, aid, data: bytes, w: int = 0, h: int = 0) -> dict:
    """存一张派生的底图（App/编辑器端已用 canvas 转好向、缩到 2048、去 EXIF）。"""
    if not data or len(data) < 512 or len(data) > _MAX_PHOTO:
        return {"ok": False, "error": "照片为空或过大（上限 12 MB）"}
    if data[:2] != b"\xff\xd8":
        return {"ok": False, "error": "只收 JPEG：换一张照片，或截屏后再试"}
    digest = hashlib.md5(data).hexdigest()[:8]
    name = f"{_safe_aid(aid)}-{digest}.jpg"
    dst = photo_dir(Path(home)) / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        tmp = dst.with_suffix(".jpg.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
    jw, jh = _jpeg_size(data)
    if not (jw and jh):
        jw = int(w or 0)
        jh = int(h or 0)
    if not (jw and jh):
        return {"ok": False, "error": "读不出照片尺寸，换一张试试"}
    return {"ok": True, "file": name, "url": f"/photo-share/photo/{name}",
            "w": jw, "h": jh, "ar": round(jw / jh, 4)}


def photo_path(home, name: str) -> Path | None:
    if not _FILE_RE.fullmatch(str(name or "")):
        return None
    base = photo_dir(Path(home)).resolve()
    p = (base / name).resolve()
    try:
        p.relative_to(base)
    except ValueError:
        return None
    return p if p.is_file() else None


def photo_geom(ar: float, cx: float, cy: float, zoom: float):
    """返回 (w, h, left, top)：与编辑器 JS 同一套公式，并夹紧不露白。"""
    ar = _clamp(ar, 0.2, 5.0, 1.0)
    zoom = _clamp(zoom, 1.0, 2.6, 1.12)
    w0 = max(W, H * ar)
    h0 = w0 / ar
    w, h = w0 * zoom, h0 * zoom
    cx = _clamp(cx, 0.0, 1.0, 0.5)
    cy = _clamp(cy, 0.0, 1.0, 0.5)
    min_x, max_x = min(0.5, (W / 2) / w), max(0.5, 1 - (W / 2) / w)
    min_y, max_y = min(0.5, (H / 2) / h), max(0.5, 1 - (H / 2) / h)
    cx = min(max_x, max(min_x, cx))
    cy = min(max_y, max(min_y, cy))
    return w, h, W / 2 - cx * w, H / 2 - cy * h


# ---------------------------------------------------------------- 组件渲染
def _fmt2(v) -> str:
    return f"{v:.1f}"


def chart_svg(key: str, f: dict) -> str:
    """返回组件内部的 SVG / 柱条 HTML（不含标签）。"""
    charts = f.get("charts") or {}
    if key == "track":
        pts = charts.get("track") or []
        if len(pts) < 2:
            return ""
        try:
            from .activity import project

            # 轨迹点太多时抽稀，HTML 别太重；首尾一定保留
            step = max(1, len(pts) // 120)
            keep = pts[::step]
            if keep[-1] != pts[-1]:
                keep.append(pts[-1])
            xy = project(keep, 260, 240, pad=14)
        except Exception:          # noqa: BLE001
            return ""
        if len(xy) < 2:
            return ""
        d = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
        sx, sy = xy[0]
        ex, ey = xy[-1]
        return (
            '<svg viewBox="0 0 260 240" width="100%" height="100%" '
            'xmlns="http://www.w3.org/2000/svg">'
            f'<path d="{d}" fill="none" stroke="rgba(0,0,0,.22)" '
            'stroke-width="16" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="{d}" fill="none" stroke="rgba(255,255,255,.96)" '
            'stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="10" fill="#fff"/>'
            f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="17" fill="none" '
            'stroke="rgba(255,255,255,.34)" stroke-width="4"/>'
            f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="11" fill="#FFC66B"/>'
            f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="21" '
            'fill="rgba(255,198,107,.26)"/>'
            '</svg>'
        )
    if key == "hrzones":
        zones = charts.get("zones") or []
        total = sum(zones) or 0
        if total <= 0:
            return ""
        colors = ("#38BDF8", "#34D399", "#FBBF24", "#FB923C", "#F87171")
        bars = "".join(
            f'<i style="width:{z / total * 100:.2f}%;background:{colors[i]}"></i>'
            for i, z in enumerate(zones[:5]) if z > 0)
        return '<div class="cbar">' + bars + '</div>'

    kind = {"pacecurve": "pace", "hrcurve": "hr", "elevcurve": "elev"}.get(key)
    vals = charts.get(kind or "") or []
    if len(vals) < 4:
        return ""
    lo, hi = min(vals), max(vals)
    if hi - lo <= 1e-9:
        return ""
    cw, ch = 340, 104
    pts = []
    m = len(vals)
    for i, v in enumerate(vals):
        x = i * cw / max(1, m - 1)
        # 配速：越小越快 → 画在上方；心率/海拔：越大越高
        n = ((hi - v) / (hi - lo)) if kind == "pace" else ((v - lo) / (hi - lo))
        y = ch - n * (ch - 8) - 4
        pts.append((x, y))
    line = "M " + " L ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = line + f" L{cw} {ch} L0 {ch} Z"
    col = "#FFC66B" if kind == "hr" else "#FFFFFF"
    gid = "g_" + key
    return (
        f'<svg viewBox="0 0 {cw} {ch}" width="100%" height="100%" '
        'xmlns="http://www.w3.org/2000/svg">'
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{col}" stop-opacity=".26"/>'
        f'<stop offset="100%" stop-color="{col}" stop-opacity="0"/>'
        '</linearGradient></defs>'
        f'<path d="{area}" fill="url(#{gid})"/>'
        f'<path d="{line}" fill="none" stroke="{col}" stroke-width="5" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{pts[-1][0]:.1f}" cy="{pts[-1][1]:.1f}" r="5" '
        f'fill="{col}"/>'
        '</svg>'
    )


def chart_width(key: str, size: str) -> int:
    if key == "track":
        return {"sm": 200, "md": 270, "lg": 340}.get(size, 270)
    if key == "hrzones":
        return {"sm": 280, "md": 360, "lg": 440}.get(size, 360)
    return {"sm": 260, "md": 340, "lg": 420}.get(size, 340)


def widget_inner(key: str, wstate: dict | None, f: dict,
                 text: dict | None = None) -> str:
    """一个组件的内部 HTML（编辑器与成图同一份）。不可用/空文字返回 ""。"""
    meta = WIDGETS[key]
    if not (f.get("avail") or {}).get(key):
        return ""
    kind = meta["kind"]
    if kind == "num":
        v = (f.get("values") or {}).get(key) or {}
        unit = (f'<span class="unit">{esc(v.get("unit"))}</span>'
                if v.get("unit") else "")
        return (f'<div class="lab">{esc(v.get("label"))}</div>'
                f'<div class="val">{esc(v.get("value"))}{unit}</div>')
    if kind == "chart":
        body = chart_svg(key, f)
        if not body:
            return ""
        if key in ("hrzones", "track"):
            lab = "心率区间" if key == "hrzones" else ""
        else:
            lab = meta["name"]
        return ((f'<div class="lab">{esc(lab)}</div>' if lab else "")
                + f'<div class="cbox">{body}</div>')
    if kind == "meta":
        t = str((f.get("text") or {}).get(key) or "")
        if not t:
            return ""
        if key == "weather":
            return f'<span class="wtxt">{esc(t)}</span>'
        return f'<span class="dot"></span><span>{esc(t)}</span>'
    if kind == "title":
        t = str((text or {}).get("title") or (f.get("text") or {}).get("title") or "")
        return f'<span class="txt" data-edit="title">{esc(t)}</span>' if t else ""
    if kind == "caption":
        t = str((text or {}).get("caption") or "")
        return f'<span class="txt" data-edit="caption">{esc(t)}</span>' if t else ""
    if kind == "brand":
        return '<span class="bm"></span><b>RunnerCoach</b>'
    return ""


# 画布与组件样式：编辑器与成图共用（改动需同步 docs/照片叠底分享图设计.md）
CANVAS_CSS = r"""
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
.page{position:relative;width:1080px;height:1350px;overflow:hidden;background:#0B1018;
  color:#fff;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
img.photo{position:absolute;left:0;top:0;display:block;pointer-events:none;user-select:none}
.scrim{position:absolute;inset:0;pointer-events:none}
.scrim.auto{background:
  linear-gradient(180deg,rgba(4,8,14,.46) 0%,rgba(4,8,14,0) 24%,rgba(4,8,14,0) 50%,rgba(4,8,14,.74) 82%,rgba(4,8,14,.9) 100%),
  radial-gradient(120% 95% at 50% 38%,rgba(4,8,14,0) 46%,rgba(4,8,14,.34) 100%)}
.scrim.soft{background:
  linear-gradient(180deg,rgba(4,8,14,.2) 0%,rgba(4,8,14,0) 34%,rgba(4,8,14,.52) 100%)}
.scrim.dark{background:
  linear-gradient(180deg,rgba(4,8,14,.5) 0%,rgba(4,8,14,.12) 34%,rgba(4,8,14,.86) 100%),
  radial-gradient(105% 85% at 50% 42%,rgba(4,8,14,0) 36%,rgba(4,8,14,.62) 100%)}
.scrim.none{background:none}
.widgets{position:absolute;inset:0}
.holo{position:absolute;inset:0;pointer-events:none;z-index:2}
.holo svg{display:block;width:1080px;height:1350px}
.w{position:absolute;color:#fff;
  text-shadow:0 2px 26px rgba(0,0,0,.55),0 1px 2px rgba(0,0,0,.35);
  --lab:27px;--val:64px;--unit:.34em}
.w.style-glass{background:rgba(9,13,19,.46);border:1px solid rgba(255,255,255,.16);
  border-radius:30px;padding:18px 26px 20px;
  -webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);
  text-shadow:0 1px 10px rgba(0,0,0,.35);box-shadow:0 14px 44px rgba(0,0,0,.28)}
.w .lab{font-size:var(--lab);font-weight:500;letter-spacing:.08em;opacity:.8;
  margin-bottom:6px;white-space:nowrap}
.w .val{font-size:var(--val);font-weight:650;letter-spacing:-.035em;line-height:.98;
  font-variant-numeric:tabular-nums;white-space:nowrap;display:flex;align-items:baseline}
.w .val .unit{font-size:var(--unit);font-weight:500;letter-spacing:0;opacity:.82;
  margin-left:12px;font-family:inherit}
.size-sm{--lab:24px;--val:46px}
.size-md{--lab:26px;--val:66px}
.size-lg{--lab:28px;--val:104px}
.size-xl{--lab:29px;--val:172px}
.size-xl .lab{margin-bottom:10px}
.w-chart svg{display:block;width:100%;height:auto;overflow:visible;
  filter:drop-shadow(0 2px 12px rgba(0,0,0,.35))}
.w-chart .cbar{display:flex;height:20px;border-radius:999px;overflow:hidden;margin-top:12px}
.size-sm .cbar{height:16px}
.w-chart .cbar i{display:block;height:100%}
.w-meta{font-size:27px;font-weight:500;letter-spacing:.04em;opacity:.92;
  display:flex;align-items:center;gap:12px;white-space:nowrap}
.size-sm.w-meta{font-size:24px}
.size-lg.w-meta{font-size:34px}
.w-meta .dot{width:9px;height:9px;border-radius:50%;background:#FFC66B;
  box-shadow:0 0 14px rgba(255,198,107,.7);flex:0 0 auto}
.w-meta .wtxt{font-size:25px;opacity:.86;letter-spacing:.05em}
.w-title .txt{font-size:50px;font-weight:600;letter-spacing:-.01em;line-height:1.25;
  display:block;white-space:nowrap}
.w-title.size-md .txt{font-size:38px}
.w-title.size-sm .txt{font-size:30px}
.w-caption .txt{font-size:32px;font-weight:500;line-height:1.5;letter-spacing:.01em;
  display:block;max-width:640px;opacity:.94}
.w-caption.size-lg .txt{font-size:38px}
.w-caption.size-sm .txt{font-size:26px}
.w-brand{display:flex;align-items:center;gap:12px;opacity:.94}
.w-brand .bm{width:26px;height:26px;border-radius:50%;border:2.5px solid #fff;
  position:relative;flex:0 0 auto}
.w-brand .bm::after{content:"";position:absolute;left:50%;top:50%;width:9px;height:9px;
  margin:-4.5px 0 0 -4.5px;border-radius:50%;background:#FFC66B}
.w-brand b{font-size:24px;font-weight:650;letter-spacing:.06em}
"""


def _widget_html(key: str, st: dict, f: dict, text: dict) -> str:
    inner = widget_inner(key, st, f, text)
    if not inner:
        return ""
    meta = WIDGETS[key]
    kind_cls = {"num": "w-num", "chart": "w-chart", "meta": "w-meta",
                "title": "w-title", "caption": "w-caption",
                "brand": "w-brand"}[meta["kind"]]
    size = st.get("size") if st.get("size") in meta["sizes"] else meta["sizes"][0]
    style = st.get("style") if (st.get("style") in STYLES
                                and meta["kind"] not in ("meta", "brand")) else "clean"
    x = _clamp(st.get("x"), 0, 1, 0) * W
    y = _clamp(st.get("y"), 0, 1, 0) * H
    width = (f'width:{chart_width(key, size)}px;' if meta["kind"] == "chart" else "")
    extra = " plain" if key == "weather" else ""
    return (f'<div class="w {kind_cls}{extra} c-{key} size-{size} style-{style}" '
            f'style="left:{x:.1f}px;top:{y:.1f}px;{width}">{inner}</div>')


def build_page(row: dict, detail: dict | None, layout: dict,
               photo_url: str = "", *, privacy: str = "none",
               facts: dict | None = None) -> str:
    """画布内层 HTML（含 <img>/蒙版/组件），编辑器与成图共用。"""
    mode = PV.normalize(privacy)
    layout = normalize_layout(layout)
    f = facts if isinstance(facts, dict) and facts.get("privacy") == mode \
        else actfacts.facts(row, detail, privacy=mode)
    ph = layout["photo"]
    photo_html = ""
    if photo_url and ph.get("file"):
        w, h, left, top = photo_geom(ph.get("ar") or 1.0, ph.get("cx") or 0.5,
                                     ph.get("cy") or 0.5, ph.get("zoom") or 1.12)
        photo_html = (f'<img class="photo" alt="" draggable="false" '
                      f'src="{esc(photo_url)}" '
                      f'style="width:{w:.1f}px;height:{h:.1f}px;'
                      f'left:{left:.1f}px;top:{top:.1f}px">')
    if HC.is_holo(layout):
        return photo_html + HC.overlay_html(f, layout.get("holo"))
    scrim = ph.get("scrim") if ph.get("scrim") in SCRIMS else "auto"
    parts = []
    for key in WIDGET_ORDER:
        st = (layout.get("widgets") or {}).get(key) or {}
        if not st.get("on"):
            continue
        h = _widget_html(key, st, f, layout.get("text") or {})
        if h:
            parts.append(h)
    return (photo_html
            + f'<div class="scrim {scrim}"></div>'
            + '<div class="widgets">' + "".join(parts) + '</div>')


def build_html(row: dict, detail: dict | None, layout: dict,
               photo_url: str = "", *, privacy: str = "none") -> str:
    """确定性成图 HTML（无编辑器 UI / 无交互 JS），交给离屏 WebView 截图。"""
    from .exportspec import probe as _export_probe

    mode = PV.normalize(privacy)
    f = actfacts.facts(row, detail, privacy=mode)
    page = build_page(row, detail, layout, photo_url, privacy=mode, facts=f)
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=1080,initial-scale=1,viewport-fit=cover">'
        f'<style>{CANVAS_CSS}'
        f'html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden;background:{BG}}}'
        '</style></head><body>'
        f'<div class="page" data-gc-canvas data-gc-privacy="{mode}">{page}</div>'
        f'{_export_probe()}</body></html>'
    )


# ---------------------------------------------------------------- 编辑器载荷
def editor_payload(row: dict, detail: dict | None, layout: dict,
                   *, privacy: str = "none", photo_url: str = "",
                   home=None) -> dict:
    """给编辑器页注入的一份 JSON：布局 + 组件内部 HTML + 可用性 + 说明。"""
    mode = PV.normalize(privacy)
    layout = normalize_layout(layout)
    f = actfacts.facts(row, detail, privacy=mode)
    inner = {k: widget_inner(k, layout["widgets"].get(k), f, layout.get("text"))
             for k in WIDGET_ORDER}
    defs = {k: {"name": m["name"], "group": m["g"], "kind": m["kind"],
                "sizes": list(m["sizes"]),
                "styleable": m["kind"] not in ("meta", "brand"),
                "editable": k in ("title", "caption")}
            for k, m in WIDGETS.items()}
    note = ""
    if not detail:
        note = "没取到活动明细：轨迹与曲线暂不可用。退出后重新打开活动图同步一次再试。"
    return {
        "layout": layout,
        "inner": inner,
        "avail": f["avail"],
        "defs": defs,
        "order": list(WIDGET_ORDER),
        "templates": templates_meta(home),
        "template": match_template(layout, row, home),
        "privacy": mode,
        "privacyNote": PV.note(mode, f.get("mask") or {}),
        "photoUrl": photo_url,
        "notice": note,
        "holoHtml": (HC.overlay_html(f, layout.get("holo"))
                     if HC.is_holo(layout) else ""),
    }


def holo_update(row: dict, detail: dict | None, params: dict,
                *, privacy: str = "none") -> dict:
    """全息模板调形态/切脱敏档位后重算叠加层 SVG（不落盘；保存仍走 layout）。"""
    mode = PV.normalize(privacy)
    f = actfacts.facts(row, detail, privacy=mode)
    out = HC.normalize_params(params, on=True)
    return {"ok": True, "holoHtml": HC.overlay_html(f, out)}


def widgets_payload(row: dict, detail: dict | None, layout: dict,
                    *, privacy: str = "none") -> dict:
    """切换脱敏档位时只更新组件 HTML / 可用性（不重载整页）。"""
    mode = PV.normalize(privacy)
    layout = normalize_layout(layout)
    f = actfacts.facts(row, detail, privacy=mode)
    inner = {k: widget_inner(k, layout["widgets"].get(k), f, layout.get("text"))
             for k in WIDGET_ORDER}
    return {"ok": True, "inner": inner, "avail": f["avail"],
            "privacy": mode, "privacyNote": PV.note(mode, f.get("mask") or {}),
            "holoHtml": (HC.overlay_html(f, layout.get("holo"))
                         if HC.is_holo(layout) else "")}
