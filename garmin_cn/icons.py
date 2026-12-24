"""线性图标（`docs/设计语言.md` §4.12）。

一个 24 网格的 path 字典 + `ico()` 输出 `<svg>`。**页面里不再内联手写
`<svg>`**（活动类型的 `_act_icon` 是既有例外，迁移时一起并进来）。

规格：画板 24、描边 1.7、圆头圆角、不用 fill、颜色 `currentColor`。
命中区不靠 svg 撑，按钮/行自己保证 ≥44px。

命名新增先加字典再引用，不要在页面里写一次性 path。
"""

ICONS: dict[str, str] = {
    # 铃铛：赛事提醒开 / 关。关掉时加一道斜杠，形状不变只加线，
    # 和「只换色不改形状」的状态规则一致。
    "bell": (
        '<path d="M12 4a5 5 0 0 0-5 5v3l-1.6 3.2a1 1 0 0 0 .9 1.4h11.4a1 1 0 0 0 '
        '.9-1.4L17 12V9a5 5 0 0 0-5-5Z"/>'
        '<path d="M10 20a2.2 2.2 0 0 0 4 0"/>'
    ),
    # 调色板：我的页右上角「皮肤」
    "palette": (
        '<path d="M12 3a9 9 0 0 0 0 18h1.4a2.1 2.1 0 0 0 1.2-3.8 '
        '2.1 2.1 0 0 1 1.3-3.8H18a3 3 0 0 0 3-3A9 9 0 0 0 12 3Z"/>'
        '<circle cx="7.5" cy="10" r=".9"/><circle cx="10" cy="7.5" r=".9"/>'
        '<circle cx="14" cy="7" r=".9"/><circle cx="17" cy="10" r=".9"/>'
    ),
    "bell-off": (
        '<path d="M12 4a5 5 0 0 0-5 5v3l-1.6 3.2a1 1 0 0 0 .9 1.4h11.4a1 1 0 0 0 '
        '.9-1.4L17 12V9a5 5 0 0 0-5-5Z"/>'
        '<path d="M10 20a2.2 2.2 0 0 0 4 0"/>'
        '<path d="M4 4l16 16"/>'
    ),
    # 运动类型：历史活动列表左侧分类图标
    "run": (
        '<circle cx="15" cy="5.5" r="2"/>'
        '<path d="M9 11l3-2 3 2 2.5-1.5"/>'
        '<path d="M12 9l-2 5.5 4 2.5-1.5 4.5"/>'
        '<path d="M10 14.5l-4.5 2.5"/>'
    ),
    "bike": (
        '<circle cx="6.5" cy="16.5" r="3.5"/>'
        '<circle cx="17.5" cy="16.5" r="3.5"/>'
        '<path d="M6.5 16.5L10.5 9.5h4.5l2.5 7"/>'
        '<path d="M10.5 9.5l2 7h-6"/>'
        '<path d="M13 6.5h3"/>'
    ),
    "swim": (
        '<circle cx="15.5" cy="7.5" r="2"/>'
        '<path d="M6 12.5l4-2.5 4 2.5 3-1.5"/>'
        '<path d="M3.5 17.5c1.5-1 3-1 4.5 0s3 1 4.5 0 3-1 4.5 0 3 1 3.5 0"/>'
    ),
    "strength": (
        '<path d="M6 9v6M18 9v6M3.5 10.5v3M20.5 10.5v3M6 12h12"/>'
    ),
    "walk": (
        '<circle cx="13" cy="5.5" r="2"/>'
        '<path d="M10.5 20l1.5-5.5 2.5 2 1 3.5"/>'
        '<path d="M12 10l-2.5 2.5M12 10l3 2.5"/>'
    ),
    "sport": (
        '<path d="M3 13h4l2.2-6 3.2 12 2.4-7.5H21"/>'
    ),
    # ---- 焦点首页的「还可以看看」行图标 / 次卡右侧小图（2026-12-24） ----
    # 规格同 §4.12：24 网格、1.7 描边、圆头圆角、只用描边不用 fill。
    "heart": (
        '<path d="M12 20s-7-4.3-7-9.2A3.9 3.9 0 0 1 12 8a3.9 3.9 0 0 1 7 2.8C19 15.7 12 20 12 20Z"/>'
    ),
    "calendar": (
        '<rect x="4" y="5.5" width="16" height="14" rx="2"/>'
        '<path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/>'
    ),
    "moon": (
        '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5Z"/>'
    ),
    "radar": (
        '<path d="M12 3.5l7.4 4.25v8.5L12 20.5l-7.4-4.25v-8.5L12 3.5Z"/>'
        '<path d="M12 8l3.7 2.1v3.8L12 16l-3.7-2.1v-3.8L12 8Z"/>'
    ),
    "bars": (
        '<path d="M4 20h16"/><path d="M7 16v-4M12 16V7M17 16v-6"/>'
    ),
    "pulse": (
        '<path d="M3 12.5h4l2-5 3 10 2.4-6H21"/>'
    ),
    "flag": (
        '<path d="M6 21V4"/><path d="M6 5h11l-2.5 3.5L17 12H6"/>'
    ),
    "sync": (
        '<path d="M19.5 12a7.5 7.5 0 0 1-13.4 4.6"/>'
        '<path d="M4.5 12a7.5 7.5 0 0 1 13.4-4.6"/>'
        '<path d="M18.5 3.8v3.8h-3.8"/><path d="M5.5 20.2v-3.8h3.8"/>'
    ),
    "clock": (
        '<circle cx="12" cy="12" r="8.2"/><path d="M12 7.5V12l3 1.8"/>'
    ),
    "book": (
        '<path d="M5 4.5h6.5a2.5 2.5 0 0 1 2.5 2.5v12a2 2 0 0 0-2-2H5Z"/>'
        '<path d="M19 4.5h-4.5a2.5 2.5 0 0 0-1 .2V17a2 2 0 0 1 2-1.8H19Z"/>'
    ),
    "users": (
        '<circle cx="9" cy="8.5" r="3"/><path d="M3.5 19a5.5 5.5 0 0 1 11 0"/>'
        '<path d="M16 6.2a2.8 2.8 0 0 1 0 5.6M17.5 14.2a5 5 0 0 1 3 4.8"/>'
    ),
    "grid": (
        '<rect x="4" y="4" width="6.5" height="6.5" rx="1.4"/>'
        '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.4"/>'
        '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.4"/>'
        '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.4"/>'
    ),
    "list": (
        '<path d="M9 6h11M9 12h11M9 18h11"/>'
        '<path d="M4 6l1.6 1.6L8 5"/><path d="M4 12l1.6 1.6L8 11"/>'
        '<path d="M4 18l1.6 1.6L8 17"/>'
    ),
    # ---- 我的页 / 计划页网格与设置行的通用图标（2026-12-24 字符图标迁移） ----
    "cpu": (
        '<rect x="7" y="7" width="10" height="10" rx="2"/>'
        '<rect x="10" y="10" width="4" height="4" rx=".8"/>'
        '<path d="M10 4v3M14 4v3M10 17v3M14 17v3M4 10h3M4 14h3M17 10h3M17 14h3"/>'
    ),
    "toggle": (
        '<rect x="3.5" y="8" width="17" height="8" rx="4"/>'
        '<circle cx="8" cy="12" r="2.2"/>'
    ),
    "user": (
        '<circle cx="12" cy="8.5" r="3.2"/>'
        '<path d="M5.5 19.5a6.5 6.5 0 0 1 13 0"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M3.5 12h17"/>'
        '<path d="M12 3.5c3 2.6 3 14.4 0 17M12 3.5c-3 2.6-3 14.4 0 17"/>'
    ),
    "pin": (
        '<path d="M12 21s6-5.2 6-10a6 6 0 1 0-12 0c0 4.8 6 10 6 10Z"/>'
        '<circle cx="12" cy="11" r="2.2"/>'
    ),
    "route": (
        '<circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/>'
        '<path d="M8 18h5a3 3 0 0 0 0-6h-2a3 3 0 0 1 0-6h5"/>'
    ),
    "settings": (
        '<path d="M4 7h9M17 7h3M4 12h3M11 12h9M4 17h11M19 17h1"/>'
        '<circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/>'
        '<circle cx="17" cy="17" r="2"/>'
    ),
    "help": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M9.5 9.3a2.6 2.6 0 1 1 3.6 2.4c-.7.3-1.1.8-1.1 1.5v.6"/>'
        '<path d="M12 16.8v.2"/>'
    ),
    "film": (
        '<rect x="3.5" y="5" width="17" height="14" rx="2"/>'
        '<path d="M10 9.2l4.6 2.8L10 14.8Z"/>'
    ),
    "upload": (
        '<path d="M12 16V4"/><path d="M8 8l4-4 4 4"/>'
        '<path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>'
    ),
    "download": (
        '<path d="M12 4v12"/><path d="M8 12l4 4 4-4"/>'
        '<path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>'
    ),
    "folder": (
        '<path d="M3.5 7.5A1.5 1.5 0 0 1 5 6h4l1.8 2H19a1.5 1.5 0 0 1 1.5 '
        '1.5v8A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5Z"/>'
    ),
    "trash": (
        '<path d="M4.5 7h15M9 7V4.5h6V7"/>'
        '<path d="M6.5 7l.8 12h9.4l.8-12M10 10.5v5M14 10.5v5"/>'
    ),
    "alert-circle": (
        '<circle cx="12" cy="12" r="8.5"/>'
        '<path d="M12 7.5v5.2"/><path d="M12 16.2v.3"/>'
    ),
    "ruler": (
        '<rect x="3" y="8" width="18" height="8" rx="1.5"/>'
        '<path d="M7.5 8v3M11 8v4M14.5 8v3M18 8v4"/>'
    ),
    "lock": (
        '<rect x="5.5" y="10.5" width="13" height="9" rx="2"/>'
        '<path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>'
        '<circle cx="12" cy="15" r="1.2"/>'
    ),
    "refresh": (
        '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/>'
        '<path d="M19.5 4.2v4.2h-4.2"/>'
    ),
    "smartphone": (
        '<rect x="7" y="3" width="10" height="18" rx="2"/>'
        '<path d="M10.5 17.5h3"/>'
    ),
}


