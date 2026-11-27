# -*- coding: utf-8 -*-
"""赛事页的**写动作**：只有业务，不碰 HTTP。

为什么单独一层
--------------
这些动作以前都长在 `serve.py` 的 Handler 里（`_event_race` / `_event_trip` /
`_event_gear` …）：读 body、`parse_qs`、调 `event` 模块、拼 302，全搅在一起。
网页版没有那个 Handler，于是只能再写一遍——两边的校验文案、锚点、成功提示
立刻开始漂。

现在：**表单 → 纯函数 → 结果**。App 的 Handler 退化成 10 行薄壳，网页版走
`POST /app/event/<act>` 也调这个函数，两个端只有"怎么把结果变成跳转"不同。

约定
----
`act(kind, form)`：
  - `form`：`{key: str}`，**单值**（多值由调用方取第一个）
  - 返回 `{ok, slug, msg, err, anchor, path}`：
    - `slug`   回跳到哪一场
    - `msg`/`err` 成功/失败的一句话（页面上的绿条/红条）
    - `anchor` 提示该落在哪一块（trip / fuel / adjust / gear / import / race）
    - `path`   `"/event"`（默认）或 `"/"`（首页的提醒开关）
调用方负责把它变成 303 或 JSON；这里**不读文件系统以外的状态**，也不联网，
除 `trip` 的地理编码（那是既有行为，失败也只是少一个坐标）。
"""
from __future__ import annotations

import re

# 网页端支持的写动作：`/app/event/<kind>` 只认这几个人。
# 文件类动作（附件改名/上传、GPX、规程截图 OCR）要 multipart/raw 通道，
# 归到 `/app/upload/<kind>`，不在这一层。
KINDS = ("new", "prev", "import", "target", "fuel", "course",
         "race", "trip", "remind", "gear", "delete", "doc",
         # 附件与改名：`attach` 需要额外传 `blob`（文件字节），
         # 网页版从上传通道拿到临时文件，App 从内存直接传。
         "attach", "file_op")


def _res(ok: bool, msg: str = "", err: str = "", slug: str = "",
         anchor: str = "", path: str = "/event") -> dict:
    return {"ok": ok, "msg": msg, "err": err,
            "slug": slug or "", "anchor": anchor, "path": path}


def act(kind: str, form: dict, blob: bytes | None = None) -> dict:
    """执行一个赛事写动作。任何异常都转成 `err`，调用方不用 try。

    只有 `attach` 需要 `blob`：App 从内存传，网页从上传通道的临时文件读。
    文件名的清洗**只做一次**（`event.save_attachment`），这里不重复造。
    """
    f = {k: (v[0] if isinstance(v, list) and v else v) for k, v in (form or {}).items()}
    f = {k: (str(v).strip() if v is not None else "") for k, v in f.items()}

    def one(k: str):
        """空串一律当 `None`——这是 App 侧原本的语义：`set_target(status=None)`
        表示「不改状态」，传 `""` 会被判成「状态不认识」。
        """
        return f.get(k) or None

    try:
        if kind == "race":
            return _race(one)
        if kind in ("target", "fuel", "course"):
            return _edit(kind, one, f)
        if kind == "trip":
            return _trip(one)
        if kind == "remind":
            return _remind(one)
        if kind == "gear":
            return _gear(one)
        if kind == "delete":
            return _delete(one)
        if kind == "doc":
            return _doc(one)
        if kind in ("new", "prev", "import"):
            return _ingest(kind, one)
        if kind == "attach":
            return _attach(one, blob)
        if kind == "file_op":
            return _file_op(one)
    except ValueError as e:
        return _res(False, err=str(e), slug=one("slug"))
    except Exception as e:                        # noqa: BLE001 - 写盘失败也要人话
        return _res(False, err=f"保存失败：{e}", slug=one("slug"))
    return _res(False, err=f"不认识的动作：{kind}")


