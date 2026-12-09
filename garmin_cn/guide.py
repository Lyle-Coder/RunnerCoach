# -*- coding: utf-8 -*-
"""新手引导：首启一屏 + 页内首次提示 + 帮助页 + 本地埋点。

为什么不做视频（2026-12-08 讨论的结论）
--------------------------------------
用户反馈「不太会用」，但录屏这条路性价比很低：App 两周一个样（2.1.62/63
就换了两个主题、加了中英双语），视频录完就开始过时；60 秒 720p 塞进 APK
是 10MB 的体积；而且真卡住的人不会先看完视频，他要的是「这一步怎么办」。

所以按 `docs/引导设计.md` 的四条原则做三层：

1. **首启一屏**（`overlay_html`）：只讲三件事，主按钮「去连接数据源」，
   次按钮「先随便看看」。只出现一次，状态记本地。
2. **页内首次提示**（`tip_html`）：每个 tab 第一次进入时，在数据旁边挂
   一行说明。看过就不再出现 —— 这才是 G4「渐进披露」的意思。
3. **帮助页**（`help_page`）：引导的终点，6 个折叠问答。

三条约束（都是踩过的）
----------------------
- **不弹窗、不蒙层遮操作**：首启那一次除外，且必须能一键跳过。
- **状态存本机** `data/guide.json`：跟着人走，不上传；换手机重来一次也无所谓，
  比在服务端建一张用户表干净。
- **埋点只落本地**：App 的定位是「数据只在本机」，为了统计引导效果去建
  云端上报，是拿主卖点换一个可有可无的指标。这里只记次数与时间，
  在「我的 → 存储占用」旁边能看到（`stats()`），要看就自己看。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

# 每个 tab 第一次进入时说的话。只讲「这一页是干什么的 + 下一步点什么」，
# 不解释概念 —— 概念交给「怎么算的」折叠。
TIPS = {
    "TODAY": ("只看一个数就够：顶部那个恢复度。",
              "比近 7 天平均高，今天可以上强度；低就先睡一觉。", "去看恢复度怎么算", "/help"),
    "COACH": ("教练页会结合恢复度和负荷给建议。",
              "关掉 AI 也能用：这一页的数据都来自你自己的记录。", "看建议怎么来的", "/help"),
    # 链接写 `/groups`（App 的真实路由）：网页版 `_webify` 会把它改写成 `/w`。
    # 以前写的 `/group` 两边都不存在，是个死链。
    "GROUP": ("小组页先把本周目标设了。",
              "一个人的榜单看不出什么，设完目标顺手邀请一位队友。", "去设本周目标", "/groups"),
    "HISTORY": ("这里按天看每一次训练。",
                "右上角筛选可以按月收紧；点任意一条进详情，能出图。", "打开最近一次", "/history"),
    # 文案要两端都成立：网页版没有「存储占用」（那是本机目录的事），
    # 也不能说「点右上角换配色」——网页版的调色板按钮现在有了（/app/theme），
    # 所以链接给 /theme，两边都能落地。
    "ME": ("账号、数据源、皮肤都在这一页。",
           "换配色点右上角；手机 App 里还能清旧安装包和导出的图。",
           "去换配色", "/theme"),
}

FLAG_NAME = "guide.json"


def _home() -> Path:
    from . import appapi as A

    return Path(A.HOME)


def _path(home=None) -> Path:
    return (Path(home) if home is not None else _home()) / "data" / FLAG_NAME


def load(home=None) -> dict:
    try:
        d = json.loads(_path(home).read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:      # noqa: BLE001
        return {}


def _save(d: dict, home=None) -> None:
    p = _path(home)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def seen(key: str, home=None) -> bool:
    return bool((load(home).get("seen") or {}).get(key))


def mark(key: str, home=None) -> None:
    d = load(home)
    d.setdefault("seen", {})[key] = int(time.time())
    _save(d, home)


def record(event: str, home=None) -> None:
    """本地计数。失败一律吞掉：埋点绝不能影响页面。"""
    d = load(home)
    st = d.setdefault("stats", {})
    st[event] = int(st.get(event) or 0) + 1
    _save(d, home)


def stats(home=None) -> dict:
    return dict(load(home).get("stats") or {})


def needs_onboard() -> bool:
    return not seen("onboard")


def tip_html(kicker: str) -> str:
    """当前页第一次进入时的提示条；看过或没有配置就返回空串。"""
    key = str(kicker or "").split(" ")[0].split("·")[0].strip().upper()
    if not key or key not in TIPS:
        return ""
    if seen("tip:" + key):
        return ""
    title, sub, more_label, more_href = TIPS[key]
    # 不在这里 mark：页面渲染可能被缓存/预渲染，标记要等用户真点了「知道了」。
    # 「知道了」是**表单提交**，不是 `onclick`：引导脚本曾经被塞进 `<style>`
    # 里执行不到，按钮就是死的（2026-12-08 用户报）。表单提交不需要 JS，
    # 服务端 303 回原页，代价只是一次刷新。
    return (
        f'<div class="gd-tip" id="gdTip">'
        f'<div class="gd-tip-t">{title}</div>'
        f'<div class="gd-tip-s">{sub}</div>'
        '<div class="gd-tip-a">'
        f'<a href="{more_href}">{more_label} ›</a>'
        '<form method="post" action="/__guide/ack">'
        f'<input type="hidden" name="key" value="tip:{key}">'
        '<button type="submit">知道了</button></form>'
        '</div></div>'
    )


def overlay_html(connect: str = "/connect") -> str:
    """首启一屏。只在「没做过引导」时由 ui.page 注入一次。

    两个按钮都是**真表单提交**（POST `/__guide/done`）：服务端记下状态再
    303 回原页/连接页。以前靠 `onclick="gdDone(...)"`，而那段脚本从来没执行过
    （被塞进 `<style>`），于是「先随便看看」点了毫无反应、主按钮跳去一个
    不存在的 `/connect`。
    """
    if not needs_onboard():
        return ""
    return (
        '<div class="gd-mask" id="gdMask">'
        '<div class="gd-card">'
        '<div class="gd-k">第一次用 · 大约三分钟</div>'
        '<div class="gd-h">先用三分钟，把它跑起来</div>'
        '<div class="gd-p">连通一个数据源，后面每天自动更新。</div>'
        '<div class="gd-step"><i>1</i><div><b>连接你的手表</b>'
        '<span>佳明 / 高驰 / 小米秤，授权一次就行</span></div></div>'
        '<div class="gd-step"><i>2</i><div><b>每天只看一个数</b>'
        '<span>今日页顶部的恢复度，决定今天怎么练</span></div></div>'
        '<div class="gd-step"><i>3</i><div><b>跑完自动出一张图</b>'
        '<span>长图带轨迹和配速，直接发群里</span></div></div>'
        '<form method="post" action="/__guide/done">'
        '<input type="hidden" name="action" value="connect">'
        f'<input type="hidden" name="next" value="{connect}">'
        '<button class="gd-go" type="submit">去连接数据源</button></form>'
        '<form method="post" action="/__guide/done">'
        '<input type="hidden" name="action" value="skip">'
        '<button class="gd-skip" type="submit">先随便看看</button></form>'
        '</div></div>'
    )


GD_CSS = """
.gd-tip{margin:0 0 12px;padding:11px 13px;border-radius:14px;
  background:var(--brand-soft);border:1px solid var(--line-brand)}
