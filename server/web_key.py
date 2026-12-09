# -*- coding: utf-8 -*-
"""网页版写佳明 API 密钥的子进程（只写，不读）。

为什么不直接在父进程里 import
------------------------------
`garmin_cn.appapi` 把 HOME 做成模块级常量，父进程是多用户的，直接调会把
用户 A 的密钥写进用户 B 的目录。这里和 `web_sync.py` / `web_render.py` 一样，
靠 `GARMIN_HOME` 起一个短命子进程，写完就退出。

密钥落在 `<home>/data/garmin_api.json`，能加密就加密（服务器用
`RC_SECRET_KEY` 指向的 AES-GCM 密钥文件），只有这个用户自己读得到。

stdin 一行 JSON：{"action": "save|test|clear", "key": "...", "days": 90}
stdout 一行 JSON：{"ok": bool, "msg": "...", "error": "..."}
"""
from __future__ import annotations

import json
import sys


def main() -> int:
    try:
        req = json.load(sys.stdin)
    except Exception as e:      # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"bad request: {type(e).__name__}"},
                         ensure_ascii=False))
        return 2
    act = str(req.get("action") or "save")
    try:
        days = int(req.get("days") or 0)
    except (TypeError, ValueError):
        days = 0
    region = str(req.get("region") or "cn")

    out: dict
    try:
        from garmin_cn import garmin_api as GA

        if act == "health":
            txt = GA.health_text(GA.health())
            out = {"ok": not any(k in txt for k in ("空", "错", "缺", "读不懂")),
                   "msg": txt}
        elif act == "repair":
            from garmin_cn import appapi as A

            r = A.sync(days=7, force=True)
            note = "已重拉最近 7 天" if r.get("ok") else (
                "重拉失败：" + str(r.get("error") or "")[:80])
            try:
                note += "；" + GA.health_text(GA.health())
            except Exception:      # noqa: BLE001
                pass
            out = {"ok": bool(r.get("ok")), "msg": note[:200]}
        elif act == "clear":
            GA.clear()
            out = {"ok": True, "msg": "已清除密钥"}
        else:
            r = GA.save_key(str(req.get("key") or ""), region=region, days=days)
            if not r.get("ok"):
                out = {"ok": False, "error": str(r.get("error") or "保存失败")}
            elif act == "test":
                p = GA.probe()
                if p.get("ok"):
                    last = p.get("last_activity") or {}
                    tail = ("，最近一条 " + " ".join(
                        x for x in (last.get("date"), last.get("name")) if x)
                        if last else "")
                    out = {"ok": True,
                           "msg": f"连上了 {p.get('name') or '佳明账号'}{tail}"}
                else:
                    out = {"ok": False,
                           "error": "密钥存下了，但佳明没认：" + str(
                               p.get("error") or "未知原因")[:160]}
            else:
                out = {"ok": True, "msg": "已保存"}
    except Exception as e:      # noqa: BLE001 - 任何异常都要变成 JSON
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
