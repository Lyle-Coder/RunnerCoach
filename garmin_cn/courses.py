# -*- coding: utf-8 -*-
"""赛事赛道（GPX）：拿到、验一遍、存下来。

为什么要有这一层
----------------
平行赛要跑真实赛道。路跑只要距离和爬升就够了（城市马拉松爬升往往 <150 m，
对「上坡掉速」几乎无影响）；**越野必须有真轨迹**——爬升总量、垭口位置、
下坡比例全在轨迹里，凭空生成一条，跑过这场的人一眼就能看出来是假的。

三条来源，按可靠性排
--------------------
``utmb``    UTMB 世界系列赛官网（`<slug>.utmb.world/races/<CODE>`）页面里直接
            挂着 ``pdf.utmb.world`` 上的**官方轨迹**（LiveTrail 导出，5000+ 点，
            带 CP 航点）。国内现在有莫干山（mogan）等分站，是最省事的一条。
``garmin``  Garmin Connect 课程：``course-service/course/gpx/<courseId>``。
            需要登录态（Cookie），且国内账号与国际站不是一套；只做**人工挂载**。
``local``   人工导入：组委会网盘、两步路导出的文件（`courses add`）。
            两步路网页端有反爬（HTTP 468）、下载要登录，所以自动抓不现实，
            但它是国内越野轨迹的主要沉淀地——留一个人工口子比装作能自动抓更诚实。

存储
----
``data/content/courses/<race_id>.gpx``  原始文件（不改写，方便以后复核）
``data/content/courses.json``           索引：来源、校验结果、声明值、指纹

校验（gate）不做「看起来对就行」
--------------------------------
1. 点数 ≥ ``MIN_POINTS``：几十个点的「轨迹」多半是手工画的两三个途经点。
2. 距离对不上声明值 ±``TOL_KM``：抓错组别（50K 抓成 100K）最常见，这一条专治。
3. 爬升对不上声明值 ±``TOL_ASC``：不同算法差 5%–15% 很正常，差一倍就是别的赛段。
4. 起终点闭合：赛事声明起终点同名却没回到原点 ⇒ 轨迹被截断了。

三项都不通过就**不入库**——宁可比实际少一场，也别让假赛道进玩法。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.request
from pathlib import Path

HOME = (Path(os.environ["GARMIN_HOME"]).expanduser()
        if os.environ.get("GARMIN_HOME") else Path(__file__).resolve().parent.parent)
CONTENT = HOME / "data" / "content"
DIR = CONTENT / "courses"                 # <race_id>.gpx
INDEX = CONTENT / "courses.json"
COOKIE_FILE = HOME / "data" / "garmin_course_cookie.txt"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
TIMEOUT = 25
SLEEP = 1.0                # 串行抓取间隔

MIN_POINTS = 100
TOL_KM = 0.15              # ±15%
TOL_ASC = 0.40             # ±40%（爬升算法差异大）

UTMB_RACES = "https://{slug}.utmb.world/races"
UTMB_RACE = "https://{slug}.utmb.world/races/{code}"
UTMB_GPX_RE = re.compile(r"https://pdf\.utmb\.world/[^\"'\s<>\\]+?\.gpx")
GARMIN_GPX = "https://connect.garmin.com/modern/proxy/course-service/course/gpx/{cid}"
RAVIT_PAGE = "https://ravit.live/en/trail/{slug}"

_ID_OK = re.compile(r"[^A-Za-z0-9_.-]")


def _rid(race_id: str) -> str:
    """race_id 进文件名前必须消毒（`../` 这种能写到目录外）。

    只挡 `/` 不够：`..` 本身在部分平台/压缩包里会被当成上级目录，一并清掉。
    """
    s = _ID_OK.sub("_", str(race_id or "").strip())
    s = s.replace("..", "_").strip("._")
    return s[:60] or "race"


# ---------------------------------------------------------------- 索引

def _load() -> dict:
    try:
        data = json.loads(INDEX.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    tmp = INDEX.with_name(INDEX.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(INDEX)


def items() -> dict:
    """race_id → 条目。"""
    got = _load().get("items")
    return got if isinstance(got, dict) else {}


def entry(race_id: str) -> dict | None:
    return items().get(str(race_id))


def _put(race_id: str, row: dict) -> dict:
    data = _load()
    got = data.get("items")
    if not isinstance(got, dict):
        got = {}
    got[str(race_id)] = row
    data.update({"version": int(data.get("version") or 0) + 1,
                 "updated": dt.date.today().isoformat(), "items": got})
    _save(data)
    return row


# ---------------------------------------------------------------- 赛事声明值

def race_of(race_id: str) -> dict:
    """从 races.json 读赛事声明值（距离/爬升/起终点名）。读不到返回 {}。"""
    try:
        from .races_fetch import OUT as _OUT

        data = json.loads(Path(_OUT).read_text(encoding="utf-8"))
    except (OSError, ValueError, ImportError):
        return {}
    for it in data.get("items") or []:
        if isinstance(it, dict) and str(it.get("id")) == str(race_id):
            return it
    return {}


def _num(v) -> float | None:
    try:
        f = float(v)
        return f if f == f and f > 0 else None   # 顺手挡掉 NaN / 0
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 校验

def gate(stats: dict, race: dict) -> tuple[bool, list[str]]:
    """轨迹统计 vs 赛事声明值。返回 (是否可用, 理由列表)。

    理由列表一条一条攒，不 early-return：一次告诉用户错在哪，比「不合格」三个
    字有用。只有「致命项」（点太少、算不出距离）才直接判死——距离/爬升偏差
    是**提示**，因为不同平台的爬升算法本来就能差 15%。
    """
    notes: list[str] = []
    fatal = False
    pts = int(stats.get("points") or 0)
    km = _num(stats.get("total_km"))
    asc = _num(stats.get("ascent_m"))
    if pts < MIN_POINTS:
        notes.append(f"只有 {pts} 个轨迹点（至少要 {MIN_POINTS} 个）")
        fatal = True
    if not km:
        notes.append("算不出距离")
        return False, notes

    want_km = _num(race.get("dist_km"))
    if want_km:
        dev = abs(km - want_km) / want_km
        if dev > TOL_KM:
            notes.append(f"距离 {km:g} km 与赛事声明 {want_km:g} km 差 "
                         f"{dev * 100:.0f}%（超过 {TOL_KM * 100:.0f}%）——大概抓错了组别")
            fatal = True
    else:
        notes.append("赛事没声明距离，跳过距离校验")

    want_asc = _num(race.get("ascent_m"))
    if want_asc and asc:
        dev = abs(asc - want_asc) / want_asc
        if dev > TOL_ASC:
            notes.append(f"爬升 {asc:g} m 与声明 {want_asc:g} m 差 {dev * 100:.0f}%"
                         f"（超过 {TOL_ASC * 100:.0f}%）")
    return not fatal, notes


def _closed_gap_km(stats: dict) -> float:
    """起终点直线距离（km）。0 表示没数据。

    越野不都是环线：**点到点赛道（A 村到 B 村）起终点本来就离得远**。所以不能
    一律要求「回到原点」——那会把真赛道判死（兴义万峰林就吃过这个亏）。只有
    偏离超过总距离的 15%（且 >2 km）才当成「轨迹被截断」。
    """
    start, end = stats.get("start"), stats.get("end")
    if not start or not end:
        return 0.0
    import math

    la1, lo1, la2, lo2 = map(math.radians, (start[0], start[1], end[0], end[1]))
    x = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(x))


# ---------------------------------------------------------------- 抓

def _get(url: str, cookie: str = "", timeout: int = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "gzip",
    })
    if cookie:
        req.add_header("Cookie", cookie)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            import gzip

            raw = gzip.decompress(raw)
    return raw


def parse_gpx_bytes(data: bytes, name: str = "course.gpx") -> dict:
    """GPX 字节 → 统计。复用 event.parse_gpx（同一套爬升滤波，别写第二份）。"""
    from . import event as E

    tmp = Path(tempfile.mkdtemp()) / name
    tmp.write_bytes(data)
    return E.parse_gpx(tmp, save=False)


# ---------------------------------------------------------------- 三个 adapter

def add(race_id: str, path_or_bytes, source: str = "local",
        note: str = "", force: bool = False, name: str = "course.gpx",
        course_name: str = "") -> dict:
    """把一份 GPX 收进来：解析 → 校验 → 存文件 + 记索引。

    校验不通过默认**不入库**（force=True 强行收，标 `ok: false` 供排查）。
    """
    if isinstance(path_or_bytes, (bytes, bytearray)):
        data = bytes(path_or_bytes)
    else:
        data = Path(path_or_bytes).read_bytes()
    if not data:
        return {"ok": False, "error": "文件是空的"}
    race = race_of(race_id)
    try:
        st = parse_gpx_bytes(data, name=name)
    except Exception as e:                      # noqa: BLE001 解析失败要能说清
        return {"ok": False, "error": f"解析失败：{e}"}

    ok, notes = gate(st, race)
    # GPX 的 <metadata><time> 是「这条路线被上传/导出」的时刻。课程没有赛事日期，
    # 这是唯一能廉价判断「是不是往年版本」的线索（佳明课程常年被复用）。
    _gtime = ""
    _mt = re.search(rb"<time>\s*(20\d{2}-\d{2}-\d{2})", data[:4000])
    if _mt:
        _gtime = _mt.group(1).decode()
        _ry = str(race.get("date") or "")[:4]
        if _ry and _gtime[:4] != _ry:
            notes.append(f"轨迹文件来自 {_gtime}，比赛是 {_ry} 年 —— "
                         f"路线可能改过，请人工确认")
    _gap = _closed_gap_km(st)
    _tot = float(st.get("total_km") or 0)
    # 路跑和越野的「正常」不一样：城市马拉松**大量是点到点**（上海 8 km、深圳 18 km
    # 的起终点分离都正常），越野多数回原点。一律卡 15% 会把上海/深圳判死。
    _gap_ok = 0.5 if _cat(race) in ("full", "half", "short") else 0.15
    if _gap and _tot and _gap > max(2.0, _tot * _gap_ok):
        ok = False
        notes.append(f"起终点相距 {_gap:.1f} km（总长 {_tot:.1f} km），轨迹可能被截断")
    elif _gap and _tot and _gap > max(0.5, _tot * 0.03):
        notes.append(f"起终点相距 {_gap:.1f} km —— 点到点赛道，正常")
    if not ok and not force:
        return {"ok": False, "error": "；".join(notes) or "校验没通过",
                "stats": {k: st.get(k) for k in ("points", "total_km", "ascent_m")}}
    if not ok and force:
        # 强收也要说清原因：批量跑的时候只看到 ok=False 会一头雾水
        notes = list(notes) + ["（校验未通过，按 --force 强行入库）"]

    DIR.mkdir(parents=True, exist_ok=True)
    dst = DIR / (_rid(race_id) + ".gpx")
    dst.write_bytes(data)
    row = {
        "race": str(race_id),
        "name": str(race.get("name") or ""),
        "date": str(race.get("date") or ""),
        "file": dst.name,
        "source": str(source or "local"),
        "note": str(note or ""),
        "points": int(st.get("points") or 0),
        "km": round(float(st.get("total_km") or 0), 2),
        "ascent_m": int(st.get("ascent_m") or 0),
        "max_ele": int(st.get("max_ele") or 0),
        "min_ele": int(st.get("min_ele") or 0),
        "declared_km": _num(race.get("dist_km")),
        "declared_ascent": _num(race.get("ascent_m")),
        "ok": bool(ok),
        "course_name": str(course_name or ""),
        "track": _thin_track(st.get("polyline") or []),
        "cps": [[str(w.get("name"))[:20], w.get("km")] for w in
                (st.get("waypoints") or [])][:24],
        "gpx_time": _gtime,
        "notes": notes,
        "sha1": hashlib.sha1(data).hexdigest()[:16],
        "size": len(data),
        "fetched_at": dt.date.today().isoformat(),
    }
    return _put(race_id, row)


def utmb_scan(slug: str, opener=None) -> dict:
    """扫一个 UTMB 分站：每个组别的 code、GPX 直链、文件名里的距离。

    一次 1+N 个请求（N = 组别数，通常 4–6），只在**手动**跑的时候用：
    结果缓存进索引的 `utmb.<slug>`，之后每日只下那一个 gpx。
    """
    go = opener or (lambda u: _get(u).decode("utf-8", "replace"))
    slug = re.sub(r"[^a-z0-9-]", "", str(slug or "").lower())
    if not slug:
        return {"ok": False, "error": "slug 不合法"}
    try:
        html = go(UTMB_RACES.format(slug=slug))
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "error": f"打不开 {slug}：{e}"}
    codes = sorted(set(re.findall(r"/races/([A-Z0-9]{2,8})\b", html or "")))
    if not codes:
        return {"ok": False, "error": f"{slug} 的 /races 里没找到组别 code"}
    out: dict = {}
    for code in codes:
        if opener is None:
            time.sleep(SLEEP)                   # 真联网才等；自检里传假 opener
        try:
            page = go(UTMB_RACE.format(slug=slug, code=code))
        except Exception:                       # noqa: BLE001 单个组别失败不影响别的
            continue
        m = UTMB_GPX_RE.search(page or "")
        if not m:
            continue
        url = m.group(0)
        km = None
        mk = re.search(r"(\d{1,3}(?:[.,]\d)?)\s*k[_\-.]", url.rsplit("/", 1)[-1], re.I)
        if mk:
            km = float(mk.group(1).replace(",", "."))
        out[code] = {"gpx": url, "km": km}
    if not out:
        return {"ok": False, "error": f"{slug} 的组别页里都没有 .gpx 链接"}
    data = _load()
    data.setdefault("utmb", {})[slug] = {"scanned_at": dt.date.today().isoformat(),
                                         "races": out}
    data["version"] = int(data.get("version") or 0) + 1
    data["updated"] = dt.date.today().isoformat()
    _save(data)
    return {"ok": True, "slug": slug, "races": out}


def utmb_fetch(race_id: str, slug: str, code: str = "", opener=None,
               force: bool = False) -> dict:
    """从一个 UTMB 分站取某一场的官方轨迹。

    先试已缓存的 `utmb.<slug>`；没有就现扫一次。
    `code` 为空按「文件名距离最接近赛事声明值」自动挑组别（跑错组别是这类
    抓取最常见的事故，所以挑完还要过 gate）。
    """
    old = entry(race_id) or {}
    if old.get("ok") and not force:
        return {"ok": True, "skipped": "已有可用轨迹", "entry": old}
    cache = (_load().get("utmb") or {}).get(slug) or {}
    races = cache.get("races") or {}
    if not races:
        sc = utmb_scan(slug, opener=opener)
        if not sc.get("ok"):
            return sc
        races = sc["races"]
    if not code:
        want = _num((race_of(race_id) or {}).get("dist_km"))
        cands = [(abs((v.get("km") or 1e9) - want), k) for k, v in races.items()
                 if v.get("km")] if want else []
        if not cands:
            return {"ok": False, "error": f"{slug} 有 {len(races)} 个组别，"
                                          f"文件名里没有距离，请显式给 --code"}
        code = min(cands)[1]
    if code not in races:
        return {"ok": False, "error": f"{slug} 没有组别 {code}（有 {sorted(races)}）"}
    url = races[code]["gpx"]
    try:
        data = (opener or _get)(url)
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "error": f"下载失败：{e}"}
    if isinstance(data, str):
        data = data.encode("utf-8")
    return add(race_id, data, source="utmb", note=f"{slug}/{code}",
               force=force, name=f"{_rid(race_id)}.gpx")


_RV_PROFILE = re.compile(
    r"profile:\$R\[\d+\]=\{maxEle:(-?\d+),minEle:(-?\d+),"
    # 收尾不能用「第一个 ]」——里面每个点都带 $R[20] 这种索引，会把数组截断
    r"points:\$R\[\d+\]=\[(.*?)\],source:")
_RV_POINT = re.compile(r"\{km:([\d.]+),ele:(-?\d+)\}")


def ravit_scan(slug: str, opener=None) -> dict:
    """读一个 RAVIT 赛道页 → 赛道元数据 + 完整剖面。

    RAVIT（ravit.live）是法语系的越野赛数据库，国内越野覆盖意外地好（宁海
    100 英里、深圳 100、从化 100、司马台 100、阳朔、兴文、余姚四明山…）。
    页面是普通 HTML，**不设 WAF**，所以能自动读。

    拿不到 GPX 文件（下载要 JS/登录），但拿到了**真正需要的东西**：
    `date_depart` + `distance_km` + `dplus_total_m` + 每 ~300 m 一个点的
    `{km, ele}` 剖面。越野玩法吃的就是剖面（上坡掉速、下坡恢复、分段节奏）。
    """
    go = opener or (lambda u: _get(u).decode("utf-8", "replace"))
    slug = re.sub(r"[^a-z0-9-]", "", str(slug or "").lower())
    if not slug:
        return {"ok": False, "error": "slug 不合法"}
    # ravit 的页面 200 KB 出头，偶发读超时；重试一次就够，别把整批拖死
    html, err = "", ""
    for attempt in range(3):
        try:
            html = go(RAVIT_PAGE.format(slug=slug))
            err = ""
            break
        except Exception as e:                  # noqa: BLE001
            err = str(e)
            if attempt < 2:
                time.sleep(SLEEP * (attempt + 1))
    if err:
        return {"ok": False, "error": f"打不开 {slug}：{err}"}
    if not html or len(html) < 5000:
        return {"ok": False, "error": f"{slug} 页面是空的"}

    m = re.search(r'nom:"([^"]+)"', html)
    name = str(m.group(1)).strip() if m else ""
    md = re.search(r'date_depart:"(20\d{2}-\d{2}-\d{2})"', html)
    date = md.group(1) if md else ""
    mk = re.search(r"distance_km:([\d.]+)", html)
    declared = float(mk.group(1)) if mk else None
    ma = re.search(r"dplus_total_m:(-?\d+)", html)
    ascent = int(ma.group(1)) if ma else 0
    mf = re.search(r"distanceKm:([\d.]+)", html)
    measured = float(mf.group(1)) if mf else declared
    mg = re.search(r'gpx_url:"([^"]+)"', html)
    sites = re.search(r'website_url:"([^"]+)"', html)

    pts = []
    mp = _RV_PROFILE.search(html)
    if mp:
        for a, b in _RV_POINT.findall(mp.group(3)):
            try:
                pts.append([float(a), int(b)])
            except ValueError:
                continue
    return {"ok": True, "slug": slug, "name": name, "date": date,
            "km": measured, "declared_km": declared, "ascent_m": ascent,
            "max_ele": int(mp.group(1)) if mp else None,
            "min_ele": int(mp.group(2)) if mp else None,
            "points": len(pts), "profile": pts,
            "gpx_url": mg.group(1) if mg else "",
            "site": sites.group(1) if sites else ""}


def _thin_track(pts: list, n: int = 36) -> list:
    """抽稀经纬度轨迹，给赛事页的俯视图用。

    保留 3 位小数（约 110 m）——俯视图 300 px 画 42 km，一个像素就是 140 m，
    再多精度也是浪费。

    点数从 24 提到 36：96 km 的越野用 24 点等于每段 4 km，弯道全被切成折线，
    叠在地图上像随手画的六边形。36 点约 2.7 km/段，形状才认得出是条赛道。
    代价是索引里每条多 ~200 字节（107 条共多 ~22 KB）。
    """
    if not pts or len(pts) < 2:
        return []
    if len(pts) <= n:
        pick = pts
    else:
        step = (len(pts) - 1) / (n - 1)
        pick = [pts[int(round(i * step))] for i in range(n)]
    out = []
    for q in pick:
        try:
            out.append([round(float(q[0]), 3), round(float(q[1]), 3)])
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _thin_profile(pts: list, n: int = 60) -> list:
    if len(pts) <= n:
        return [[round(p[0], 2), int(p[1])] for p in pts]
    step = len(pts) / float(n)
    out = [pts[int(i * step)] for i in range(n)]
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return [[round(p[0], 2), int(p[1])] for p in out]


def ravit_fetch(race_id: str, slug: str, opener=None, force: bool = False,
                day_window: int = 3) -> dict:
    """把 RAVIT 的剖面挂到某场赛事上。**日期必须对得上**才收。

    距离能对上但日期不对 = 往年赛道（改过线），这种宁可不要：平行赛那天跑的
    是这一届的线。所以闸门里加一条「开赛日 ±3 天」。
    """
    old = entry(race_id) or {}
    if old.get("ok") and not force:
        return {"ok": True, "skipped": "已有可用赛道", "entry": old}
    st = ravit_scan(slug, opener=opener)
    if not st.get("ok"):
        return st
    race = race_of(race_id) or {}
    want_km = _num(race.get("dist_km"))
    notes = []
    if not st["profile"]:
        return {"ok": False, "error": f"{slug} 页面里没解出剖面",
                "scan": {k: st[k] for k in ("name", "km", "points")}}
    if want_km:
        dev = abs(st["km"] - want_km) / want_km
        if dev > TOL_KM:
            return {"ok": False, "error": f"距离 {st['km']:g} km 与声明 {want_km:g} km "
                                          f"差 {dev * 100:.0f}%，不是这一场", "scan": st}
    want_day = str(race.get("date") or "")[:10]
    if want_day and st["date"]:
        try:
            gap = abs((dt.date.fromisoformat(want_day)
                       - dt.date.fromisoformat(st["date"])).days)
        except ValueError:
            gap = 0
        if gap > day_window:
            return {"ok": False,
                    "error": f"RAVIT 这场是 {st['date']}，我们的赛事是 {want_day}"
                             f"（差 {gap} 天，多半是往年赛道），不挂", "scan": st}
    else:
        notes.append("RAVIT 没写日期或赛事没写日期，只按距离认的")
    want_asc = _num(race.get("ascent_m"))
    if want_asc and st["ascent_m"]:
        dev = abs(st["ascent_m"] - want_asc) / want_asc
        # 距离对得上门不代表是同一个组别：同一场比赛常有 100K/70K/50K 三条线，
        # 名字里都只写赛事名。爬升差得多就是挂错了线，标注出来别装作没事。
        if dev > 0.20:
            notes.append(f"爬升 {st['ascent_m']} m 与声明 {want_asc:g} m 差 "
                         f"{dev * 100:.0f}%，可能挂到了别的组别/年份")

    row = {
        "race": str(race_id), "kind": "profile",
        "name": str(race.get("name") or st["name"]),
        "date": str(race.get("date") or st["date"]),
        "file": "", "source": "ravit", "note": f"ravit/{slug}",
        "points": 0, "km": round(float(st["km"]), 2),
        "ascent_m": int(st["ascent_m"] or 0),
        "max_ele": st.get("max_ele"), "min_ele": st.get("min_ele"),
        "declared_km": want_km, "declared_ascent": want_asc,
        "profile": _thin_profile(st["profile"]),
        "gpx_url": st.get("gpx_url", ""),
        "ok": True, "notes": notes,
        "sha1": hashlib.sha1(f"ravit/{slug}".encode()).hexdigest()[:16],
        "size": 0, "fetched_at": dt.date.today().isoformat(),
    }
    return _put(race_id, row)


def ravit_harvest(slugs: list, apply: bool = True, opener=None,
                  sleep: float = 0.0) -> dict:
    """给一批 slug，自动找它们在赛事库里的对应场次并挂剖面。

    匹配靠 **日期（±3 天）+ 距离（±15%）**——两个都是硬指标，不像名字那样
    要拼音对齐。
    """
    from .races_fetch import OUT as _OUT

    try:
        races = [i for i in (json.loads(Path(_OUT).read_text(encoding="utf-8"))
                             .get("items") or []) if isinstance(i, dict)]
    except (OSError, ValueError):
        return {"ok": False, "error": "读不到 races.json"}
    hit, miss, err = [], [], []
    for slug in slugs:
        st = ravit_scan(slug, opener=opener)
        if not st.get("ok"):
            err.append({"slug": slug, "why": st.get("error")})
            continue
        cands = []
        for it in races:
            km = _num(it.get("dist_km"))
            if not km or abs(st["km"] - km) / km > TOL_KM:
                continue
            day = str(it.get("date") or "")[:10]
            if not day or not st["date"]:
                continue
            try:
                gap = abs((dt.date.fromisoformat(day)
                           - dt.date.fromisoformat(st["date"])).days)
            except ValueError:
                continue
            if gap <= 3:
                cands.append(it)
        if not cands:
            miss.append({"slug": slug, "name": st["name"], "date": st["date"],
                         "km": st["km"], "why": "赛事库里没有日期+距离都对得上的"})
        elif len(cands) > 1:
            # 同一天同距离有多场时，先看两边名字里共有的英文词（TORX、UTMB、
            # 100KM 这些品牌/距离标记）；还分不清就交给人工，不猜
            toks = {t.lower() for t in re.findall(r"[A-Za-z]{3,}", st["name"])}
            narrowed = [c for c in cands
                        if toks & {t.lower() for t in
                                   re.findall(r"[A-Za-z]{3,}", str(c.get("name") or ""))}]
            if len(narrowed) == 1:
                cands = narrowed
        if len(cands) > 1:
            miss.append({"slug": slug, "name": st["name"], "date": st["date"],
                         "km": st["km"], "why": "匹配到多场：" +
                         "、".join(str(c.get("id")) for c in cands[:3])})
        else:
            it = cands[0]
            rec = {"slug": slug, "race": it.get("id"), "name": it.get("name"),
                   "km": st["km"], "ascent_m": st["ascent_m"],
                   "ravit_date": st["date"], "points": st["points"]}
            if apply:
                r = ravit_fetch(it.get("id"), slug, opener=opener)
                rec["ok"] = bool(r.get("ok"))
                rec["why"] = r.get("error") or ""
            hit.append(rec)
        if sleep:
            time.sleep(sleep)
    return {"ok": True, "applied": apply, "hit": hit, "miss": miss, "error": err,
            "counts": {"hit": len(hit), "miss": len(miss), "err": len(err)}}


_GC = None


def garmin_client():
    """复用 App 自己的佳明会话（会自动免密码续签）。拿不到就返回 None。"""
    global _GC
    if _GC is not None:
        return _GC
    try:
        from . import appapi as _A

        _GC = _A._renew_client()
    except Exception:                           # noqa: BLE001 没登录/续签失败
        _GC = None
    return _GC


def _gc_get(path: str, params: dict | None = None, timeout: int = 25):
    """打 /gc-api/。返回 (status, text)。注意它不是普通 HTTP：缺 Sec-Fetch-*
    头和 Connect-Csrf-Token 会得到空 403（看起来像没权限）。

    走统一取数入口（`fetch.call`）：401/403 免密续签重试一次、失败归类、
    记一笔数据健康（garmin · courses）；会话不可用 / 续签失败仍返回
    (0, "")，调用方的失败文案不变。
    """
    global _GC

    from urllib.parse import urlencode

    from . import fetch as F
    from .client import BASE, SessionExpired

    url = BASE + path + ("?" + urlencode(params) if params else "")

    def _attempt(_t):
        global _GC
        cli = _t or garmin_client()
        if _t is not None:
            _GC = _t
        if cli is None:
            raise SessionExpired("佳明会话不可用（没登录或续签失败）")
        st, txt = cli.net.request("GET", url, headers=cli._headers(),
                                  timeout=timeout)
        code = int(st)
        if code in (401, 403):
            raise SessionExpired(f"HTTP {code}")
        return (code, str(txt))

    def _renew():
        global _GC
        # 连会话都没有（garmin_client() 内部已试过一次续签）就别再跑网络
        if _GC is None:
            return None
        try:
            from . import appapi as _A

            _GC = _A._renew_client()
        except Exception:                       # noqa: BLE001 没登录/续签失败
            _GC = None
        return _GC

    res = F.call("garmin", "courses", _attempt, renew=_renew, auto_renew=True)
    if not res.get("ok"):
        return 0, ""
    val = res.get("value")
    return val if isinstance(val, tuple) and len(val) == 2 else (0, "")


def garmin_public(limit: int = 20, start: int = 0) -> dict:
    """佳明的公开课程列表（**不是搜索**）。

    `GET /course-service/course?start=&limit=` 会忽略任何关键词参数，只回一页
    固定的热门课程。真正的检索是 `garmin_search_bbox()`。
    """
    st, txt = _gc_get("/course-service/course",
                      {"start": start, "limit": max(1, min(limit, 50))})
    if st == 0:
        return {"ok": False, "error": "佳明会话不可用（没登录或续签失败）"}
    if st != 200:
        return {"ok": False, "error": f"搜索失败 HTTP {st}"}
    try:
        data = json.loads(txt or "[]")
    except ValueError:
        return {"ok": False, "error": "返回的不是 JSON"}
    return {"ok": True, "count": len(data if isinstance(data, list) else []),
            "items": [_gc_item(c) for c in (data if isinstance(data, list) else [])
                      if isinstance(c, dict)]}


def _gc_item(c: dict) -> dict:
    sport = (c.get("activityType") or {})
    return {
        "course_id": c.get("courseId"),
        "name": str(c.get("courseName") or ""),
        "sport": str(sport.get("typeKey") or ""),
        "km": round((c.get("distanceInMeters") or 0) / 1000.0, 2),
        "ascent_m": int(c.get("elevationGainInMeters") or 0),
        "created": _ts_date(c.get("createdDate")),
        "start": [c.get("startLatitude"), c.get("startLongitude")],
    }


def _ts_date(v) -> str:
    """createdDate 是毫秒时间戳，也可能是秒。转成 YYYY-MM-DD。"""
    try:
        n = float(v)
    except (TypeError, ValueError):
        return ""
    if n > 1e11:
        n /= 1000.0
    try:
        return dt.datetime.utcfromtimestamp(n).strftime("%Y-%m-%d")
    except (ValueError, OSError):
        return ""


def garmin_search_bbox(north: float, south: float, east: float, west: float,
                       limit: int = 50, start: int = 0, sort: str = "") -> dict:
    """**按地图范围**找公开课程——这才是佳明 App 里那个「路径搜索」。

    2026-12-04 从用户抓的 DevTools 截图里看出来的：真实请求是
    `GET /gc-api/course-service/course/search?north=&south=&east=&west=`
    （关键词搜索不存在，所以之前怎么试都是 400「Null parameters」）。

    返回 `courseSummaryDTOs` + `totalSearchHits`，每页最多 50 条。
    """
    if north <= south or east <= west:
        return {"ok": False, "error": "包围盒写反了（north>south、east>west）"}
    q = {"north": round(north, 6), "south": round(south, 6),
         "east": round(east, 6), "west": round(west, 6),
         "start": start, "limit": max(1, min(limit, 50))}
    # 默认序是「最新创建优先」。`NAME_ASC`（字典序）和 `DISTANCE_ASC`（离中心点）
    # 实测有效，但 `POPULARITY_*` / `CREATE_DATE_*` 一律 400 —— 枚举就这两个可用。
    if sort:
        q["sort"] = sort
    st, txt = _gc_get("/course-service/course/search", q)
    if st == 0:
        return {"ok": False, "error": "佳明会话不可用（没登录或续签失败）"}
    if st != 200:
        return {"ok": False, "error": f"搜索失败 HTTP {st}"}
    try:
        d = json.loads(txt or "{}")
    except ValueError:
        return {"ok": False, "error": "返回的不是 JSON"}
    arr = (d.get("courseSummaryDTOs") if isinstance(d, dict) else None) or []
    return {"ok": True, "total": int(d.get("totalSearchHits") or len(arr)),
            "count": len(arr), "items": [_gc_item(c) for c in arr
                                         if isinstance(c, dict)]}


def garmin_search_around(place: str, km: float = 30.0, pages: int = 3) -> dict:
    """把一个地名落成坐标，再按包围盒搜课程。

    **盒子要够大**：中国的「市」动辄上百公里，一场越野的起点常在辖区另一头的
    县里（青泥岭在徽县，陇南市府在武都，直线 150 km）。所以从 ±0.15° 起步，
    命中太少就往外放，最多 ±0.9°（约 100 km 半径），每档最多翻 `pages` 页。

    反面教训：`geocode("青泥岭")` 会落到**江西萍乡**的青泥岭（同名地点遍地），
    所以只用 `place`（省市）定位，不用赛事名里的地名。
    """
    from . import basemap as _BM

    p = str(place or "").strip()
    if not p:
        return {"ok": False, "error": "这场没有地点，没法按范围搜"}
    geo = _BM.geocode(p)
    if not geo:
        return {"ok": False, "error": f"地点「{p}」定位不到（高德没返回坐标）"}
    lat, lon = geo["lat"], geo["lon"]
    need = max(0.15, (max(km, 10.0) / 111.0) / 2)
    out, total, used = [], 0, need
    for d in (need, max(need, 0.45), 0.9):
        used = d
        out, total = [], 0
        for page in range(max(1, pages)):
            got = garmin_search_bbox(lat + d, lat - d, lon + d, lon - d,
                                     limit=50, start=page * 50)
            if not got.get("ok"):
                return got
            total = got["total"]
            out.extend(got["items"])
            if len(out) >= total or not got["items"]:
                break
        if total >= 5:
            break
    return {"ok": True, "place": geo.get("name") or p,
            "center": [lat, lon], "box_deg": used, "total": total,
            "count": len(out), "items": out}


def _place_ok(place: str, geo: dict) -> tuple[bool, str]:
    """高德定位结果和赛事地点是不是同一个地方。

    **必须校验**：高德只有国内数据，海外赛事会被它硬套到国内同名地点上。
    `geocode("新加坡 新加坡")` 返回「陕西省咸阳市长武县新加坡村」——于是
    「2026新加坡马拉松」按陕西的坐标去搜，搜出来的是「宝鸡马拉松」（42.71 km，
    距离差 1.2%，名字里都有「马拉松」），差点就挂上了。

    判据：赛事地点的**第一个词**（省/直辖市/国家）要出现在高德返回名的前 8 个字
    里。海外赛事必然失败（「新加坡」不会出现在「陕西省咸阳市…」开头），正好拦住。
    """
    prov = str(place or "").strip().split(" ")[0].strip()
    prov = re.sub(r"^中国", "", prov)          # 「中国澳门」→「澳门」，高德叫「澳门特别行政区」
    if not prov:
        return False, "赛事没有地点"
    name = str(geo.get("name") or "")
    if prov in name[:8]:
        return True, ""
    return False, f"高德把「{place}」落到了「{name}」，不是同一个地方（海外赛事无法定位）"


def _year_note(course_name: str, race_date: str) -> str:
    """课程名里的年份和比赛年份不一致 → 返回提示；一致或没写年份返回空。

    城市马拉松的路线**年年改**（起终点、过江段、折返点），所以往年版本不能当
    今年用。实测「2026上合昆明马拉松」会匹配到「2025上合昆明马拉松全马路线图」，
    距离差 1.2%，闸门看不出来。
    """
    ys = {y for y in _YEAR_RE.findall(str(course_name or ""))
          if 2020 <= int(y) <= 2035}       # 排除 id 里的长数字（route_...2047）
    ry = str(race_date or "")[:4]
    if not ys or not ry or ry in ys:
        return ""
    return (f"课程名写的是 {'/'.join(sorted(ys))} 年、比赛在 {ry} 年 —— "
            f"往年路线，线路可能已改")


def _strong(c: dict, want: float, is_road: bool) -> bool:
    """这一条能不能「有把握地」自动挂上。

    门槛按距离分档，因为**距离本身的信息量不一样**：

    * 42.195 / 21.0975 这种标准距离很特殊，同城基本只有赛道本身；课程名是佳明
      默认名（「厦门市 跑步」）也还能接受——21.29 km 在同城不会是无名小路。
    * 10 km 及以下满城都是（「深圳市 - 基础训练」9.58 km 可以是任何一条路），
      所以必须**名字明确重合 2 个片段以上**，且不能是默认名。
    """
    if c["dev"] > 0.05:
        return False
    if c.get("adev") is not None and c["adev"] > 0.25:
        return False
    if c.get("too_hilly"):
        return False
    if c.get("year_note") and "没写年份" not in str(c.get("year_note")):
        return False                    # 明确是往年版本
    if is_road and c.get("loose_place") and c.get("generic"):
        # 地点只精确到省/直辖市 + 课程名是默认名：说不清是哪条路，不挂
        return False
    if is_road and want < 20:
        # 短距离：默认名一律不认，名字要重合两个片段
        return (not c.get("generic")) and c["score"] >= 2
    return c["score"] >= 1


def garmin_find(race_id: str, pages: int = 3) -> dict:
    """按「地点 → 包围盒 → 距离/爬升/年份 → 名字片段」找这一场的课程。

    真实数据里课程名常常毫无信息（「肇庆市 跑步 98.62 公里 - 12月 04」），所以
    **不能只靠名字**。判定是几条硬指标一起看：

    1. 地点：高德定位必须和赛事地点是同一个地方（拦住海外赛事的硬套）
    2. 距离差 ≤5%（比赛道的 15% 闸门更严——同一场常有多条组别线）
    3. 爬升差 ≤25%（**仅越野**；路跑爬升几十米，差值毫无意义）
    4. 年份：课程名里的年份必须和比赛年份一致（城市马拉松路线年年改）
    5. 名字至少一个「有辨识度的片段」重合
    6. 有多条同参数课程时，它们其实是同一路线的多份上传，按「一簇」处理

    盒子会自适应放大：小盒子没命中就往外放到 ±0.9°（约 100 km 半径）。
    """
    from . import basemap as _BM

    race = race_of(race_id) or {}
    want = _num(race.get("dist_km"))
    if not race or not want:
        return {"ok": False, "error": "赛事库里没有这场，或缺距离"}
    cat = _cat(race)
    if cat == "other":
        return {"ok": False, "error": "这场不是路跑也不是越野（爬楼/欢乐跑之类），不开平行赛"}
    is_road = cat in ("full", "half", "short")
    place = str(race.get("place") or "").strip()
    if not place:
        return {"ok": False, "error": "这场没有地点，没法按范围搜"}
    geo = _BM.geocode(place)
    if not geo:
        return {"ok": False, "error": f"地点「{place}」定位不到"}
    ok_place, why_place = _place_ok(place, geo)
    if not ok_place:
        return {"ok": False, "error": why_place}
    # place 只写到省/直辖市时（最酷常这样），定位会落到省会主城，把同省另一座
    # 城市的赛事算成「同城」——「长江三峡马拉松（重庆忠县）」就这样挂上了
    # 「2026重庆马拉松」（忠县离主城 230 km）。从赛事名里抽区县补一次精度。
    loose = len([w for w in place.split() if w.strip()]) < 2
    if loose:
        # 从右往左切「XX县 / XX区」：中文区县名很难正向切分——「重庆忠县」正向
        # 会切成「重庆忠县」（把市名也吃进去），反向取「县」前 2 字才对。
        nm = str(race.get("name") or "")
        for m in re.finditer(r"(?:县|新城|区)", nm):
            tail = m.group(0)
            if tail == "区" and re.search(r"(?:景|赛|园|社|城|地|新|矿|厂|校|库)区$",
                                          nm[:m.end()]):
                continue
            for n in (2, 1):
                cand = nm[max(0, m.start() - n):m.end()]
                if len(cand) < 2:
                    continue
                g2 = _BM.geocode(f"{place} {cand}")
                if g2 and cand in str(g2.get("name") or ""):
                    geo, loose = g2, False
                    break
            if not loose:
                break
    want_asc = _num(race.get("ascent_m"))
    race_day = str(race.get("date") or "")[:10]
    lat, lon = geo["lat"], geo["lon"]
    base = max(0.15, (max(want, 10.0) / 111.0) / 2)
    cands, searched, used = [], 0, base
    for d in (base, max(base, 0.45), 0.9):
        used = d
        seen, cands = set(), []
        for page in range(max(1, pages)):
            got = garmin_search_bbox(lat + d, lat - d, lon + d, lon - d,
                                     limit=50, start=page * 50)
            if not got.get("ok"):
                return got
            searched = max(searched, got["total"])
            for c in got["items"]:
                cid = c["course_id"]
                if cid in seen or not c["km"]:
                    continue
                # 只认跑步类课程。佳明上同一片山里还有骑行/徒步路线，距离和爬升
                # 都能对上——阳朔那场就差点挂上「漓骑100」（骑行）
                if c.get("sport") not in ("running", "trail_running"):
                    continue
                seen.add(cid)
                dev = abs(c["km"] - want) / want
                if dev > TOL_KM:
                    continue
                # 路跑不比爬升**数值**（赛事声明和课程自报差一两百米是常态），但要看
                # 爬升**量级**：42 km 爬 1000 m 的绝不可能是城市马拉松。赣州那场就
                # 差点挂上「赣州市 越野跑」（D+1084），而真候选是「赣州市 跑步」（D+89）。
                # 上限取「绝对值 150 m」与「12 m/km」的较大者：10 km 城市赛道
                # D+ 常在 100 m 上下（水上公园10K 就是 133 m），一律卡 10 m/km
                # 会把它误杀；而 42 km 爬 1084 m 的越野（25.6 m/km）照样拦得住。
                _road_cap = max(150.0, c["km"] * 12.0) if c["km"] else 150.0
                if is_road and c["ascent_m"] > _road_cap:
                    c = dict(c, road_climb=round(c["ascent_m"] / c["km"], 1))
                    cands_skip = True
                else:
                    cands_skip = False
                adev = (abs(c["ascent_m"] - want_asc) / want_asc
                        if (want_asc and c["ascent_m"] and not is_road) else None)
                ynote = _year_note(c["name"], race_day)
                score = len(_bigrams(c["name"]) & _bigrams(race.get("name") or ""))
                _row = dict(c, dev=round(dev, 3),
                            adev=(round(adev, 3) if adev is not None else None),
                            score=score, year_note=ynote,
                            too_hilly=bool(cands_skip),
                            loose_place=loose,
                            generic=bool(_GENERIC_COURSE.search(str(c["name"]))))
                if cands_skip:
                    _row["year_note"] = (f"每公里爬升 {_row.get('road_climb')} m，"
                                         f"不像城市马拉松（多半是越野）")
                cands.append(_row)
            if len(seen) >= got["total"] or not got["items"]:
                break
        strong = [c for c in cands if _strong(c, want, is_road)]
        if strong:
            break
    strong = [c for c in cands if _strong(c, want, is_road)]
    strong.sort(key=lambda c: (c["dev"], -(c["score"]), c["created"] or ""))
    # 同一路线的多份上传：按 (距离,爬升) 归簇，只认最紧凑的一簇
    best = []
    if strong:
        k0 = (round(strong[0]["km"]), round(strong[0]["ascent_m"] / 50.0))
        best = [c for c in strong
                if (round(c["km"]), round(c["ascent_m"] / 50.0)) == k0]
    # 排序必须让「有把握的那一簇」排在前面：上海马拉松有 6 份同名副本，
    # 按 dev 排会把 confident 挤出 candidates[:6]，人一看列表里没有答案会懵
    _best_ids = {c["course_id"] for c in best}
    cands.sort(key=lambda c: (c["course_id"] not in _best_ids,
                              c["dev"], -(c["score"])))
    # 课程名没写年份 → 说不清是哪一届。城市马拉松路线年年改，这个必须让用户知道
    for c in cands:
        if not c.get("year_note") and not _YEAR_RE.search(str(c["name"])):
            c["year_note"] = "课程名没写年份，无法确认是哪一届"
    return {"ok": True, "race": race_id, "name": race.get("name"), "cat": cat,
            "want_km": want, "want_asc": want_asc, "place": geo.get("name") or place,
            "box_deg": used, "searched": searched,
            "candidates": cands[:6], "cluster": best[:4],
            "confident": best[:1]}


BATCH = CONTENT / "garmin_batch.json"


def garmin_verify(fix: bool = True) -> dict:
    """复核已入库的佳明赛道：课程名和赛事名有没有「有辨识度的重合」。

    批量自动挂载会有一类错配：同一座城市里，**距离和爬升都接近的另一条路线**
    （「北林 清华园 8km 环线 x 2」被挂到「辞旧迎新徒步大会」）。闸门看不出来，
    因为距离、爬升、闭合全都对得上。

    唯一的破绽是名字：真赛道多半会写赛事名（「环泰山T60轨迹图」），随手记的
    路线只会写「跑步 38.71 公里 - 11月 18」。所以：**名字零重合 + 没有 CP 航点**
    的，退回人工确认（`ok: false`），不进玩法。
    """
    try:
        rep = json.loads(BATCH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rep = {}
    cmap = {str(a.get("race")): a for a in (rep.get("attached") or [])
            if isinstance(a, dict)}
    flagged, kept = [], []
    for rid, row in list(items().items()):
        if not isinstance(row, dict) or row.get("source") != "garmin":
            continue
        # **只复核路跑**。越野的判据是「课程名是否像赛道」，而越野课程名常是
        # 「石牛山越野100」这种只写山名的，用路跑这套（剔掉通用词后看重合）
        # 会把真赛道成片退回。越野的结果在 2026-12-04 那轮已经人工抽检过。
        if _cat(race_of(rid) or {}) not in ("full", "half", "short"):
            continue
        cname = str(row.get("course_name")
                    or (cmap.get(rid) or {}).get("course") or "")
        score = len(_bigrams(cname) & _bigrams(row.get("name") or ""))
        ncps = len(row.get("cps") or [])
        row["course_name"] = cname
        row["name_score"] = score
        km = _num(row.get("km")) or 0
        generic = bool(_GENERIC_COURSE.search(cname))
        row["generic_name"] = generic
        # 路跑 + 默认名 + 短距离：这条最不可信。10 km 路线满城都是，
        # 「深圳市 - 基础训练」9.58 km 可以是任何一条路，不可能是「赛道」。
        if row.get("source") == "garmin" and generic and 0 < km < 20:
            row["ok"] = False
            note = ("课程名「%s」是佳明默认名，%g km 的路线满城都是，"
                    "无法确认是赛道；已退回人工确认" % (cname[:20], km))
            notes = [n for n in (row.get("notes") or []) if "佳明默认名" not in n]
            row["notes"] = notes + [note]
            flagged.append({"race": rid, "name": row.get("name"),
                            "course": cname, "km": km})
        elif score == 0 and ncps < 3:
            row["ok"] = False
            note = ("课程名「%s」与赛事名没有任何重合、也没有 CP 航点，"
                    "疑似同城另一条路线；已退回人工确认" % cname[:24])
            notes = [n for n in (row.get("notes") or []) if "疑似同城" not in n]
            row["notes"] = notes + [note]
            flagged.append({"race": rid, "name": row.get("name"),
                            "course": cname, "km": row.get("km")})
        else:
            kept.append({"race": rid, "name": row.get("name"),
                         "course": cname, "score": score, "cps": ncps})
        if fix:
            _put(rid, row)
    return {"ok": True, "checked": len(kept) + len(flagged),
            "kept": len(kept), "flagged": len(flagged),
            "flagged_list": flagged}


def garmin_batch(limit: int = 0, sleep: float = 1.0, dry: bool = False,
                 pages: int = 2, resume: bool = True,
                 cats: tuple = ("trail",)) -> dict:
    """把指定类别的赛事挨个跑一遍佳明搜索（默认只跑越野）。

    **路跑同样适用**（2026-12-04 用户指出）：城市马拉松的官方 GPX 不存在，但
    跑者自己上传的课程大量存在——而且因为跑的人多，覆盖反而比小众越野好。

    每场做三件事：地名→盒子→搜索 → 距离/爬升/年份筛 → 有把握就下 GPX 过闸门。
    结果**逐条写盘**（`garmin_batch.json`），跑到一半断了也不用从头来。

    节奏刻意慢：每场之间 `sleep` 秒，`Net` 自己还有 0.5 s 的最小间隔。这是别人
    家的接口，批量跑不该像压力测试。
    """
    from .races_fetch import OUT as _OUT

    try:
        races = [i for i in (json.loads(Path(_OUT).read_text(encoding="utf-8"))
                             .get("items") or []) if isinstance(i, dict)]
    except (OSError, ValueError):
        return {"ok": False, "error": "读不到 races.json"}
    have = items()
    todo = [r for r in races
            if _cat(r) in cats and not (have.get(str(r.get("id"))) or {}).get("ok")
            and _num(r.get("dist_km"))]
    todo.sort(key=lambda r: str(r.get("date") or ""))
    if limit:
        todo = todo[:int(limit)]

    rep = {"ok": True, "cats": list(cats),
           "started": dt.datetime.now().isoformat(timespec="seconds"),
           "dry": bool(dry), "planned": len(todo), "done": 0,
           "attached": [], "candidates": [], "none": [], "failed": []}
    # 预演不续跑：预演要独立计数，否则报的是历史累计（踩过：预演 8 场报「挂上 77」）
    if resume and not dry and BATCH.is_file():
        try:
            old = json.loads(BATCH.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                rep = old
                rep["planned"] = len(todo)
                rep["cats"] = list(cats)
                rep["started"] = dt.datetime.now().isoformat(timespec="seconds")
        except (OSError, ValueError):
            pass

    def _flush() -> None:
        try:
            BATCH.write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                             encoding="utf-8")
        except OSError:
            pass

    for i, r in enumerate(todo, 1):
        rid = str(r.get("id"))
        name = str(r.get("name") or "")[:24]
        try:
            f = garmin_find(rid, pages=pages)
        except Exception as e:                  # noqa: BLE001 单场失败不许中断整批
            rep["failed"].append({"race": rid, "name": name,
                                  "why": f"{type(e).__name__}: {e}"})
            print(f"[{i}/{len(todo)}] × {rid} {name} {type(e).__name__}", flush=True)
            rep["done"] = i
            _flush()
            continue
        if not f.get("ok"):
            rep["failed"].append({"race": rid, "name": name, "why": str(f.get("error"))})
            print(f"[{i}/{len(todo)}] × {rid} {name} {str(f.get('error'))[:40]}", flush=True)
        elif f["confident"]:
            c = f["confident"][0]
            if dry:
                rep["attached"].append({"race": rid, "name": name,
                                        "course_id": c["course_id"],
                                        "course": c["name"], "km": c["km"],
                                        "ascent_m": c["ascent_m"], "dry": True})
                print(f"[{i}/{len(todo)}] ~ {rid} {name} → {c['course_id']} "
                      f"{c['km']}km（预演）", flush=True)
            else:
                got = garmin_fetch(rid, str(c["course_id"]), force=True,
                                   course_name=str(c["name"]))
                if got.get("ok"):
                    rep["attached"].append({"race": rid, "name": name,
                                            "course_id": c["course_id"],
                                            "course": c["name"], "km": got["km"],
                                            "ascent_m": got["ascent_m"],
                                            "points": got["points"],
                                            "cps": len(got.get("cps") or [])})
                    print(f"[{i}/{len(todo)}] √ {rid} {name} {got['km']}km "
                          f"爬升{got['ascent_m']} {got['points']}点", flush=True)
                else:
                    rep["failed"].append({"race": rid, "name": name,
                                          "why": str(got.get("error"))})
                    print(f"[{i}/{len(todo)}] × {rid} {name} "
                          f"{str(got.get('error'))[:40]}", flush=True)
        else:
            cands = f.get("candidates") or []
            rep["candidates"].append({
                "race": rid, "name": name, "want_km": f.get("want_km"),
                "place": f.get("place"), "searched": f.get("searched"),
                "top": [{"course_id": c["course_id"], "name": c["name"][:40],
                         "km": c["km"], "ascent_m": c["ascent_m"],
                         "sport": c["sport"],
                         "note": c.get("year_note") or ""} for c in cands[:3]]})
            print(f"[{i}/{len(todo)}] ? {rid} {name} 候选{len(cands)}条", flush=True)
        rep["done"] = i
        _flush()
        if sleep:
            time.sleep(sleep)
    rep["finished"] = dt.datetime.now().isoformat(timespec="seconds")
    rep["counts"] = {"attached": len(rep["attached"]),
                     "candidates": len(rep["candidates"]),
                     "failed": len(rep["failed"])}
    _flush()
    return rep


def garmin_gpx(course_id) -> bytes | None:
    """按 courseId 下 GPX。实测 `GET /course-service/course/gpx/<id>` 直接回文件。"""
    cid = re.sub(r"\D", "", str(course_id or ""))
    if not cid:
        return None
    st, txt = _gc_get(f"/course-service/course/gpx/{cid}", timeout=40)
    if st != 200 or not txt:
        return None
    data = txt.encode("utf-8") if isinstance(txt, str) else bytes(txt)
    if b"<gpx" not in data[:2000]:
        return None
    return data


_GENERIC = re.compile(r"20\d{2}|马拉松|半程|越野跑|越野|挑战赛|徒步|跑山|精英赛|"
                      r"公开赛|山径|穿越|训练赛|赛$")


def _bigrams(s: str) -> set:
    """名字的「有辨识度」二字片段：先剔年份和通用后缀。

    不剔的话「2026成都马拉松」和「2026赣州马拉松」会共享 20/02/26/马拉/拉松
    五个片段，看起来高度相像——这种假相似比不匹配更糟。
    """
    t = _GENERIC.sub("", str(s or ""))
    t = re.sub(r"[\s\-_/·（）()A-Za-z0-9]+", "", t)
    return {t[i:i + 2] for i in range(max(0, len(t) - 1))}


def _core_terms(name: str) -> list:
    """从赛事名里挑搜索词。佳明课程名是用户起的，长名字搜不到，得用短核心词。"""
    s = str(name or "")
    s = re.sub(r"20\d{2}\s*年?", " ", s)
    s = re.sub(r"第[一二三四五六七八九十\d]+届", " ", s)
    s = s.split("暨")[0]
    s = re.sub(r"(越野挑战赛|越野赛|挑战赛|马拉松|半程|徒步|跑山赛|精英赛|公开赛|赛)$", " ", s)
    s = re.sub(r"[A-Za-z0-9（）()、，,·\-—_/]+", " ", s)
    seg = [x for x in re.split(r"\s+", s) if len(x) >= 2]
    terms = []
    if seg:
        terms.append("".join(seg)[:6])
        terms.extend(x[:6] for x in seg[:2])
    return list(dict.fromkeys(t for t in terms if t))


def garmin_fetch(race_id: str, course_id: str = "", cookie: str = "",
                 force: bool = False, auto: bool = False,
                 course_name: str = "") -> dict:
    """从佳明课程取 GPX。

    * 给了 `course_id` → 直接下。
    * `auto=True` → 先按赛事名搜（`garmin_find`），只认「名字片段 ≥2 且距离
      ±15%」的那一条；有一条以上分不清就不动。
    * 都没给 → 保留老的「贴 Cookie + courseId」人工路径。
    """
    if not course_id and auto:
        f = garmin_find(race_id)
        if not f.get("ok"):
            return f
        if not f["confident"]:
            return {"ok": False, "error": "没找到够像的课程",
                    "candidates": f["candidates"]}
        course_id = str(f["confident"][0]["course_id"])
    if not course_id:
        return {"ok": False, "error": "要 courseId 或课程链接（App 里搜到路线后粘贴）"}
    course_id = re.sub(r"\D", "", str(course_id)) or str(course_id)
    data = garmin_gpx(course_id)
    if not data and cookie:
        cid = re.sub(r"\D", "", str(course_id))
        try:
            data = _get(GARMIN_GPX.format(cid=cid), cookie=cookie)
        except Exception as e:                  # noqa: BLE001
            return {"ok": False, "error": f"下载失败：{e}"}
    if not data:
        return {"ok": False, "error": f"课程 {course_id} 下不到 GPX（会话失效？）"}
    return add(race_id, data, source="garmin", note=f"course {course_id}",
               force=force, name=f"{_rid(race_id)}.gpx",
               course_name=course_name)


def garmin_fetch_legacy(race_id: str, course_id: str, cookie: str = "",
                 force: bool = False) -> dict:
    """Garmin Connect 课程 → GPX。**必须登录态**（无公开接口）。

    Cookie 取 `data/garmin_course_cookie.txt` 或参数；没有就明确报「要登录」，
    别让人对着 302 猜。
    """
    ck = (cookie or "").strip()
    if not ck and COOKIE_FILE.is_file():
        ck = COOKIE_FILE.read_text(encoding="utf-8").strip()
    if not ck:
        return {"ok": False, "error":
                "Garmin 课程需要登录态：把浏览器里 connect.garmin.com 的 Cookie "
                f"整段存进 {COOKIE_FILE}（或 --cookie 传进来）"}
    cid = re.sub(r"\D", "", str(course_id or ""))
    if not cid:
        return {"ok": False, "error": "course id 要数字（课程页 URL 末尾那串）"}
    try:
        data = _get(GARMIN_GPX.format(cid=cid), cookie=ck)
    except Exception as e:                      # noqa: BLE001
        return {"ok": False, "error": f"下载失败（Cookie 过期？）：{e}"}
    if not data.lstrip().startswith(b"<?xml") and b"<gpx" not in data[:2000]:
        return {"ok": False, "error": "返回的不是 GPX（多半是登录页）"}
    return add(race_id, data, source="garmin", note=f"course {cid}",
               force=force, name=f"{_rid(race_id)}.gpx")


# ---------------------------------------------------------------- 读

def course(race_id: str) -> dict | None:
    """取一场的赛道统计（含剖面与抽稀折线），没入库返回 None。"""
    row = entry(race_id)
    if not row:
        return None
    if row.get("profile") and not row.get("file"):
        # 剖面型（RAVIT）：没有经纬度，只有 km/海拔。越野玩法要的正是这个
        return dict(row)
    p = DIR / str(row.get("file") or "")
    if not p.is_file():
        return None
    st = parse_gpx_bytes(p.read_bytes(), name=p.name)
    out = dict(row)
    out.update({k: st.get(k) for k in ("profile", "polyline", "descent_m")})
    return out


def summary() -> dict:
    got = items()
    have = [r for r in got.values() if isinstance(r, dict) and r.get("ok")]
    return {"total": len(got), "ok": len(have),
            "by_source": {s: sum(1 for r in have if r.get("source") == s)
                          for s in ("utmb", "garmin", "local")}}


# ---------------------------------------------------------------- 覆盖审计

TRAIL_RE = re.compile(r"越野|山径|跑山|徒步|登高|古道|山野|穿越|trail|Trail")

# 不是路跑、也不该开平行赛的项目。最酷把它们也标成 42.195 km（「垂直马拉松」
# 里的「马拉松」骗过了距离解析），实测会挂到「2026广州马拉松」上——一场在写字楼
# 里爬楼梯的比赛，配一条 42.8 km 的市内路线，闸门完全看不出来。
# 只排「明确不是跑步赛」的：爬楼、亲子、欢乐跑、骑跑两项、定向轮滑。
# 徒步大会 / 耐力赛 / 爬坡赛 不算——它们常常同时挂着「越野赛」，排掉会误伤。
NOT_RACE_RE = re.compile(r"垂直马拉松|垂直跑|爬楼|登楼|室内|斯巴达|障碍赛|亲子|欢乐跑|趣味跑|"
                         r"宠物|骑跑|铁人|两项赛|三项赛|定向|轮滑")
_YEAR_RE = re.compile(r"(20\d{2})")

# 佳明把「某次活动」存成路线时的默认名：「赣州市 跑步」「深圳市 - 基础训练」
# 「跑步 42,58 公里 - 11月1日」「青岛市 - 基础训练 的副本」。这类名字说明上传者
# 只是随手存了一下，**不代表它是赛道路线**——10 km 的默认名路线满城都是。
_GENERIC_COURSE = re.compile(
    r"^(?:[\u4e00-\u9fa5]{2,10}(?:市|县|区)?)\s*[-–—]?\s*"
    r"(?:基础训练|操场跑步|跑步机|室内跑|跑步|越野跑|步行|骑行|徒步)"
    r"|^跑步\s*[\d.,]+\s*公里|的副本")
TODO = CONTENT / "courses_todo.json"


def _cat(it: dict) -> str:
    """跟赛事页同一套分类：先排除非路跑，再判越野，最后按距离分。"""
    if NOT_RACE_RE.search(str(it.get("name") or "")):
        return "other"
    asc = _num(it.get("ascent_m")) or 0
    if TRAIL_RE.search(str(it.get("name") or "")) or asc >= 600:
        return "trail"
    km = _num(it.get("dist_km"))
    if not km:
        return "none"
    if km >= 40:
        return "full"
    if km >= 20:
        return "half"
    return "short"


def _search_links(it: dict) -> dict:
    """人工找轨迹时该点哪儿。拼链接而不是让人自己搜，是这一步唯一能省的时间。"""
    import urllib.parse as up

    q = up.quote(str(it.get("name") or "").strip())
    city = up.quote(str(it.get("place") or "").split(" ")[0])
    return {
        # 两步路没有可用的网页搜索接口（HTTP 468 反爬），所以给搜索链接而不是
        # 猜它的 URL 结构 —— 猜错等于给了个死链，比不给更糟
        "web": f"https://www.bing.com/search?q={q}+{city}+%E8%BD%A8%E8%BF%B9+gpx",
        "garmin": "https://connect.garmin.cn/modern/course/search",
    }


def audit(save: bool = True) -> dict:
    """赛事库有多少场能拿到赛道，分档说清楚。

    四档的判据都来自实测，不是估的：

    ``have``     已入库且过校验（`courses.json` 里 ok 的那条）
    ``auto``     UTMB 世界系列赛分站：页面直挂官方 GPX，一条命令就能拿
    ``garmin``   **路跑**：官方 GPX 不存在（封路画张图就够），但跑者上传的佳明
                 课程大量存在——`garmin-batch --cats full,half,short` 能自动搜。
                 覆盖率取决于这座城市有没有人传过，实测全马约七成能拿到。
    ``manual``   越野非 UTMB：轨迹客观上存在（越野强制导航 ⇒ 组委会必发），
                 但只在公众号/两步路/网盘，只能人工挂载 30 秒/场
    ``blocked``  连距离都没有：连生成都做不了
    ``other``    不是路跑也不是越野（垂直马拉松/欢乐跑/骑跑两项），不开平行赛
    """
    from .races_fetch import OUT as _OUT

    try:
        data = json.loads(Path(_OUT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "error": "读不到 races.json"}
    races = [i for i in (data.get("items") or []) if isinstance(i, dict)]
    have = items()
    buckets: dict[str, list] = {"have": [], "auto": [], "garmin": [],
                                "manual": [], "blocked": [], "other": []}
    todo = []
    for it in races:
        rid = str(it.get("id"))
        cat = _cat(it)
        name = str(it.get("name") or "")
        row = {"id": rid, "name": name, "date": it.get("date"),
               "km": it.get("dist_km"), "ascent_m": it.get("ascent_m"),
               "cat": cat, "place": it.get("place")}
        if (have.get(rid) or {}).get("ok"):
            buckets["have"].append(row)
        elif cat == "other":
            buckets["other"].append(row)
        elif cat == "none":
            buckets["blocked"].append(row)
        elif "by UTMB" in name or "byUTMB" in name:
            buckets["auto"].append(row)
        elif cat == "trail":
            buckets["manual"].append(row)
            row["links"] = _search_links(it)
            todo.append(row)
        else:
            # 路跑：官方没有 GPX，但佳明课程库里有跑者上传的，能自动搜
            buckets["garmin"].append(row)
    for k in buckets:
        buckets[k].sort(key=lambda r: str(r.get("date") or ""))
    allrows = [r for v in buckets.values() for r in v]
    out = {"ok": True, "checked_at": dt.date.today().isoformat(),
           "total": len(races),
           "counts": {k: len(v) for k, v in buckets.items()},
           "by_cat": {k: sum(1 for r in allrows if r["cat"] == k)
                      for k in ("trail", "full", "half", "short", "none", "other")},
           "buckets": {k: len(v) for k, v in buckets.items()},
           "todo": todo}
    if save:
        data2 = {"version": 1, "updated": out["checked_at"],
                 "counts": out["counts"], "by_cat": out["by_cat"],
                 "todo": todo}
        try:
            TODO.write_text(json.dumps(data2, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        except OSError:
            pass
        out["saved"] = str(TODO)
    return out


def import_dir(folder, dry: bool = False, window: int = 21) -> dict:
    """把一整个下载目录里的 GPX 批量入库，按距离自动挑赛事。

    典型用法：从一个赛事包里拖出十几个 gpx → 丢进一个文件夹 →
    `courses import-dir 那个文件夹`。匹配靠**距离 ±15%**（可选再用文件名里的
    日期窗 ±21 天收窄）；匹配到两场以上分不清时**不猜**，列出来让人指定。
    """
    from .races_fetch import OUT as _OUT

    try:
        races = [i for i in (json.loads(Path(_OUT).read_text(encoding="utf-8"))
                             .get("items") or []) if isinstance(i, dict)]
    except (OSError, ValueError):
        return {"ok": False, "error": "读不到 races.json"}
    files = sorted(Path(folder).expanduser().glob("*.gpx"))
    done, skipped, failed = [], [], []
    for p in files:
        try:
            st = parse_gpx_bytes(p.read_bytes(), name=p.name)
        except Exception as e:                  # noqa: BLE001
            failed.append({"file": p.name, "why": f"解析失败：{e}"})
            continue
        km = _num(st.get("total_km"))
        if not km:
            failed.append({"file": p.name, "why": "算不出距离"})
            continue
        cands = []
        for it in races:
            want = _num(it.get("dist_km"))
            if not want:
                continue
            if abs(km - want) / want <= TOL_KM:
                cands.append(it)
        if not cands:
            skipped.append({"file": p.name, "km": km, "why": "赛事库里没有距离对得上的"})
            continue
        # 先按「距离差最小」排；差得明显更近就直接定，别为了保守拖人工
        cands.sort(key=lambda c: abs(km - _num(c["dist_km"])) / _num(c["dist_km"]))
        if len(cands) > 1:
            d1 = abs(km - _num(cands[0]["dist_km"])) / _num(cands[0]["dist_km"])
            d2 = abs(km - _num(cands[1]["dist_km"])) / _num(cands[1]["dist_km"])
            # 绝对差 2 个百分点就够分了：42.195 与 42.2 这种同名副本差 0，
            # 照样会落到「请指定」，不会乱配
            if d1 <= 0.05 and (d2 - d1) >= 0.02:
                cands = cands[:1]
        if len(cands) > 1:
            m = re.search(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})", p.name)
            if m:
                d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
                near = [c for c in cands
                        if abs((dt.date.fromisoformat(str(c["date"])[:10])
                                - dt.date.fromisoformat(d)).days) <= window]
                if len(near) == 1:
                    cands = near
        if len(cands) > 1:
            skipped.append({"file": p.name, "km": km,
                            "why": "有多个赛事距离接近，请指定：" +
                                   "、".join(f"{c.get('id')}({c.get('name')[:10]})"
                                            for c in cands[:4])})
            continue
        it = cands[0]
        if dry:
            done.append({"file": p.name, "km": km, "race": it.get("id"),
                         "name": it.get("name")})
            continue
        r = add(it.get("id"), p.read_bytes(), source="local",
                note=f"import-dir {p.name}", name=p.name)
        if r.get("ok"):
            done.append({"file": p.name, "km": km, "race": it.get("id"),
                         "name": it.get("name")})
        else:
            failed.append({"file": p.name, "why": r.get("error")})
    return {"ok": True, "dry": dry, "done": done, "skipped": skipped,
            "failed": failed,
            "counts": {"done": len(done), "skipped": len(skipped),
                       "failed": len(failed)}}


# ---------------------------------------------------------------- CLI

def _print_rows(rows: list[dict]) -> None:
    print(f"{'race':<14}{'km':>7}{'爬升':>7}{'点':>7}  {'来源':<7}名称")
    for r in sorted(rows, key=lambda x: str(x.get("date") or "")):
        mark = "" if r.get("ok") else "✗ "
        print(f"{mark}{str(r.get('race'))[:13]:<14}{r.get('km', 0):>7g}"
              f"{r.get('ascent_m', 0):>7}{r.get('points', 0):>7}  "
              f"{str(r.get('source'))[:6]:<7}{str(r.get('name'))[:26]}")


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="赛事赛道 GPX：抓 / 验 / 存")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="看已入库的赛道")

    p_add = sub.add_parser("add", help="导入本地 GPX（两步路/组委会网盘导出的）")
    p_add.add_argument("race")
    p_add.add_argument("file")
    p_add.add_argument("--source", default="local")
    p_add.add_argument("--note", default="")
    p_add.add_argument("--force", action="store_true", help="校验不过也收，标 ok=false")

    p_ut = sub.add_parser("utmb", help="从 UTMB 分站取官方轨迹")
    p_ut.add_argument("slug", help="分站 slug，如 mogan")
    p_ut.add_argument("--race", required=True, help="races.json 里的赛事 id")
    p_ut.add_argument("--code", default="", help="组别 code（不给就按距离挑）")
    p_ut.add_argument("--scan", action="store_true", help="只扫组别，不下载")
    p_ut.add_argument("--force", action="store_true")

    p_gm = sub.add_parser("garmin", help="从 Garmin 课程取 GPX（贴 courseId 或课程链接）")
    p_gm.add_argument("race")
    p_gm.add_argument("course_id", nargs="?", default="",
                      help="courseId 或 connect.garmin.cn/modern/course/<id> 链接")
    p_gm.add_argument("--cookie", default="")
    p_gm.add_argument("--auto", action="store_true", help="让程序自己搜（当前未打通）")
    p_gm.add_argument("--force", action="store_true")

    sub.add_parser("garmin-public", help="看佳明公开课程列表")
    sub.add_parser("garmin-verify", help="复核已入库的佳明赛道（退回疑似误配）")

    p_gb = sub.add_parser("garmin-batch", help="批量跑越野赛事：搜索→匹配→下 GPX")
    p_gb.add_argument("--limit", type=int, default=0, help="只跑前 N 场")
    p_gb.add_argument("--sleep", type=float, default=1.0, help="每场之间的间隔秒")
    p_gb.add_argument("--pages", type=int, default=2, help="每个盒子最多翻几页")
    p_gb.add_argument("--dry-run", action="store_true", help="只报匹配，不下载")
    p_gb.add_argument("--cats", default="trail",
                      help="类别，逗号分隔：trail,full,half,short（默认 trail）")

    p_sh = sub.add_parser("show", help="看一场的赛道细节")
    p_sh.add_argument("race")

    sub.add_parser("audit", help="赛事库有多少场能拿到赛道（分档统计）")

    p_rv = sub.add_parser("ravit", help="从 RAVIT 读越野剖面（按日期+距离自动找赛事）")
    p_rv.add_argument("slug", nargs="+", help="赛道 slug，如 ninghai-100-miles")
    p_rv.add_argument("--race", default="", help="指定赛事 id（单场模式）")
    p_rv.add_argument("--dry-run", action="store_true", help="只报匹配，不写盘")

    p_id = sub.add_parser("import-dir", help="批量导入一个目录里的 GPX，按距离自动配赛事")
    p_id.add_argument("dir")
    p_id.add_argument("--dry-run", action="store_true", help="只打印配对结果，不写盘")

    a = ap.parse_args(argv)
    if a.cmd == "audit":
        au = audit()
        if not au.get("ok"):
            print("× " + str(au.get("error")))
            return 1
        c = au["counts"]
        print(f"· 赛事库 {au['total']} 场（{au['checked_at']}）")
        rows = [("已有可用赛道", c["have"], "过校验，可直接用"),
                ("UTMB 可自动", c["auto"], "分站官方 GPX，一条命令"),
                ("路跑可自动", c["garmin"], "佳明课程库（跑者上传）"),
                ("需人工挂载", c["manual"], "越野：两步路/官网/网盘，约 30 秒/场"),
                ("拿不到", c["blocked"], "连距离都没有"),
                ("不开平行赛", c["other"], "爬楼/欢乐跑/骑跑两项")]
        for name, n, why in rows:
            print(f"  {name:<10}{n:>5} 场   {why}")
        print(f"· 按项目：越野 {au['by_cat']['trail']} / 全马 {au['by_cat']['full']} / "
              f"半马 {au['by_cat']['half']} / 短距离 {au['by_cat']['short']} / "
              f"无距离 {au['by_cat']['none']} / 其他 {au['by_cat'].get('other', 0)}")
        if au.get("saved"):
            print(f"· 待办清单已写 {au['saved']}（{len(au['todo'])} 场，带搜索链接）")
        return 0
    if a.cmd == "ravit":
        if a.race:
            r = ravit_fetch(a.race, a.slug[0], force=True)
            if r.get("ok"):
                c = len(r.get("profile") or [])
                print(f"√ {a.race} 剖面入库：{r.get('km')} km · 爬升 {r.get('ascent_m')} m · {c} 点")
                for n in r.get("notes") or []:
                    print("  " + n)
                return 0
            print("× " + str(r.get("error")))
            return 1
        r = ravit_harvest(list(a.slug), apply=not a.dry_run)
        if not r.get("ok"):
            print("× " + str(r.get("error")))
            return 1
        for x in r["hit"]:
            print(f"  √ {x['race']:<10}{str(x['name'])[:24]:<26}{x['km']:>7.2f}km "
                  f"爬升{x['ascent_m']:>5}  {x['slug'][:30]}"
                  + ("" if x.get("ok", True) else "  × " + str(x.get("why"))))
        for x in r["miss"]:
            print(f"  ? {x['slug'][:40]:<42}{x.get('km'):>7} km {x.get('date')}  {x['why']}")
        for x in r["error"]:
            print(f"  × {x['slug']}: {x['why']}")
        c = r["counts"]
        print(f"· {'预演' if a.dry_run else '入库'} {c['hit']} · 未匹配 {c['miss']} · 失败 {c['err']}")
        return 0
    if a.cmd == "import-dir":
        r = import_dir(a.dir, dry=a.dry_run)
        if not r.get("ok"):
            print("× " + str(r.get("error")))
            return 1
        for x in r["done"]:
            print(f"  √ {x['file'][:40]:<42}{x['km']:>7.2f} km → {x['race']} {str(x['name'])[:20]}")
        for x in r["skipped"]:
            print(f"  ? {x['file'][:40]:<42}{x.get('km', 0):>7.2f} km   {x['why']}")
        for x in r["failed"]:
            print(f"  × {x['file'][:40]:<42}{x['why']}")
        c = r["counts"]
        print(f"· {'预演' if a.dry_run else '入库'} {c['done']} · 待指定 {c['skipped']} · 失败 {c['failed']}")
        return 0
    if a.cmd == "list":
        rows = [r for r in items().values() if isinstance(r, dict)]
        if not rows:
            print("· 还没有赛道。试试：python -m garmin_cn.courses utmb mogan --race zc-96948")
            return 0
        _print_rows(rows)
        s = summary()
        print(f"· 共 {s['total']} 条，可用 {s['ok']} 条 "
              f"（utmb {s['by_source']['utmb']} / garmin {s['by_source']['garmin']} "
              f"/ 人工 {s['by_source']['local']}）")
        return 0
    if a.cmd == "add":
        r = add(a.race, a.file, source=a.source, note=a.note, force=a.force)
    elif a.cmd == "utmb":
        if a.scan:
            s = utmb_scan(a.slug)
            print(json.dumps(s, ensure_ascii=False, indent=1))
            return 0 if s.get("ok") else 1
        r = utmb_fetch(a.race, a.slug, code=a.code, force=a.force)
    elif a.cmd == "garmin":
        r = garmin_fetch(a.race, a.course_id, cookie=a.cookie,
                         force=a.force, auto=a.auto)
    elif a.cmd == "garmin-verify":
        r = garmin_verify()
        print(f"· 复核 {r['checked']} 条：保留 {r['kept']} · 退回 {r['flagged']}")
        for x in r["flagged_list"][:20]:
            print(f"    ? {x['race']} {str(x['name'])[:20]:<22}{x.get('km')}km ←{str(x['course'])[:26]}")
        return 0
    elif a.cmd == "garmin-batch":
        _cats = tuple(x.strip() for x in str(a.cats).split(",") if x.strip())
        r = garmin_batch(limit=a.limit, sleep=a.sleep, dry=a.dry_run,
                         pages=a.pages, cats=_cats)
        if not r.get("ok"):
            print("× " + str(r.get("error")))
            return 1
        c = r.get("counts") or {}
        print(f"· 跑完 {r.get('done')}/{r.get('planned')}："
              f"挂上 {c.get('attached', 0)} · 待选 {c.get('candidates', 0)} · "
              f"失败 {c.get('failed', 0)}")
        print(f"· 明细 {BATCH}")
        return 0
    elif a.cmd == "garmin-public":
        r = garmin_public(limit=20)
        if not r.get("ok"):
            print("× " + str(r.get("error")))
            return 1
        for c in r["items"]:
            print(f"  {c['course_id']:>9} {c['km']:>7.2f}km {c['ascent_m']:>5}m "
                  f"{c['sport'][:12]:<13}{c['name'][:38]}")
        print(f"· {r['count']} 条（这是热门列表，**不是搜索**）")
        return 0
    else:
        c = course(a.race)
        if not c:
            print(f"× {a.race} 还没入库")
            return 1
        print(f"{c.get('name')} · {c.get('date')}")
        print(f"来源 {c.get('source')}（{c.get('note')}）· 指纹 {c.get('sha1')}")
        print(f"{c.get('km')} km · 爬升 {c.get('ascent_m')} m · "
              f"{c.get('points')} 点 · 海拔 {c.get('min_ele')}–{c.get('max_ele')} m")
        print(f"声明 {c.get('declared_km')} km / 爬升 {c.get('declared_ascent')} m · "
              f"校验 {'通过' if c.get('ok') else '未通过'}"
              + ("：" + "；".join(c.get("notes") or []) if c.get("notes") else ""))
        cps = c.get("cps") or []
        if cps:
            print("CP：" + " · ".join(f"{n}@{k}km" for n, k in cps))
        prof = c.get("profile") or []
        if prof:
            print(f"剖面 {len(prof)} 段（500 m 一格），前 5 段：{prof[:5]}")
        return 0
    if r.get("ok"):
        print(f"√ {r.get('race')} 入库：{r.get('km')} km · 爬升 {r.get('ascent_m')} m · "
              f"{r.get('points')} 点（{r.get('source')}）")
        if r.get("notes"):
            print("  提醒：" + "；".join(r["notes"]))
        return 0
    print(f"× {r.get('error') or '失败'}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