# ---------------------------------------------------------------------------
# arknights（战术终端）图标：方头线段、45° 切角、每个图标至少一块实心。
# 和上面那套「圆头圆角线性图标」是**两种语言**，不能混用：
# 圆头描边 = 通用 App，方头 + 实心块 = 机件。只有 arknights 皮肤走这套，
# 其它皮肤仍然用上面的 ico()，互不影响。
_ARK: dict[str, str] = {
    # 芯片：外框切角 + 中心实心方块（AI 模型服务）
    "ai": '<path d="M4 5h16v10l-4 4H4Z"/><path d="M10 9h4v4h-4Z" class="f"/>',
    # 半实心方框（简洁模式）：上半实心
    "simple": '<path d="M4 5h16v14H4Z"/><path d="M4 5h16v5H4Z" class="f"/>',
    # 账号：方肩人形 + 底座实心
    "account": ('<path d="M12 6.6a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 1 0 0-5.2Z"/>'
                '<path d="M5 19v-2.6L8.4 13h7.2L19 16.4V19"/>'
                '<path d="M9 16.6h6V19H9Z" class="f"/>'),
    # 语言：A + 横杠 + 实心底点
    "lang": '<path d="M5 19 12 5l7 14"/><path d="M8 14h8"/><path d="M11 16h2v2h-2Z" class="f"/>',
    # 地图：三折面 + 东南角实心
    "map": '<path d="M3 6h18v12H3Z"/><path d="M9.5 6v12M14.5 6v12"/>'
           '<path d="M3 14h6.5v4H3Z" class="f"/>',
    # 路线：折线 + 两端实心方块
    "route": '<path d="M5 18 9.5 11 14 14 19 6"/><path d="M3.4 16.4h3.2v3.2H3.4Z" class="f"/>'
             '<path d="M17.4 4.4h3.2v3.2h-3.2Z" class="f"/>',
    # 心率/运动：折线 + 轴心块
    "sports": '<path d="M3 13h4l2-6 3 12 2.4-8H21"/><path d="M11 11h2v2h-2Z" class="f"/>',
    # 帮助：方框 + 问号 + 实心点
    "help": ('<path d="M4 4h16v16H4Z"/>'
             '<path d="M9.4 9.6a2.6 2.6 0 1 1 3.4 2.5c-.5.2-.8.7-.8 1.2v.7"/>'
             '<path d="M11.2 17h1.6v1.6h-1.6Z" class="f"/>'),
    # 列表 / 首页模块
    "layout": '<path d="M4 5h16v14H4Z"/><path d="M7 9h10M7 12.4h10"/>'
              '<path d="M7 15.4h5v2H7Z" class="f"/>',
    # 课表 / 日历
    "calendar": '<path d="M4 6h16v14H4Z"/><path d="M4 6h16v3.6H4Z" class="f"/>'
                '<path d="M8 13h3v3H8Z" class="f"/><path d="M13.6 13h3v3h-3Z"/>',
    # 导出：箭头出框
    "export": '<path d="M5 11v9h14v-9"/><path d="M12 16V4"/><path d="M8 8l4-4 4 4"/>'
              '<path d="M5 17h14v3H5Z" class="f"/>',
    # 导入：箭头入盘
    "import": '<path d="M5 11v9h14v-9"/><path d="M12 4v12"/><path d="M8 12l4 4 4-4"/>'
              '<path d="M5 17h14v3H5Z" class="f"/>',
    # 素材 / 回放：方框里一个实心三角
    "media": '<path d="M4 5h16v14H4Z"/><path d="M10 8.6 16 12l-6 3.4Z" class="f"/>',
    # 提醒：方铃 + 实心锤
    "alert": ('<path d="M6 16V10a6 6 0 0 1 12 0v6l1.4 2H4.6Z"/>'
              '<path d="M10.4 18.6h3.2v2h-3.2Z" class="f"/>'),
    # 诊断：感叹号
    "diag": '<path d="M4 4h16v16H4Z"/><path d="M11.1 7.4h1.8v7h-1.8Z" class="f"/>'
            '<path d="M11.1 16h1.8v1.8h-1.8Z" class="f"/>',
    # 文件：相框 + 实心角
    "files": '<path d="M4 5h16v14H4Z"/><path d="M4 5h6v6H4Z" class="f"/>',
    # 标尺（单位与显示）：刻度块 + 底线
    "ruler": '<path d="M3 9h18v6H3Z"/><path d="M7 9v3M11 9v3M15 9v3M19 9v3"/>'
             '<path d="M3 9h4v6H3Z" class="f"/>',
    # 锁（隐私与分享）：锁体实心 + 方弧锁梁
    "lock": '<path d="M6 11h12v9H6Z"/><path d="M8.6 11V8.4a3.4 3.4 0 0 1 6.8 0V11"/>'
            '<path d="M11 13.6h2v3.2h-2Z" class="f"/>',
    # 更新：向上箭头（细框）
    "update": '<path d="M4 4h16v16H4Z"/><path d="M12 16V8"/><path d="M8.6 11.4 12 8l3.4 3.4"/>',
}

