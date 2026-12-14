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
    "TODAY": ("每天先看顶部恢复度",
              "状态好就按计划练，偏低时可以适当减量或休息。", "了解计算方式", "/help"),
    "COACH": ("结合恢复度与负荷给出建议",
              "未开启 AI 时也会依据你的训练记录提供参考。", "了解建议来源", "/help"),
    "GROUP": ("先定一个本周目标",
              "设好目标后可以邀请跑友入组，一起记录每周进度。", "去设置目标", "/groups"),
    "HISTORY": ("按周、月、年回顾每次训练",
                "可切换时间维度或运动类型，点击任意记录查看详情与分享图。", "查看使用帮助", "/help"),
    "ME": ("设备连接、数据备份与外观都在这里",
           "点击右上角图标可切换界面皮肤，也可以管理本地缓存。",
           "去切换皮肤", "/theme"),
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
        '<div class="gd-k">欢迎使用 RunnerCoach</div>'
        '<div class="gd-h">三步开启你的训练记录</div>'
        '<div class="gd-p">连接常用设备后，每日数据与分析会自动同步更新。</div>'
        '<div class="gd-step"><i>1</i><div><b>连接手表或体脂秤</b>'
        '<span>支持佳明、高驰、华为健康与小米体脂秤，授权一次即可</span></div></div>'
        '<div class="gd-step"><i>2</i><div><b>每天一眼看懂状态</b>'
        '<span>结合睡眠、HRV 与近期负荷，给出当日训练建议</span></div></div>'
        '<div class="gd-step"><i>3</i><div><b>跑完自动生成分享图</b>'
        '<span>含路线轨迹、配速曲线与分圈数据，保存即可分享</span></div></div>'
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
.gd-tip{margin:0 0 12px;padding:12px 14px 4px;border-radius:14px;
  background:var(--brand-soft);border:1px solid var(--line-brand)}
.gd-tip-t{font-size:14px;font-weight:600;line-height:1.45;color:var(--ink)}
.gd-tip-s{font-size:12px;color:var(--ink-2);line-height:1.55;margin-top:3px}
.gd-tip-a{display:flex;justify-content:space-between;align-items:center;
  gap:10px;margin-top:2px}
.gd-tip-a a{display:inline-flex;align-items:center;min-height:44px;
  font-size:12px;font-weight:600;color:var(--brand-ink);text-decoration:none}
.gd-tip-a button{display:inline-flex;align-items:center;min-height:44px;
  font:inherit;font-size:12px;color:var(--ink-3);background:none;
  border:0;padding:0 4px;cursor:pointer}
.gd-mask{position:fixed;inset:0;z-index:60;display:flex;align-items:center;
  justify-content:center;padding:20px;background:rgba(6,10,18,.74);
  backdrop-filter:blur(6px)}
.gd-card{width:100%;max-width:340px;border-radius:18px;padding:24px 20px 14px;
  background:var(--surface);border:1px solid var(--line-strong);
  box-shadow:var(--e2)}
.gd-k{font-size:11px;font-weight:600;letter-spacing:.6px;color:var(--brand-ink);margin-bottom:10px}
.gd-h{font-size:20px;font-weight:600;line-height:1.35;color:var(--ink)}
.gd-p{font-size:12px;color:var(--ink-2);line-height:1.6;margin:6px 0 18px}
.gd-step{display:flex;gap:12px;margin-bottom:14px;align-items:flex-start}
.gd-step i{flex:none;width:22px;height:22px;border-radius:50%;margin-top:1px;
  background:var(--brand-soft);color:var(--brand-ink);font-style:normal;
  font-size:11px;font-weight:600;display:flex;align-items:center;justify-content:center}
.gd-step b{display:block;font-size:14px;font-weight:600;line-height:1.4;color:var(--ink)}
.gd-step span{display:block;font-size:12px;color:var(--ink-3);line-height:1.5;margin-top:2px}
.gd-go{display:flex;align-items:center;justify-content:center;width:100%;min-height:44px;
  margin:18px 0 0;padding:0 16px;border-radius:14px;
  border:0;font:inherit;font-size:14px;font-weight:600;cursor:pointer;
  text-align:center;text-decoration:none;
  background:var(--brand);color:var(--ink-inv)}
.gd-skip{display:flex;align-items:center;justify-content:center;width:100%;min-height:44px;
  margin-top:4px;padding:0 12px;background:none;
  border:0;color:var(--ink-3);font:inherit;font-size:12px;cursor:pointer}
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
         '<b>使用运动手表</b>可在「我的」页面授权连接佳明、高驰或华为健康，'
         '授权一次后每天自动同步；<b>没有手表</b>也可手动记录饮食与午睡，'
         '或连接小米体脂秤同步体重。'),
        ("恢复度是怎么算的？",
         '结合睡眠、HRV、静息心率与近期训练负荷，对照你近 28 天的个人基线综合打分。'
         '点击分数下方的「怎么算的」可查看当日分项明细。分数仅作训练强度参考，不作为医疗建议。'),
        ("跑完怎么生成分享图？",
         '从「历史」或今日页最近活动点进任意一次训练，即可生成带轨迹、配速曲线与分圈的分享长图；'
         '也可以在「我的 → 导出今日看板」保存每日训练看板。'),
        ("小组怎么玩？",
         '在「小组」页创建或加入训练小组，设好本周目标即可参与周榜与荣誉评选。'
         '榜单按综合表现与目标完成度计分，跑量不同也能同场比拼。'),
        ("占空间较多怎么办？",
         '前往「我的 → 数据与备份 → 存储清理」，可清理过期的导出图、临时缓存与历史更新文件。'
         '扫描完成后会列出明细，二次确认才会删除，不影响已同步的训练数据。'),
        ("界面皮肤和语言能换吗？",
         '点击「我的」右上角调色板图标可切换 10 套界面配色；在「我的 → 设置」中可切换中英文，'
         '更改即时生效，不影响已有数据。'),
    ]
    body = ['<div class="gd-help">']
    for q, a in rows:
        body.append(f'<details><summary>{q}</summary><div>{a}</div></details>')
    body.append('</div>')
    return ui.page(
        "HELP · 帮助", "使用帮助", "常见问题与上手指南",
        "".join(body) + GD_JS,
        back=("返回我的", "/me"),
        css=GD_CSS + HELP_CSS,
        foot="仍有疑问可在「我的 → 关于」查看版本号并反馈。",
    )


HELP_CSS = """
.gd-help details{border-bottom:1px solid var(--line);padding:4px 0}
.gd-help summary{list-style:none;cursor:pointer;font-size:14px;min-height:44px;
  font-weight:600;display:flex;justify-content:space-between;align-items:center}
.gd-help summary::-webkit-details-marker{display:none}
.gd-help summary::after{content:"+";color:var(--ink-3);font-size:16px;
  font-weight:400;margin-left:10px}
.gd-help details[open] summary::after{content:"–"}
.gd-help details div{font-size:12px;color:var(--ink-2);line-height:1.7;
  padding:2px 0 12px}
.gd-help details div b{color:var(--ink)}
"""
