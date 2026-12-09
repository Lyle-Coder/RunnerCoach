# -*- coding: utf-8 -*-
"""从 `garmin_cn/en.py` 生成原生 Kotlin 的文案字典。

用法：`python tools/gen_native_en.py`
改了 en.py 之后跑一次；CI/gate 可以加一条「生成结果与源码一致」的检查。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from garmin_cn import en  # noqa: E402

OUT = (ROOT / "android/app/src/main/java/mm/runnercoach/app/NativeEn.kt")


def kq(s: str) -> str:
    s = (s.replace("\\", "\\\\").replace('"', '\\"')
          .replace("$", "\\$").replace("\n", "\\n")
          .replace("\r", "\\r").replace("\t", "\\t"))
    return '"' + s + '"'


def main() -> int:
    rows = [f"        {kq(k)} to {kq(v)}," for k, v in en.TEXT.items()]
    body = "\n".join(rows)
    OUT.write_text(f"""package mm.runnercoach.app

/**
 * 原生文案的英文字典（由 tools/gen_native_en.py 从 garmin_cn/en.py 生成）。
 *
 * 为什么不用 values-en/strings.xml：原生这边有几百条写死的字符串，
 * 一次性迁移到资源 ID 会把整个 MainActivity 改一遍，还容易漏；先用
 * 「中文原文 → 英文」的查表，配合 LangDialog 自动翻弹窗标题/按钮，
 * 覆盖面和风险都更可控。
 */
object NativeEn {{
    val MAP: Map<String, String> = mapOf(
{body}
    )
}}
""", encoding="utf-8")
    print(f"√ {len(rows)} 条 → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