_ARK_HEAD = ('<svg width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" '
             'stroke="currentColor" stroke-width="1.8" stroke-linecap="butt" '
             'stroke-linejoin="miter" aria-hidden="true">')


def ark(name: str, size: int = 18) -> str:
    """方舟图标：描边 + `class="f"` 的实心块（实心由 CSS 用 currentColor 填）。"""
    body = _ARK.get(name)
    if not body:
        return ""
    head = _ARK_HEAD.format(s=size)
    body = body.replace('class="f"/>', 'class="f" fill="currentColor" stroke="none"/>')
    return head + body + "</svg>"


def ico(name: str, size: int = 18, cls: str = "") -> str:
    """返回一个线性图标。未知 key 返回空串，不让页面因为拼错名字崩掉。"""
    path = ICONS.get(name)
    if not path:
        return ""
    c = f' class="{cls}"' if cls else ""
    return (
        f'<svg{c} width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" '
        'stroke-linejoin="round" aria-hidden="true">' + path + "</svg>"
    )


def sport_ico(kind: str, size: int = 18) -> str:
    """按活动 type 返回对应运动分类线性 SVG 图标。"""
    k = str(kind or "").lower()
    if any(x in k for x in ("run", "trail", "treadmill", "track")):
        name = "run"
    elif any(x in k for x in ("cycl", "bik", "ride")):
        name = "bike"
    elif "swim" in k:
        name = "swim"
    elif any(x in k for x in ("strength", "gym", "weight", "hiit", "train")):
        name = "strength"
    elif any(x in k for x in ("walk", "hik")):
        name = "walk"
    else:
        name = "sport"
    return ico(name, size)