# ---------------------------------------------------------------- 赛中打点
def _race(one) -> dict:
    from . import event as E

    act = one("act")
    st = E.set_race(one("slug"), act, idx=one("idx"))
    if act == "pass":
        t = (st.get("passed") or {}).get(str(int(one("idx") or 0)))
        msg = ("已记录 %s 到达" % (t[11:16] if t else "")) if t else "已记录"
    elif act == "unpass":
        msg = "已撤销该点"
    elif act == "start":
        msg = "已开始，每到一个 CP 把那一行向左滑"
    elif act == "reset":
        msg = "赛况已清空"
    elif act == "finish":
        msg = "已记录完赛"
    else:
        msg = "已记录"
    return _res(True, msg=msg, slug=one("slug"), anchor="race")


# ---------------------------------------------------------------- 编辑表单
def _edit(kind: str, one, f: dict) -> dict:
    """目标 / CP 表 / 补给参数。成功要回到原来那一块（否则像没保存）。"""
    from . import event as E

    slug = one("slug")
    if kind == "target":
        # 表单是时/分/秒三个框；goal_h 留给旧页面与 CLI
        gh = one("goal_h")
        if not gh and (one("goal_hh") or one("goal_mm") or one("goal_ss")):
            try:
                gh = str(float(one("goal_hh") or 0)
                         + float(one("goal_mm") or 0) / 60
                         + float(one("goal_ss") or 0) / 3600)
            except ValueError:
                raise ValueError("目标完赛要填数字") from None
        E.set_target(slug, goal_h=gh, status=one("status"),
                     start_time=one("start_time"))
        return _res(True, msg="已保存目标，并更新预计到达时间和补给安排",
                    slug=slug, anchor="adjust")
    if kind == "fuel":
        E.set_fuel(slug, carb_g_h=one("carb_g_h"), fluid_ml_h=one("fluid_ml_h"),
                   sodium_mg_h=one("sodium_mg_h"), carry_ratio=one("carry_ratio"),
                   carry_ml=one("carry_ml"), stop_min=one("stop_min"),
                   dropbag_stop_min=one("dropbag_stop_min"))
        return _res(True, msg="已保存补给设置，并更新各段的建议用量",
                    slug=slug, anchor="fuel")
    # course：km_<i> / cut_<i> 一组字段
    changes: dict[str, dict] = {}
    for key, val in f.items():
        m = re.fullmatch(r"km_(\d+)", key)
        if m:
            changes.setdefault(m.group(1), {})["km"] = val
        m = re.fullmatch(r"cut_(\d+)", key)
        if m:
            changes.setdefault(m.group(1), {})["cutoff"] = val
    E.set_cps(slug, changes)
    return _res(True, msg="已保存检查点表，并更新预计到达时间和关门时间对比",
                slug=slug, anchor="adjust")


# ---------------------------------------------------------------- 行程
def _trip(one) -> dict:
    from . import event as E

    slug = one("slug")
    act = one("act") or "add"
    if act == "del":
        if not E.trip_del(slug, int(one("idx") or -1)):
            raise ValueError("这条行程已经不存在了")
        return _res(True, msg="已删除这条行程", slug=slug, anchor="trip")
    if act == "geo":
        item = E.trip_geo(slug, int(one("idx") or -1), one("place"))
        if not item:
            raise ValueError("这条行程已经不存在了")
        return _res(True, slug=slug, anchor="trip",
                    msg=("已定位，赛道图上会标出来" if item.get("lat") else
                         "地址没定位到（写具体一点，或确认已配高德 Key）"))
    if act == "rules":
        E.set_booking_rules(slug, {k: one(k) for k in ("flight", "train", "stay")})
        return _res(True, msg="已更新预订提醒时间", slug=slug, anchor="trip")
    if act in ("book", "unbook"):
        kind = one("kind")
        if not kind and one("idx"):
            # 旧页面缓存还会带 idx：按那条行程的类型还原
            try:
                its = E.trip_manual(slug)
                i = int(one("idx") or -1)
                if 0 <= i < len(its):
                    kind = str(its[i].get("kind") or "")
            except (ValueError, TypeError):
                pass
        if kind not in E.BOOKING_KINDS:
            raise ValueError("不知道是哪一类预订，刷新页面再试一次")
        E.set_booking_done(slug, kind, done=(act == "book"))
        return _res(True, slug=slug, anchor="trip",
                    msg=("这一类已标为已订，不再提醒" if act == "book"
                         else "这一类已恢复提醒"))
    item = E.trip_add(slug, one("kind") or "other", one("at"), one("label"),
                      one("place"), lead=one("lead"))
    msg = "已加进行程"
    if item.get("kind") in E.BOOKING_KINDS:
        msg += "，对应类型的预订提醒已自动关闭"
    if one("place") and not item.get("lat"):
        msg += "；地址没定位到（写具体点，或确认已配高德 Key）"
    return _res(True, msg=msg, slug=slug, anchor="trip")


