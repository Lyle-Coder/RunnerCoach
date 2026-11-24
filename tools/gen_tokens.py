# -*- coding: utf-8 -*-
"""把设计令牌从 Python 生成到 SPA 的 CSS。

为什么生成而不是手抄
--------------------
`garmin_cn/design.py` 是色值/字阶/间距的唯一来源（App、网页版、活动图都用
它）。如果再手抄一份到 `web/src/design/tokens.css`，第一天就一致，第三个月
必然漂移——这类漂移不会报错，只会让人觉得「网页看着跟 App 不太一样」。

用法：
    python tools/gen_tokens.py            # 检查是否同步（门禁用）
    python tools/gen_tokens.py --write    # 重新生成

只输出 CSS 变量，不输出任何选择器：SPA 自己决定怎么用。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "src" / "design" / "tokens.css"

HEADER = """/* 这个文件是生成的，不要手改 —— `python tools/gen_tokens.py --write`
 * 来源：garmin_cn/design.py（App / 网页版 / 活动图共用同一份令牌）
 */
"""


def build() -> str:
    sys.path.insert(0, str(ROOT))
    from garmin_cn import design as D

    # TOKENS 是一整段 `:root{...}`；ALIASES 是旧名映射，SPA 不用旧名。
    return HEADER + D.TOKENS.strip() + "\n"


def main() -> int:
    want = build()
    if "--write" in sys.argv:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(want, encoding="utf-8")
        print(f"√ 已写入 {OUT.relative_to(ROOT)}")
        return 0
    if not OUT.exists():
        print(f"× {OUT.relative_to(ROOT)} 不存在，跑 --write 生成")
        return 1
    have = OUT.read_text(encoding="utf-8")
    if have != want:
        print("× tokens.css 和 design.py 不同步，跑 --write 重新生成")
        return 1
    print("√ 设计令牌一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