.gd-tip-t{font-size:14px;font-weight:500;line-height:1.45}
.gd-tip-s{font-size:11px;color:var(--ink2);line-height:1.55;margin-top:3px}
.gd-tip-a{display:flex;justify-content:space-between;align-items:center;
  gap:10px;margin-top:9px}
.gd-tip-a a{font-size:11px;color:var(--brand-ink);text-decoration:none}
.gd-tip-a button{font:inherit;font-size:11px;color:var(--ink3);background:none;
  border:0;padding:2px 0;cursor:pointer}
.gd-mask{position:fixed;inset:0;z-index:60;display:flex;align-items:center;
  justify-content:center;padding:20px;background:rgba(6,10,18,.72);
  backdrop-filter:blur(3px)}
.gd-card{width:100%;max-width:330px;border-radius:22px;padding:24px 20px 16px;
  background:var(--surface);border:1px solid var(--line-strong);
  box-shadow:0 30px 60px -30px rgba(0,0,0,.9)}
.gd-k{font-size:11px;color:var(--ink3);margin-bottom:12px}
.gd-h{font-size:20px;font-weight:600;line-height:1.35}
.gd-p{font-size:12px;color:var(--ink2);line-height:1.6;margin:6px 0 18px}
.gd-step{display:flex;gap:11px;margin-bottom:14px}
.gd-step i{flex:none;width:20px;height:20px;border-radius:50%;
  background:var(--brand-soft);color:var(--brand-ink);font-style:normal;
  font-size:11px;display:flex;align-items:center;justify-content:center}