# ---------------------------------------------------------------- 首页提醒
def _remind(one) -> dict:
    from . import event as E

    try:
        E.set_remind(one("slug"), one("at"), one("label"), one("on") == "1")
    except Exception:                              # noqa: BLE001 - 开关失败不吵人
        pass
    return _res(True, path="/")


# ---------------------------------------------------------------- 装备
def _gear(one) -> dict:
    from . import event as E

    try:
        idx = int(one("idx") or -1)
    except ValueError:
        idx = -1
    done = one("done") in ("1", "on", "true")
    ev = E.load_event(one("slug") or None)
    if idx < 0 or not E.set_gear(ev["slug"], idx, done):
        return _res(False, err="没有这一条", slug=ev["slug"])
    g = E.gear_progress(ev["slug"])
    return _res(True, msg="装备 %d/%d" % (g["done"], g["total"]),
                slug=ev["slug"], anchor="gear")


# ---------------------------------------------------------------- 删除整场
def _delete(one) -> dict:
    from . import event as E

    slug = one("slug")
    gone = E.delete_event(slug)
    rest = E.list_events()
    # 删完跳到剩下的最近一场；一场不剩就回 /event（那边渲染「建第一场」）
    return _res(True, msg="已删除「%s」" % gone["short"],
                slug=(rest[0]["slug"] if rest else ""))


# ---------------------------------------------------------------- 新建 / 沿用 / 粘贴导入
def _ingest(kind: str, one) -> dict:
    from . import event as E
    from . import ingest as I

    slug = one("slug")
    if kind == "new":
        ev = E.new_event(one("name"), one("date"),
                         float(one("distance_km") or 0),
                         ascent_m=int(float(one("ascent_m") or 0)),
                         start_time=one("start_time") or "08:00",
                         priority=one("priority") or "C",
                         kind=one("kind") or "trail")
        return _res(True, slug=ev["slug"], anchor="import",
                    msg="已建好「%s」，接着可以粘贴 CP 表" % ev["name"])
    ev = E.load_event(slug)
    if kind == "prev":
        src = one("from")
        if not src:
            raise ValueError("先选一场要沿用的赛事")
        draft = I.from_prev(src, ev)
        r = I.apply(ev, draft, by="user")
        if not r["ok"]:
            raise ValueError(r["error"])
        return _res(True, slug=ev["slug"], anchor="import",
                    msg="已沿用 %d 段。核对改线后在「调整 → CP 表」改"
                        % r["n_segments"])
    # kind == "import"：粘贴规程文字
    draft = I.from_text(one("text"), ev)
    if not draft["segments"]:
        raise ValueError("没认出 CP 表：需要「CPn 地名 里程 关门」这样的行，"
                         "整段粘贴规程里的表格最稳")
    r = I.apply(ev, draft, by="user")
    if not r["ok"]:
        bad = "；".join(i["msg"] for i in I.errors(r["issues"])[:2])
        raise ValueError("数据没通过校验，未写入：" + bad)
    return _res(True, slug=ev["slug"], anchor="import",
                msg="已导入 %d 个 CP。往下核对「赛况与余量」" % r["n_segments"])


