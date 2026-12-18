# -*- coding: utf-8 -*-
"""用户手动注册的「同类训练对比组」：本地 JSON 存储。

文件：`HOME/data/compare_groups.json`（与 `theme.json` / `home_layout.json` 同一约定，
按 `GARMIN_HOME` 分端保存：App 本机与网页版各用户目录各自一份，不跨端同步）。

结构：
    {"schema": 1, "groups": [
        {"id": "u1a2b3c", "name": "我的 8km 巡航", "kind": "steady",
         "aids": ["activity_id", ...], "created_at": "YYYY-MM-DD HH:MM",
         "updated_at": "YYYY-MM-DD HH:MM"}
    ]}

- `kind` ∈ similar.KIND_LABEL；成员由用户自己挑（历史活动列表多选 / 对比页添加），
  不依赖活动名称、距离或主题。
- 增删改都做整文件原子写（tmp + replace），文件损坏时回退为空列表，不连累页面。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from pathlib import Path

from .similar import KIND_LABEL

SCHEMA = 1
MAX_NAME = 40


def path() -> Path:
    env_home = os.environ.get("GARMIN_HOME")
    home = (Path(env_home).expanduser() if env_home
            else Path(__file__).resolve().parent.parent)
    return home / "data" / "compare_groups.json"


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def default_name(kind: str) -> str:
    label = KIND_LABEL.get(kind, "训练")
    return f"{label}对比 {dt.date.today().strftime('%m/%d')}"


def _clean_name(name, kind: str) -> str:
    s = " ".join(str(name or "").split()).strip()
    if len(s) > MAX_NAME:
        s = s[:MAX_NAME].rstrip()
    return s or default_name(kind)


def _read() -> dict:
    p = path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": SCHEMA, "groups": []}
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        return {"schema": SCHEMA, "groups": []}
    groups = []
    for g in data["groups"]:
        if not isinstance(g, dict):
            continue
        gid = str(g.get("id") or "").strip()
        aids = [str(a) for a in (g.get("aids") or []) if str(a).strip()]
        if not gid or len(aids) < 2:
            continue
        kind = str(g.get("kind") or "")
        if kind not in KIND_LABEL:
            continue
        groups.append({
            "id": gid, "name": _clean_name(g.get("name"), kind), "kind": kind,
            "aids": list(dict.fromkeys(aids)),
            "created_at": str(g.get("created_at") or ""),
            "updated_at": str(g.get("updated_at") or g.get("created_at") or ""),
        })
    return {"schema": SCHEMA, "groups": groups}


def _write(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(p)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def list_groups() -> list[dict]:
    """全部用户对比组（最近更新在前）。"""
    gs = _read()["groups"]
    gs.sort(key=lambda g: (g.get("updated_at") or "", g.get("created_at") or ""),
            reverse=True)
    return gs


def get(gid: str) -> dict | None:
    for g in _read()["groups"]:
        if g["id"] == str(gid or ""):
            return g
    return None


def create(name, aids: list[str], kind: str) -> dict:
    if kind not in KIND_LABEL:
        raise ValueError("未知的对比类型")
    uniq = list(dict.fromkeys(str(a).strip() for a in aids if str(a).strip()))
    if len(uniq) < 2:
        raise ValueError("至少需要 2 次活动才能建对比组")
    data = _read()
    used = {g["id"] for g in data["groups"]}
    gid = ""
    for _ in range(12):
        gid = "u" + uuid.uuid4().hex[:6]
        if gid not in used:
            break
    now = _now()
    g = {"id": gid, "name": _clean_name(name, kind), "kind": kind,
         "aids": uniq, "created_at": now, "updated_at": now}
    data["groups"].append(g)
    _write(data)
    return g


def rename(gid: str, name: str) -> dict | None:
    data = _read()
    for g in data["groups"]:
        if g["id"] == str(gid):
            nm = " ".join(str(name or "").split()).strip()
            nm = nm[:MAX_NAME].rstrip() if nm else ""
            if not nm:
                return None
            g["name"] = nm
            g["updated_at"] = _now()
            _write(data)
            return g
    return None


def add_aids(gid: str, aids: list[str]) -> tuple[dict | None, int]:
    data = _read()
    for g in data["groups"]:
        if g["id"] == str(gid):
            have = set(g["aids"])
            added = []
            for a in aids:
                a = str(a).strip()
                if a and a not in have:
                    have.add(a)
                    added.append(a)
            if added:
                g["aids"].extend(added)
                g["updated_at"] = _now()
                _write(data)
            return g, len(added)
    return None, 0


def remove_aid(gid: str, aid: str) -> dict | None:
    data = _read()
    for g in data["groups"]:
        if g["id"] == str(gid):
            before = len(g["aids"])
            g["aids"] = [a for a in g["aids"] if a != str(aid)]
            if len(g["aids"]) != before:
                g["updated_at"] = _now()
                _write(data)
            return g
    return None


def delete(gid: str) -> bool:
    data = _read()
    before = len(data["groups"])
    data["groups"] = [g for g in data["groups"] if g["id"] != str(gid)]
    if len(data["groups"]) == before:
        return False
    _write(data)
    return True
