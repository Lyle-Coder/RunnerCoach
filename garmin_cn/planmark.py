# -*- coding: utf-8 -*-
"""今日课次的「完成 / 跳过」标记：本地一行一天，`data/plan_marks.json`。

为什么单独一个文件
------------------
`plan_overrides.json` 是「改课表内容」（改了会参与计划计算）；这里只是
「今天这节课我做完了 / 今天跳过」的状态标记，**不改课表本身**——计划模型
与课表编辑都不该读它。只留最近 60 天，写完顺手裁剪。

数据长这样（按日期）：
    {"2026-12-24": {"mark": "done", "at": "2026-12-24 20:40"}}
`mark` 只有 `done` / `skip`；空串 = 撤销（删掉这一天）。

边界：纯本机、只读/只写一个小 JSON；读写失败吞掉，get 返回空串，
不让计划页因为标记文件坏了打不开。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

NAME = "plan_marks.json"
KEEP_DAYS = 60
MARKS = ("done", "skip")
_LOCK = threading.Lock()


def _home() -> Path:
    env = os.environ.get("GARMIN_HOME")
    return Path(env).expanduser() if env else Path(__file__).resolve().parent.parent


def marks_path(path: Path | None = None) -> Path:
    p = Path(path) if path else (_home() / "data" / NAME)
    return p if p.suffix == ".json" else p / NAME


def _norm_day(day) -> str:
    try:
        return dt.date.fromisoformat(str(day or "")[:10]).isoformat()
    except ValueError:
        return ""


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:              # noqa: BLE001 - 文件坏了/没有都当空
        return {}
    return d if isinstance(d, dict) else {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                   encoding="utf-8")
    os.replace(tmp, path)


def _prune(data: dict, today: dt.date | None = None) -> dict:
    cut = ((today or dt.date.today()) - dt.timedelta(days=KEEP_DAYS)).isoformat()
    return {k: v for k, v in data.items()
            if _norm_day(k) and k >= cut and isinstance(v, dict)
            and v.get("mark") in MARKS}


def get(day, path: Path | None = None) -> str:
    """那一天的标记：`done` / `skip` / `""`（没标或读不到）。"""
    d = _norm_day(day)
    if not d:
        return ""
    rec = _read(marks_path(path)).get(d)
    m = str((rec or {}).get("mark") or "") if isinstance(rec, dict) else ""
    return m if m in MARKS else ""


def all_marks(path: Path | None = None) -> dict:
    """全部标记（已裁剪）：`{day: {"mark":..., "at":...}}`；读不到给空 dict。"""
    return _prune(_read(marks_path(path)))


def set_mark(day, mark, path: Path | None = None) -> dict:
    """写/清一天的标记；`mark=""` 撤销。返回 `{ok, day, mark}`。"""
    d = _norm_day(day)
    m = str(mark or "").strip()
    if not d:
        return {"ok": False, "error": "日期不对", "day": "", "mark": ""}
    if m and m not in MARKS:
        return {"ok": False, "error": "标记只能是完成或跳过", "day": d, "mark": ""}
    p = marks_path(path)
    try:
        with _LOCK:
            data = _prune(_read(p))
            if m:
                data[d] = {"mark": m, "at": time.strftime("%Y-%m-%d %H:%M")}
            else:
                data.pop(d, None)
            _write(p, data)
    except Exception as e:         # noqa: BLE001 - 写不进也不能把计划页拖垮
        return {"ok": False, "error": f"没记上：{type(e).__name__}",
                "day": d, "mark": ""}
    return {"ok": True, "day": d, "mark": m}


def label(mark: str) -> str:
    """标记的界面文案（空=未标）。"""
    return {"done": "已标记完成", "skip": "今天已跳过"}.get(str(mark or ""), "")


if __name__ == "__main__":
    # 手动看一眼：python -m garmin_cn.planmark
    print("path :", marks_path())
    print("today:", get(dt.date.today().isoformat()) or "（未标）")
    print("all  :", all_marks())
