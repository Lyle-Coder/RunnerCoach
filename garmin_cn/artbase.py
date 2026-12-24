# -*- coding: utf-8 -*-
"""导图 / 画布共用的排版基座（artbase）。

周报、月报、年报、每日看板、评估页、分享图原来各写一套字体栈、盒模型与
抗锯齿——同一台手机上，标题和数字的笔画粗细、连字回退会轻微不一致。这里
把「排版地基」收成一处，各画布只保留自己的主题色和版式：

- `FONT_STACK`：一套字体栈（英文优先，中文回退 PingFang / 雅黑）；
- `BASE`：`box-sizing` + 字体 + 抗锯齿 + 点击高亮去掉；
- `wrap(css)`：拼在画布 CSS 前。只收地基，颜色仍归各画布主题（分享图是
  墨黑、评估是深蓝、方舟固定钢青——主题不同不是不一致）。
"""
from __future__ import annotations

FONT_STACK = ('-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",'
              '"Hiragino Sans GB","Microsoft YaHei",sans-serif')

# 不含 `%` 字符：会被拼进各画布 CSS，有的画布用 `%` 做调色板占位符 ->
# 基座里出现一个裸 `%` 就会把格式化搞炸。
BASE = (
    "*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}\n"
    "html,body{margin:0;font-family:" + FONT_STACK + ";"
    "-webkit-font-smoothing:antialiased}\n"
    "b,strong,h1,h2,h3,h4{font-family:inherit}\n"
)


def wrap(css: str) -> str:
    """把共用基座拼到画布 CSS 前（幂等：已经包过就不再叠一层）。"""
    s = str(css or "")
    if s.startswith(BASE):
        return s
    return BASE + s
