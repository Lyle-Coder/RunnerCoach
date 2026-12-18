# -*- coding: utf-8 -*-
"""用户对比组的写操作分发：本地内置 serve（App）与网页版写子进程共用。

输入 `form` 为 parse_qs 风格 `{key: [v, ...]}`（也兼容扁平 `{key: v}`）。
返回 `{"ok": bool, "back": "站内路径", "msg": "结果/报错文案"}`；
调用方负责 303/重定向到 `back`（带 `msg`）并做 URL 前缀改写。
"""
from __future__ import annotations

from . import comparegroups as CG
from . import similar as SM


def _one(form: dict, key: str, default: str = "") -> str:
    v = (form or {}).get(key, default)
    if isinstance(v, (list, tuple)):
        v = v[0] if v else default
    return str(default if v is None else v).strip()


def _many(form: dict, key: str) -> list[str]:
    v = (form or {}).get(key) or []
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in v if str(x).strip()]


def _safe_back(back, default: str) -> str:
    b = str(back or "").strip()
    if b.startswith("/") and not b.startswith("//") and "\n" not in b and "\r" not in b:
        return b
    return default


def handle(act: str, form: dict) -> dict:
    act = str(act or "").strip()
    if act == "create":
        back = _safe_back(_one(form, "next"), "/history?mode=compare")
        aids = list(dict.fromkeys(_many(form, "aid")))
        if len(aids) < 2:
            return {"ok": False, "back": back, "msg": "至少勾选 2 次训练才能建对比组"}
        inf = SM.infer_kind_for_aids(aids)
        if not inf.get("ok"):
            return {"ok": False, "back": back,
                    "msg": inf.get("error") or "这些活动不能归为同一类对比"}
        grp = CG.create(_one(form, "name"), aids, inf["kind"])
        return {"ok": True, "back": f"/compare?u={grp['id']}",
                "msg": f"已创建对比组「{grp['name']}」（{len(grp['aids'])} 次课）"}

    if act == "add":
        back = _safe_back(_one(form, "next"), "/history?mode=list&pick=1")
        gid = _one(form, "gid")
        grp = CG.get(gid)
        if not grp:
            return {"ok": False, "back": back,
                    "msg": "先选择一个已有对比组，或填名称点「新建对比组」"}
        aids = list(dict.fromkeys(_many(form, "aid")))
        if not aids:
            return {"ok": False, "back": back, "msg": "先勾选要加入的活动"}
        val = SM.validate_aids_for_kind(grp["kind"], aids)
        if not val.get("ok"):
            return {"ok": False, "back": back,
                    "msg": val.get("error") or "所选活动结构与本组不符"}
        grp, added = CG.add_aids(gid, aids)
        if not added:
            return {"ok": True, "back": f"/compare?u={gid}",
                    "msg": "所选活动已都在这个对比组里"}
        return {"ok": True, "back": f"/compare?u={gid}",
                "msg": f"已加入 {added} 次课到「{grp['name']}」"}

    if act == "adopt":
        back = _safe_back(_one(form, "next"), "/history?mode=compare")
        g, _data = SM.get_group(_one(form, "g"))
        if not g or not (g.get("sessions") or []):
            return {"ok": False, "back": back, "msg": "这个建议组已经不存在了"}
        aids = [str(s.get("id")) for s in g["sessions"] if str(s.get("id") or "").strip()]
        if len(aids) < 2:
            return {"ok": False, "back": back, "msg": "这个建议组不足 2 次课，无法采纳"}
        try:
            grp = CG.create(_one(form, "name") or g.get("head") or "", aids, g["kind"])
        except ValueError as e:
            return {"ok": False, "back": back, "msg": str(e)}
        return {"ok": True, "back": f"/compare?u={grp['id']}",
                "msg": f"已采纳为「{grp['name']}」（{len(grp['aids'])} 次课），可继续改名/增删"}

    if act == "rename":
        uid = _one(form, "u")
        grp = CG.get(uid)
        back = _safe_back(_one(form, "next"), f"/compare?u={uid}" if uid else "/history?mode=compare")
        if not grp:
            return {"ok": False, "back": back, "msg": "对比组不存在"}
        nm = " ".join(_one(form, "name").split())
        if not nm:
            return {"ok": False, "back": back, "msg": "组名不能为空"}
        out = CG.rename(uid, nm)
        if not out:
            return {"ok": False, "back": back, "msg": "重命名失败"}
        return {"ok": True, "back": f"/compare?u={uid}", "msg": f"已改名为「{out['name']}」"}

    if act == "remove_act":
        uid = _one(form, "u")
        aid = _one(form, "aid")
        grp = CG.get(uid)
        back = _safe_back(_one(form, "next"), f"/compare?u={uid}" if uid else "/history?mode=compare")
        if not grp:
            return {"ok": False, "back": back, "msg": "对比组不存在"}
        if aid not in grp["aids"]:
            return {"ok": False, "back": back, "msg": "这次活动不在该对比组里"}
        if len(grp["aids"]) <= 2:
            return {"ok": False, "back": back,
                    "msg": "对比组至少保留 2 次课；要解散请用「删除对比组」"}
        CG.remove_aid(uid, aid)
        return {"ok": True, "back": f"/compare?u={uid}", "msg": "已移出 1 次活动"}

    if act == "delete":
        uid = _one(form, "u")
        back = _safe_back(_one(form, "next"), "/history?mode=compare")
        if not CG.delete(uid):
            return {"ok": False, "back": back, "msg": "对比组不存在或已删除"}
        return {"ok": True, "back": "/history?mode=compare", "msg": "已删除对比组"}

    return {"ok": False, "back": "/history?mode=compare", "msg": "未知操作"}
