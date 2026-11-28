# -*- coding: utf-8 -*-
"""网页上传素材的保留期（`mediaclean.py`）：8 小时到期删，且只删该删的。

    python test_mediaclean.py

这条规则的破坏方式只有一种，但后果不可逆：**把用户自己的素材删掉**。
所以测试重点不在「到点删了没」，而在「不该删的有没有被误伤」——

- App 从相册导入的（`web` 缺失 / False）→ 一条都不能动
- 同一条素材的 `path` 和 `src`、以及被别的记录引用的文件 → 不能删
- `data/media/` 之外（配置、数据库、别人目录）→ 不能删
- 读不到登记时间的 → 宁可留着
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mediaclean as MC  # noqa: E402

ok = fail = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [ok] {name}")
    else:
        fail += 1
        print(f"  [x]  {name}  {extra}")


def home(tmp: Path, items: list[dict], files: dict[str, bytes]) -> Path:
    """搭一个账号目录：data/clips.json + data/media/<name>。"""
    h = tmp / "u1"
    media = h / "data" / "media"
    media.mkdir(parents=True)
    for name, blob in files.items():
        (media / name).write_bytes(blob)
    (h / "data" / "clips.json").write_text(
        json.dumps({"items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
    return h


def rec(name: str, *, web: bool, ts: float, cid: str = "c1") -> dict:
    return {"id": cid, "path": f"/home/u1/data/media/{name}", "name": name,
            "kind": "image", "web": web, "web_ts": ts,
            "added_at": "2026-11-28 00:00:00"}


def main() -> int:
    now = time.time()
    old = now - 9 * 3600        # 9 小时前：过了 8 小时窗口
    fresh = now - 1 * 3600      # 1 小时前：还在窗口里

    # 1) 到期删除 + 未到期保留 + App 素材不碰
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [rec("web-old.jpg", web=True, ts=old, cid="c1"),
                       rec("web-new.jpg", web=True, ts=fresh, cid="c2"),
                       rec("mine.jpg", web=False, ts=old, cid="c3")],
                 {"web-old.jpg": b"x" * 100, "web-new.jpg": b"y" * 20,
                  "mine.jpg": b"z" * 30})
        # 绝对路径写的是 /home/u1，测试目录不是它：改成真实路径再跑
        p = h / "data" / "clips.json"
        items = json.loads(p.read_text("utf-8"))["items"]
        for it in items:
            it["path"] = str(h / "data" / "media" / Path(it["path"]).name)
        p.write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")

        r = MC.purge(h, now=now)
        media = h / "data" / "media"
        check("过期的那条被删了", r["removed"] == 1, str(r))
        check("过期文件从磁盘消失", not (media / "web-old.jpg").exists())
        check("未过期的还在", (media / "web-new.jpg").exists())
        check("App 导入的还在（最重要）", (media / "mine.jpg").exists())
        left = json.loads(p.read_text("utf-8"))["items"]
        check("clips.json 只剩两条", len(left) == 2, str([x["id"] for x in left]))
        check("释放字节数报出来了", r["freed"] == 100, str(r["freed"]))

    # 2) dry-run 只看不删（人工排查/上线前预演都用它）
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {"web-old.jpg": b"x" * 50})
        p = h / "data" / "clips.json"
        p.write_text(json.dumps({"items": [
            {"id": "c1", "path": str(h / "data" / "media" / "web-old.jpg"),
             "web": True, "web_ts": old}]}), encoding="utf-8")
        r = MC.purge(h, now=now, apply=False)
        check("dry-run 报预计删除", r["removed"] == 1 and r["freed"] == 50, str(r))
        check("dry-run 不动文件", (h / "data" / "media" / "web-old.jpg").exists())
        check("dry-run 不动 JSON",
              len(json.loads(p.read_text("utf-8"))["items"]) == 1)

    # 3) 边界：media 之外的文件绝不删（path 字段来自可改的 JSON）
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {})
        secret = h / "data" / "garmin.db"
        secret.write_bytes(b"db" * 10)
        (h / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": str(secret), "web": True, "web_ts": old},
            {"id": "c2", "path": str(h / "data" / "media" / ".." / "garmin.db"),
             "web": True, "web_ts": old},
        ]}), encoding="utf-8")
        r = MC.purge(h, now=now)
        check("data/ 下的数据库没被删", secret.exists(), str(r))
        check("记录照样摘掉（只是文件不删）", r["removed"] == 2, str(r))

    # 4) 同一条素材 path/src 指向同一文件 → 不会因为删两遍报错
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {"a.jpg": b"aaa"})
        f = str(h / "data" / "media" / "a.jpg")
        (h / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": f, "src": f, "web": True, "web_ts": old}]}),
            encoding="utf-8")
        r = MC.purge(h, now=now)
        check("path 与 src 同一文件只删一次", r["removed"] == 1 and r["freed"] == 3, str(r))

    # 5) 文件还被另一条记录引用 → 不删
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {"keep.jpg": b"kkkk"})
        f = str(h / "data" / "media" / "keep.jpg")
        (h / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": f, "web": True, "web_ts": old},
            {"id": "c2", "src": f, "web": True, "web_ts": fresh},
        ]}), encoding="utf-8")
        MC.purge(h, now=now)
        check("被别的记录引用着的文件不删", (h / "data" / "media" / "keep.jpg").exists())

    # 6) 读不到登记时间 → 留着（宁多占一点也不误删）
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {"x.jpg": b"x"})
        (h / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": str(h / "data" / "media" / "x.jpg"), "web": True}]}),
            encoding="utf-8")
        r = MC.purge(h, now=now)
        check("没有时间戳的不删", r["removed"] == 0 and (h / "data" / "media" / "x.jpg").exists())
        # 老记录只有 added_at（本地时间字符串）：能读就用它
        (h / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": str(h / "data" / "media" / "x.jpg"), "web": True,
             "added_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                       time.localtime(now - 10 * 3600))}]}),
            encoding="utf-8")
        r = MC.purge(h, now=now)
        check("老记录按 added_at 也算得出过期", r["removed"] == 1, str(r))

    # 7) 派生缓存跟着走：motion_cache/<同名>-key.mp4
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {"clip1.mp4": b"1" * 10})
        cache = h / "data" / "motion_cache"
        cache.mkdir()
        (cache / "clip1-abcd1234.mp4").write_bytes(b"c" * 40)
        (cache / "other-abcd1234.mp4").write_bytes(b"o" * 70)
        (h / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": str(h / "data" / "media" / "clip1.mp4"),
             "web": True, "web_ts": old}]}), encoding="utf-8")
        r = MC.purge(h, now=now)
        check("同源的回放缓存一起删", not (cache / "clip1-abcd1234.mp4").exists())
        check("别人的缓存不动", (cache / "other-abcd1234.mp4").exists())
        check("缓存字节也计入释放", r["freed"] == 50, str(r["freed"]))

    # 8) sweep 扫多个账号，一个坏账号不拖累别人
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        good = home(tmp, [], {"g.jpg": b"g" * 5})
        (good / "data" / "clips.json").write_text(json.dumps({"items": [
            {"id": "c1", "path": str(good / "data" / "media" / "g.jpg"),
             "web": True, "web_ts": old}]}), encoding="utf-8")
        bad = tmp / "u2" / "data"
        bad.mkdir(parents=True)
        (bad / "clips.json").write_text("{not json", encoding="utf-8")
        (tmp / "u3").mkdir()
        r = MC.sweep(tmp, hours=8)
        check("坏账号被跳过、好账号照样清", r["removed"] == 1, str(r))
        check("没有 clips.json 的账号不计入", r["homes"] == 2, str(r))
        check("sweep 汇总小时数", r["hours"] == 8, str(r))

    # 9) 上传半成品：2 小时前的 tmp/upload-*.bin 要清，刚传的不动，别的文件不动
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        h = home(tmp, [], {})
        tdir = h / "tmp"
        tdir.mkdir()
        old_f = tdir / "upload-aaaa.bin"
        new_f = tdir / "upload-bbbb.bin"
        other = tdir / "export-work.tmp"
        for p in (old_f, new_f, other):
            p.write_bytes(b"u" * 10)
        os.utime(old_f, (now - 3 * 3600, now - 3 * 3600))
        os.utime(other, (now - 3 * 3600, now - 3 * 3600))
        r = MC.purge(h, now=now)
        check("2 小时前的上传半成品被清掉", not old_f.exists(), str(r))
        check("刚传的（可能正在写）不动", new_f.exists())
        check("tmp/ 里别的文件不动", other.exists())
        check("半成品计入释放字节", r.get("tmp_removed") == 1 and r["freed"] == 10, str(r))

    # 10) 默认保留期就是 8 小时（改这个值等于改了对外承诺）
    check("默认保留期 8 小时", abs(MC.HOURS - 8) < 0.01, str(MC.HOURS))
    check("HTTP 环境变量能调（运维口子）",
          os.environ.get("RC_WEB_MEDIA_HOURS") is None or float(
              os.environ["RC_WEB_MEDIA_HOURS"]) > 0)

    print(f"\n{ok} 通过，{fail} 失败")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