.gd-step b{display:block;font-size:14px;font-weight:500;line-height:1.4}
.gd-step span{display:block;font-size:11px;color:var(--ink3);line-height:1.55}
.gd-go{display:block;width:100%;margin:20px 0 0;padding:12px;border-radius:14px;
  border:0;font:inherit;font-size:14px;font-weight:500;cursor:pointer;
  text-align:center;text-decoration:none;
  background:var(--brand);color:var(--ink-inv)}
.gd-skip{display:block;width:100%;margin-top:4px;padding:11px;background:none;
  border:0;color:var(--ink3);font:inherit;font-size:11px;cursor:pointer}
.gd-card form{margin:0}
.gd-tip-a form{margin:0}
"""

# 引导**不需要脚本**了：两个按钮都是表单提交，服务端记完状态就 303 回原页。
# 留一个空串是因为 `ui.page` 的那个槽还在（删掉它要动模板，不值当）。
GD_JS = ""


def help_page() -> str:
    """帮助页：引导讲不完的都在这儿，用折叠回答具体问题。"""
    from . import ui

    rows = [
        ("数据从哪来？",
         '两种情况：<b>有手表</b>就去「我的 → 账号与数据」授权佳明或高驰，'
         '授权一次，之后每天自动拉；<b>没有手表</b>也能用 —— 活动可以手动'
         '补录，体重可以在「我的」里连小米秤。'),
        ("恢复度是怎么算的？",
         '拿你最近 7 天的负荷和更长期的基线比：睡得够、负荷不高，分数就高。'
         '点分数下面那个「怎么算的」能看到当天用到的几个原始值。'
         '它不是医疗建议，只用来决定今天要不要上强度。'),
        ("跑完怎么出图？",
         '今日页右上角是出图入口；也可以从「历史」点进某一次训练，用那一页的'
         '分享按钮。出的是竖版长图，带轨迹、配速曲线和分圈，存到相册后直接发。'),
        ("小组怎么玩？",
         '「小组」页先设本周目标，再邀请队友。所有人的周跑量按让分规则折算成'
         '同一把尺子 —— 跑量少的人也能赢，具体规则在小组页的「玩法说明」里。'),
        ("太占空间了怎么办？",
         '「我的 → 数据与备份 → 存储清理」可以清掉旧安装包、旧代码包、导出'
         '中间件和超过保留期的导出图。那一页进去才开始统计（几千个文件，不该'
         '在 tab 页上每次都算）；清之前会列清单，两次点击才真删。'),
        ("界面能换吗？",
         '「我的 → 皮肤」里有 10 套配色；右上角可以切换中英文。'
         '这些都是本机设置，不影响数据。'),
    ]
    body = ['<div class="gd-help">']
    for q, a in rows:
        body.append(f'<details><summary>{q}</summary><div>{a}</div></details>')
    body.append('</div>')
    return ui.page(
        "HELP · 帮助", "帮助", "常见问题与下一步",
        "".join(body) + GD_JS,
        back=("返回我的", "/me"),
        css=GD_CSS + HELP_CSS,
        foot="还有没解决的？在「我的」页最下面能看到版本号，反馈时带上它。",
    )


HELP_CSS = """
.gd-help details{border-bottom:1px solid var(--line);padding:13px 0}
.gd-help summary{list-style:none;cursor:pointer;font-size:14px;
  font-weight:500;display:flex;justify-content:space-between;align-items:center}
.gd-help summary::-webkit-details-marker{display:none}
.gd-help summary::after{content:"+";color:var(--ink3);font-size:16px;
  font-weight:400;margin-left:10px}
.gd-help details[open] summary::after{content:"–"}
.gd-help details div{font-size:12px;color:var(--ink2);line-height:1.7;
  padding-top:8px}
.gd-help details div b{color:var(--ink)}
"""