# ---------------------------------------------------------------- 资料条目
def _doc(one) -> dict:
    """加一条 / 改一条 / 删一条资料（规程、海报、参赛号）。"""
    from . import event as E

    slug = one("slug")
    act = one("act") or "add"
    if act == "edit":
        E.update_doc(slug, int(one("idx") or -1), title=one("title") or "",
                     body=one("body") or "", url=one("url") or "")
        return _res(True, msg="已保存", slug=slug, anchor="docs")
    if act == "del":
        if not E.del_doc(slug, int(one("idx") or -1)):
            raise ValueError("这条资料已经不存在了")
        return _res(True, msg="已删除", slug=slug, anchor="docs")
    E.add_doc(slug, one("kind") or "misc", one("title") or "",
              one("body"), one("url"))
    return _res(True, msg="已加进资料", slug=slug, anchor="docs")


# ---------------------------------------------------------------- 附件
def _attach(one, blob) -> dict:
    """存一份附件（规程 PDF / 海报 / 参赛号截图）。"""
    from . import event as E

    slug = one("slug")
    name = one("name") or ""
    if not slug:
        # 不能回落到「下一场」：用户在看 105K 时「下一场」可能是 43K，
        # 静默写错档案比报错难查得多
        raise ValueError("缺少赛事参数")
    if not name or not blob:
        raise ValueError("文件为空或超过 20 MB")
    if len(blob) > 20 * 1024 * 1024:
        raise ValueError("文件超过 20 MB")
    got = E.save_attachment(slug, name, blob)
    return _res(True, msg="已添加附件 %s（%s）" % (got["name"], got["size_text"]),
                slug=slug, anchor="docs")


def _file_op(one) -> dict:
    """附件的改名 / 删除。失败时的措辞和 App 逐字一致。"""
    from . import event as E

    slug = one("slug")
    act = one("act")
    try:
        if act == "rename":
            E.rename_file(slug, one("name"), one("new_name"))
            return _res(True, msg="已改名", slug=slug, anchor="docs")
        if act == "del":
            E.remove_file(slug, one("name"))
            return _res(True, msg="已删除附件", slug=slug, anchor="docs")
        raise ValueError("不认识的操作")
    except ValueError:
        raise
    except Exception as e:                        # noqa: BLE001
        raise ValueError(("改名失败：%s" % e) if act == "rename"
                         else ("删除失败：%s" % e)) from None


# ---------------------------------------------------------------- 附件路径
# 附件下载的**路径校验只有这一份**：App（serve.py）和网页版都调它。
# 两套白名单迟早在扩展名上漂，漂了就是「手机能打开的 PDF 网页打不开」。
_SLUG_RE = re.compile(r"[A-Za-z0-9._-]{1,60}")
_FILE_RE = re.compile(
    r'[^/\\<>:*?"|]{1,120}\.(pdf|png|jpe?g|txt|md|csv|gpx|ics|xlsx|docx)', re.I)


def attachment_path(home, slug: str, fn: str):
    """校验并返回附件路径；不合法 / 不存在返回 None。

    **纯函数**：`home` 由调用方给。网页版在父进程里校验，那会儿 `event.EVENTS`
    指向的是服务器根目录而不是这个人的目录，不能直接用模块级常量。
    """
    from pathlib import Path as _P

    slug = str(slug or "")
    fn = str(fn or "")
    if not _SLUG_RE.fullmatch(slug) or not _FILE_RE.fullmatch(fn):
        return None
    base = (_P(home) / "data" / "events" / slug).resolve()
    try:
        p = (base / fn).resolve()
        p.relative_to(base)      # `..` / 符号链接跳出 slug 目录的一律拒
    except (ValueError, OSError):
        return None
    return p if p.is_file() else None
