# -*- coding: utf-8 -*-
"""赛事数据：从「最酷」抓一份**赛事日历**，落到 GARMIN_HOME/data/content/races.json。

口径（2026-12-04 改）
--------------------
以前这份数据只收「此刻在报名窗口内」的赛事，因为展示位要写「报名剩 N 天」。
现在它的主要消费者是**平行赛**：我们跟现实赛事同一天开一场线上赛，谁都能
报——现实里的报名截止跟我们没关系。所以：

* 列表不再按报名窗口筛。**只要比赛日还没到，就是可参赛的一场**。
* 报名窗口降级成**信息**：`status` = open / closed / unknown，`reg_close`
  有就带上，页面上写一行「现实报名：12-15 截止 / 已截止」，仅此而已。
* 清理也改成按**比赛日**：跑过的那天才删。

顺带解决了「很多大赛不在列表里」：大赛往往报名早就截止（抽签制），旧的
「报名中」列表永远看不到它们；赛事日历里它们一直躺着。

为什么是这个源
--------------
服务端渲染（HTML 直接带数据）、每张卡片都写日期/地点/报名截止、robots.txt
只 Disallow `/news/wp-content/`。runchina 是 SPA 且有反爬，ITRA 只有日期，
Ahotu 要商业授权。

两个入口
--------
``/events``            全量日历，默认按「精选」乱序，不适合翻页
``/events?when=N``     按月，**按日期倒序**（2027.01 在前，2025.01 在后）
                       ——倒序意味着「翻到出现早于今天的条目」就可以停

所以抓取是按月的：从本月起往后 13 个月，每月第 1 页；只有当整页都还是
未来赛事（=本月条目比 100 还多，典型是当月）才翻第 2 页。约 15 个请求、
gzip 后每个 37KB，一天一次。

距离与爬升
----------
列表卡片只给「名称 + 日期 + 地点」，名称里带距离的不到三成（「2027黄山徽州
古城百公里越野赛」这种才认得出来）。距离是平行赛的核心参数（决定赛道长度、
`vBase`），不能瞎猜，所以缺距离的**去详情页补**：详情页 `<meta name=
"description">` 里几乎总写着「设马拉松（42.195公里）、半程（21.0975公里）组」
和「累计爬升2301米」。

详情页一天最多补 `DETAIL_BUDGET` 条（老条目补过就写 `det_at`/`dist_src:
"detail"` 不再重抓），新赛事每天只有几场，稳态下接近零请求。

抓取纪律
--------
每天最多一轮；列表 15 页上限、详情 24 条上限；串行 + 1 秒间隔 + 带自家 UA。
不做并发、不做全站翻页。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

# 数据必须落在 GARMIN_HOME（APK 的 filesDir）。写死在包目录的话，
# Chaquopy 每次更新 APK 都会重建源码目录，抓来的数据跟着没。
_HOME_ENV = (os.environ.get("GARMIN_HOME") or "").strip()
HOME = (Path(_HOME_ENV).expanduser() if _HOME_ENV
        else Path(__file__).resolve().parent.parent)
OUT = HOME / "data" / "content" / "races.json"

LIST = "https://zuicool.com/events?when={month}&per-page={per}&page={page}"
DETAIL = "https://zuicool.com/event/{id}"
UA = "RunnerCoach/1.0 (personal use; +https://gitee.com/liyufei-lyle/RunnerCoach)"
TIMEOUT = 12
PAGES = 2               # 每个月最多翻 2 页（当月条目可能过百）
PER_PAGE = 100
MONTHS = 13             # 从本月起的月数（覆盖一年出头，大赛提前半年定档）
HORIZON_DAYS = 500      # 再远的先不留：一年半后的「定档」多半还会改
DETAIL_BUDGET = 24      # 每天补距离的详情页上限
GAP_HOURS = 20          # 同一天里最多查一次（跨天就再来一轮）
# 抓取时的两次等待。线上就该这么慢（别压人家服务器），但**自检里是纯浪费**：
# 断网友好性测试要等两个 2 秒退避，一跑就是 4 秒白等。所以做成常量，
# selftest 把它们设成 0（见 garmin_cn/selftest.py 的「离线自检」段）。
RETRY_SLEEP = 2.0       # 某个请求瞬时断连后的重试间隔
PAGE_SLEEP = 1.2        # 请求间隔（同域名串行）

OPEN, CLOSED, UNKNOWN = "open", "closed", "unknown"

_TAG_RE = re.compile(r"<[^>]+>")
_ENT = {"&middot;": "·", "&amp;": "&", "&lt;": "<", "&gt;": ">",
        "&quot;": '"', "&nbsp;": " ", "&#39;": "'", "&ldquo;": "“", "&rdquo;": "”"}

_LOCK = threading.Lock()
_last_try = 0.0


def _clean(text: str) -> str:
    t = _TAG_RE.sub("", str(text or ""))
    for k, v in _ENT.items():
        t = t.replace(k, v)
    return re.sub(r"\s+", " ", t).strip()


def _year_for(month: int, day: int, race_day: dt.date) -> int:
    """报名截止只给 MM-DD，年份要推：一律不晚于比赛日（跨年赛事常见）。"""
    y = race_day.year
    try:
        if dt.date(y, month, day) > race_day:
            y -= 1
    except ValueError:
        return race_day.year
    return y


def _dist_of(name: str) -> tuple[float | None, str]:
    """从赛事名里认距离 → (km, 来源)。认不出就留空，不猜（详情页会补）。

    来源分两种：
    * ``std``  ——「半程/马拉松」这种**标准距离**，直接就是 42.195 / 21.0975，
      不用往详情页跑，界面上也不必打「约」字。
    * ``name`` ——名字里明写了「50公里」「10KM」，多半是一场有多个组别的赛事，
      取到的这个数只是名字里的那个，界面标「≈」。
    """
    if "半程" in name:
        return 21.0975, "std"
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:km|公里|KM|Km)", name)
    if m:
        try:
            v = float(m.group(1))
            if 1 <= v <= 400:
                return v, "name"
        except ValueError:
            pass
    if "马拉松" in name and "亲子" not in name:
        return 42.195, "std"
    return None, ""


_KIND_WORDS = ("亲子", "欢乐跑", "家庭")


def _place_of(info: str) -> str:
    """「浙江 舟山市 普陀区 普陀大剧院」→「浙江 舟山」，去掉场地名。"""
    seg = [x for x in re.split(r"[\s·]+", info) if x]
    keep = []
    for x in seg:
        if re.search(r"(区|县|镇|街道|路|广场|公园|中心|景区|大厦|门口)", x) and keep:
            break
        keep.append(x)
        if len(keep) >= 2:
            break
    return " ".join(re.sub(r"市$", "", x) for x in keep)


def parse_list(html: str, today: dt.date) -> tuple[list[dict], dict]:
    """列表页 HTML → 记录。**只按比赛日筛**，不管报名窗口。

    报名窗口有就记（`status` open/closed），没有就 `unknown`——赛事日历里
    大半条目是「还没开报」，这本来就是正常状态，不是脏数据。

    返回 (记录, 统计)；统计里 cards 是这一页的卡片数（用来判断要不要翻页），
    past 是「比赛日已过」的条数（倒序页里出现一条就可以停止翻页）。
    """
    out = []
    stat = {"cards": 0, "open": 0, "closed": 0, "unknown": 0,
            "past": 0, "nodate": 0, "skipped": 0}
    for blk in str(html or "").split('<div class="event"')[1:]:
        stat["cards"] += 1
        m = re.search(r'class="event-a"[^>]*>(.*?)</a>', blk, re.S)
        if not m:
            stat["skipped"] += 1
            continue
        name = _clean(m.group(1))
        if not name:
            stat["skipped"] += 1
            continue
        mu = re.search(r'href="(https://zuicool\.com/event/(\d+))"', blk)
        race_day, place = None, ""
        mi = re.search(r'<div class="info">\s*<p>(.*?)</p>', blk, re.S)
        if mi:
            info = _clean(mi.group(1))
            md = re.search(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", info)
            if md:
                try:
                    race_day = dt.date(int(md.group(1)), int(md.group(2)),
                                       int(md.group(3)))
                except ValueError:
                    race_day = None
            place = _place_of(info.split("·", 1)[-1])
        if not race_day:
            # 「2026.03 待定」这类没有具体哪一天：平行赛要同一天开赛，跳过
            stat["nodate"] += 1
            continue
        if race_day < today:
            stat["past"] += 1
            continue

        # 报名窗口：只认「报名截止」那一行。卡里的「报名中」是模板残留
        # （每张都有，连 2026.01 的都写着），别信。「点此报名/已截止」这个
        # 尾巴也**不能**单独当判据——有的卡片干脆不写；唯一自洽的规则是
        # 拿截止日跟今天比。
        reg_close, status = None, UNKNOWN
        close_m = re.search(r"报名截止[：:]\s*(?:(20\d{2})[-./])?(\d{1,2})[-./](\d{1,2})"
                            r"(?:\s+(\d{1,2})[:：](\d{2}))?", blk)
        if close_m:
            y = (int(close_m.group(1)) if close_m.group(1)
                 else _year_for(int(close_m.group(2)), int(close_m.group(3)),
                                race_day))
            try:
                reg_close = dt.date(y, int(close_m.group(2)), int(close_m.group(3)))
            except ValueError:
                reg_close = None
            if reg_close:
                status = OPEN if reg_close >= today else CLOSED

        _km, _src = _dist_of(name)
        it = {
            "id": "zc-" + (mu.group(2) if mu else name[:10]),
            "name": name,
            "date": race_day.isoformat(),
            "dist_km": _km, "place": place,
            "url": mu.group(1) if mu else "",
            "source": "最酷 zuicool", "via": "zuicool",
            "checked_at": today.isoformat(), "status": status,
        }
        if _src:
            it["dist_src"] = _src
        if reg_close:
            it["reg_close"] = reg_close.isoformat()
            if status == OPEN:
                # 列表页只给截止日。此刻它还在窗口里 ⇒ 开放日不晚于今天，
                # 用今天当下界，并标明是推的，不假装抓到了。
                it["reg_open"] = today.isoformat()
                it["reg_open_source"] = "inferred"
        out.append(it)
        stat[status] = stat.get(status, 0) + 1
    return out, stat


def parse_detail(html: str) -> dict:
    """详情页 → {dist_km, ascent_m}。取描述里**最大的**那个组别距离。

    「设马拉松（42.195公里）（5000人）、半程马拉松（21.0975公里）」→ 42.195；
    「50公里、37公里、25公里、7公里四个组别」→ 50。取最大即主组别，符合
    「这场赛事最硬的那条赛道」的直觉，也避免被 5K 亲子组带偏。
    """
    out: dict = {}
    m = re.search(r'<meta name="(?:og:)?description" content="(.*?)"', html or "", re.S)
    txt = _clean(m.group(1)) if m else ""
    if not txt:
        return out
    best = None
    for v in re.findall(r"(\d{1,3}(?:\.\d{1,3})?)\s*(?:公里|km|KM|Km)", txt):
        try:
            f = float(v)
        except ValueError:
            continue
        if 2 <= f <= 200 and (best is None or f > best):
            best = f
    if best is None and "马拉松" in txt and "半程" not in txt[:txt.find("马拉松")]:
        best = 42.195
    if best:
        out["dist_km"] = round(best, 3)
    asc = None
    for v in re.findall(r"(?:累计)?爬升[^\d]{0,8}([\d,]{3,6})\s*(?:米|m|M)", txt):
        try:
            f = int(v.replace(",", ""))
        except ValueError:
            continue
        if 50 <= f <= 30000 and (asc is None or f > asc):
            asc = f
    if asc:
        out["ascent_m"] = asc
    return out


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9",
        # 一页 470KB，列表 15 页；不压缩就是 7MB/天，移动网络上不能这么干
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            import gzip

            raw = gzip.decompress(raw)
    return raw.decode("utf-8", "replace")


def fetch(pages: int = PAGES, per_page: int = PER_PAGE,
          today: dt.date | None = None, opener=None,
          months: int = MONTHS) -> tuple[list[dict], dict]:
    """抓 13 个月的日历。第 1 页失败就返回空（调用方保住旧数据）。"""
    today = today or dt.date.today()
    pages = max(1, min(int(pages), 3))
    per_page = max(20, min(int(per_page), 100))
    months = max(1, min(int(months), 18))
    go = opener or _get
    rows: list[dict] = []
    seen: set[str] = set()
    stat = {"open": 0, "closed": 0, "unknown": 0, "past": 0, "nodate": 0,
            "skipped": 0, "pages": 0, "requests": 0, "error": ""}
    empty_months = 0
    for k in range(months):
        month = (today.month - 1 + k) % 12 + 1
        got = 0
        for page in range(1, pages + 1):
            url = LIST.format(month=month, per=per_page, page=page)
            html, err = "", ""
            # 整个抓取里只有「第一次请求」值得重试：它失败等于这一轮什么都
            # 没抓到，而失败多半是切网、对端掐连接这类瞬时问题。后面失败
            # 只是少几条，本来就是慢抓，不该再拖长。
            for attempt in range(2 if stat["requests"] == 0 else 1):
                try:
                    html = go(url)
                    stat["requests"] += 1
                    err = ""
                    break
                except Exception as e:         # noqa: BLE001 网络问题一律降级
                    err = f"{month} 月第 {page} 页：{e}"
                    stat["requests"] += 1
                    if attempt == 0:
                        time.sleep(RETRY_SLEEP)
            if err:
                stat["error"] = err
                if not rows:
                    return [], stat
                break
            one, sk = parse_list(html, today)
            stat["pages"] += 1
            for key in ("open", "closed", "unknown", "past", "nodate", "skipped"):
                stat[key] += sk.get(key, 0)
            for r in one:
                if r["id"] in seen:
                    continue
                seen.add(r["id"])
                rows.append(r)
                got += 1
            # 倒序页里出现「比赛日已过」⇒ 这个月后面的都更早，不用翻了；
            # 一页没满也说明这个月就这么多了。
            if sk.get("past") or sk.get("cards", 0) < per_page // 2:
                break
            if page < pages:
                time.sleep(PAGE_SLEEP)
        empty_months = empty_months + 1 if got == 0 else 0
        if empty_months >= 2:                 # 连着两个月没有新赛事 = 到头了
            break
        time.sleep(PAGE_SLEEP)

    rows.sort(key=lambda r: (r["date"], r["name"]))
    stat["total"] = len(rows)
    return rows, stat


def enrich(rows: list[dict], today: dt.date, opener=None,
           budget: int = DETAIL_BUDGET) -> dict:
    """给缺距离的赛事补详情页（距离 + 爬升）。返回统计，不抛异常。

    补过的写 `dist_src: "detail"` 与 `det_at`：前者让下一轮直接复用旧值
    （不必再抓），后者让「抓了也没有距离」的条目当天不再重试。
    """
    go = opener or _get
    old = {str(i.get("id")): i for i in (_load().get("items") or [])
           if isinstance(i, dict) and i.get("id")}
    todo = []
    reused = 0
    st = {"detail_ok": 0, "detail_none": 0, "detail_err": 0, "reused": 0}
    for r in rows:
        o = old.get(r["id"]) or {}
        if o.get("dist_src") == "detail" and o.get("dist_km"):
            r["dist_km"], r["dist_src"] = o["dist_km"], "detail"
            if o.get("ascent_m"):
                r["ascent_m"] = o["ascent_m"]
            st["reused"] += 1
            continue
        if o.get("det_at") == today.isoformat():
            continue                        # 今天试过了，别再打人家
        if not r.get("url"):
            continue
        todo.append(r)
    # 没距离的优先（有距离的只用名称反推过，补不补都不急）
    todo.sort(key=lambda r: (bool(r.get("dist_km")), r["date"]))
    for r in todo[:max(0, int(budget))]:
        try:
            got = parse_detail(go(DETAIL.format(id=r["id"].split("-", 1)[-1])))
        except Exception:                   # noqa: BLE001 详情页失败不影响主流程
            st["detail_err"] += 1
            continue
        r["det_at"] = today.isoformat()
        if got.get("dist_km"):
            r["dist_km"], r["dist_src"] = got["dist_km"], "detail"
            st["detail_ok"] += 1
        else:
            st["detail_none"] += 1
        if got.get("ascent_m"):
            r["ascent_m"] = got["ascent_m"]
        time.sleep(PAGE_SLEEP)
    return st


AUTO_SOURCES = ("zuicool",)


def _load() -> dict:
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _race_day_of(it: dict) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(it.get("date") or "")[:10])
    except (TypeError, ValueError):
        return None


def keep(it: dict, today: dt.date) -> bool:
    """这条还该不该留在文件里——**按比赛日**，不按报名窗口。

    主张：平行赛只跟「比赛日还没到」有关。现实里报名截止了，我们照样能
    在开赛日一起跑；反过来，跑过的那天留着只会让人以为还能参赛。

    缺比赛日的：自动抓来的直接扔（本来就不该出现）；人工维护的留着，
    可能是正在补数据，删了等于让人白填。
    """
    if not isinstance(it, dict):
        return False
    d = _race_day_of(it)
    if d is None:
        return str(it.get("via") or "") not in AUTO_SOURCES
    if d < today:
        return False
    return (d - today).days <= HORIZON_DAYS


def prune(today: dt.date | None = None) -> dict:
    """把比赛日已过的条目从磁盘上删掉。没有变化就不写盘。"""
    today = today or dt.date.today()
    data = _load()
    items = data.get("items") or []
    kept = [i for i in items if keep(i, today)]
    removed = len(items) - len(kept)
    if removed <= 0:
        return {"ok": True, "removed": 0, "kept": len(kept)}
    data["items"] = kept
    try:
        _write(data)
    except OSError as e:
        return {"ok": False, "removed": 0, "error": str(e)}
    return {"ok": True, "removed": removed, "kept": len(kept)}


def _write(data: dict) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_name(OUT.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)


def sync(today: dt.date | None = None, pages: int = PAGES,
         opener=None, detail: int | None = None) -> dict:
    """抓一轮并原子写入。失败时**不动**磁盘上的旧文件。"""
    today = today or dt.date.today()
    rows, stat = fetch(pages=pages, today=today, opener=opener)
    if not rows:
        return {"ok": False, "error": stat.get("error") or "一场都没抓到", **stat}

    # 详情页补距离。budget=0 表示这一轮不补（自检、手动刷新用）
    dstat = enrich(rows, today, opener=opener,
                   budget=DETAIL_BUDGET if detail is None else int(detail))
    stat.update(dstat)

    # 保留旧文件里「不是这个源抓来的」条目（手工维护的、别的 adapter 的）：
    # App 每天跑一次 sync，不这么做会把人工填的赛事整体抹掉。
    old = _load()
    got = {r["id"] for r in rows}
    manual = [i for i in old.get("items") or []
              if isinstance(i, dict) and str(i.get("id")) not in got
              and str(i.get("via") or "") not in AUTO_SOURCES
              and keep(i, today)]
    items = [i for i in rows if keep(i, today)] + manual
    gone = len(old.get("items") or []) + len(rows) - len(items)
    data = {"version": int(old.get("version") or 0) + 1,
            "updated": today.isoformat(), "source": "zuicool", "items": items}
    try:
        _write(data)
    except OSError as e:
        return {"ok": False, "error": f"写不进 {OUT}：{e}", **stat}
    return {"ok": True, "updated": today.isoformat(), "version": data["version"],
            "kept": len(items), "manual": len(manual),
            "pruned": max(0, gone), **stat}


def _last_updated() -> str:
    try:
        return str(json.loads(OUT.read_text(encoding="utf-8")).get("updated") or "")
    except (OSError, ValueError):
        return ""


def maybe_update(force: bool = False, today: dt.date | None = None,
                 opener=None) -> dict:
    """跨天才抓一次。线程安全，失败静默——它是可选内容，不能影响主流程。"""
    global _last_try
    today = today or dt.date.today()
    now = time.time()
    with _LOCK:
        # 清理必须在所有「跳过」判断之前：过期条目跟「今天抓没抓」无关，
        # 连续几天抓取失败时，文件里积的旧比赛也得有人清。这一步不联网。
        pruned = prune(today)
        if not force:
            if _last_updated()[:10] == today.isoformat():
                return {"ok": True, "skipped": "今天已更新",
                        "pruned": pruned.get("removed", 0)}
            if now - _last_try < GAP_HOURS * 3600:
                return {"ok": True, "skipped": "刚试过",
                        "pruned": pruned.get("removed", 0)}
        _last_try = now
        r = sync(today=today, opener=opener)
        r["pruned"] = r.get("pruned", 0) + pruned.get("removed", 0)
    if not r.get("ok"):
        try:
            from . import diag as _dg

            _dg.log_exc("races", "赛事抓取失败：" + str(r.get("error"))[:200])
        except Exception:
            pass
    return r


_bg_last = 0.0
_bg_lock = threading.Lock()


def start_background(delay: float = 6.0, min_gap_h: float = 1.0) -> None:
    """开个 daemon 线程去更新，不阻塞启动。

    页面每次刷新都会走到这里，所以不是「只起一次」而是「每小时最多起一个」：
    真正决定要不要抓的是 maybe_update 里的「今天已更新」，这里只防线程风暴。
    """
    global _bg_last
    now = time.time()
    if now - _bg_last < min_gap_h * 3600:
        return
    with _bg_lock:
        if now - _bg_last < min_gap_h * 3600:
            return
        _bg_last = now

    def _run() -> None:
        try:
            time.sleep(delay)
            maybe_update()
        except Exception:                      # noqa: BLE001 后台线程不许炸
            pass

    threading.Thread(target=_run, name="races-sync", daemon=True).start()
