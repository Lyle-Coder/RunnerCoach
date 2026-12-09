# -*- coding: utf-8 -*-
"""界面语言的唯一入口。

为什么不做 gettext 全量重构
----------------------------
这个 App 的页面是大量 f-string 直接拼出来的（约两千处中文字面量），
一次性给每个字符串套 `_()` 会把现有自检、截图基线、导出图全部推倒重来。
这里采用「中文原文 = key」的混合方案：

* `t("中文")`：给逻辑层/动态句子用，中文模式原样返回，英文查表；
* `localize_html()`：在页面出口统一翻文本节点和少量可见属性。
  中文模式零开销，英文模式只翻字典里有的条目，没翻到的继续显示中文，
  可以按页面逐步补词条，不会把页面结构改坏；
* `PATTERNS`：带数字/日期的动态句子，用正则 + 英文模板处理。

语言来源优先级：显式 `use_lang()` > 环境变量 `RC_LANG` > config.json。
"""
from __future__ import annotations

import html as _html
import os
import re
from contextlib import contextmanager

LANGS = ("zh", "en")
_CTX: list[str] = []
_CACHE: dict[str, object] = {"key": None, "lang": ""}


def _valid(lang: str | None) -> str:
    lang = (lang or "").strip().lower()[:2]
    return lang if lang in LANGS else ""


def _config() -> str:
    # 一页会调用几十次 current()/t()；每次都读 config.json 太浪费。
    # 缓存键用文件 mtime：语言切换会写文件，下一次请求一定能看到新值。
    try:
        from . import appapi as A

        try:
            st = A.CONFIG.stat()
            key = (str(A.CONFIG), st.st_mtime_ns, st.st_size)
        except OSError:
            key = (str(A.CONFIG), 0, 0)
        if _CACHE.get("key") == key:
            return str(_CACHE.get("lang") or "")
        got = _valid(A.lang())
    except Exception:      # 配置坏了/单元测试环境：退回中文
        key, got = None, ""
    _CACHE["key"] = key
    _CACHE["lang"] = got
    return got


def current() -> str:
    """当前语言。`zh` 是默认值，保持所有旧行为。"""
    if _CTX:
        return _CTX[-1]
    return _valid(os.environ.get("RC_LANG")) or _config() or "zh"


def is_en() -> bool:
    return current() == "en"


@contextmanager
def use_lang(lang: str):
    """只影响当前上下文（渲染子进程/单次导出），不写配置。"""
    _CTX.append(_valid(lang) or "zh")
    try:
        yield
    finally:
        _CTX.pop()


def t(zh: str, **kw) -> str:
    """逻辑文案：中文原文做 key，英文查表。

    带占位符的句子写 `t("恢复度 {score}", score=79)`；中文模式和英文都走
    同一套 format，数字不会因为切换语言丢掉。
    """
    if not is_en():
        return zh.format(**kw) if kw else zh
    out = translate_text(zh)
    return out.format(**kw) if kw else out


def translate_text(zh: str) -> str:
    """精确词条 → 动态正则 → 标点组合 → 原文。"""
    if not zh:
        return zh
    from . import en as _EN

    # JS 里常见 `'恢复度 ' + score` 这种前后带空格的片段：保留空格再查。
    if zh != zh.strip():
        core = zh.strip()
        got = translate_text(core)
        if got != core:
            lead = zh[:len(zh) - len(zh.lstrip())]
            tail = zh[len(zh.rstrip()):]
            return lead + got + tail
    hit = _EN.TEXT.get(zh)
    if hit is not None:
        return hit
    for rx, repl in _EN.PATTERNS:
        m = rx.fullmatch(zh)
        if m:
            return m.expand(repl)
    # 标签组合：`今日 · 恢复度` / `睡眠 · 12/08` / `评分 69 · 近 7 天少睡 3.1 小时`。
    # 只有每一段都能翻（或本来就是数字/日期）才拼英文，避免把整句拆坏。
    if " · " in zh:
        outs: list[str] = []
        ok = True
        for part in zh.split(" · "):
            if re.fullmatch(r"[\d\s/.:%+\-–—]+", part):
                outs.append(part)
                continue
            got = translate_text(part)
            if got == part:
                ok = False
                break
            outs.append(got)
        if ok:
            return " · ".join(outs)
    return zh


# 只翻「用户能看见的文字」属性。href/class/id/data-*/value 一律不碰：
# value 可能是用户昵称或表单枚举，翻了会改提交内容。
_ATTRS = ("title", "placeholder", "aria-label", "alt")
_ATTR_RX = re.compile(
    r'(\s(?:title|placeholder|aria-label|alt)\s*=\s*)(["\'])(.*?)\2',
    re.S | re.I)
_BLOCK_RX = re.compile(r"(<script\b.*?</script>|<style\b.*?</style>)", re.S | re.I)
_TAG_RX = re.compile(r"(<[^>]+>)", re.S)
_WS_RX = re.compile(r"^(\s*)(.*?)(\s*)$", re.S)


def _esc(s: str) -> str:
    return _html.escape(s, quote=False)


def _translate_attr(m: re.Match) -> str:
    raw = m.group(3)
    core = _html.unescape(raw)
    out = translate_text(core)
    if out == core:
        return m.group(0)
    return m.group(1) + m.group(2) + _html.escape(out, quote=True) + m.group(2)


def _translate_tag(tag: str) -> str:
    # 属性值里可能有中文（title/placeholder/aria-label/alt）
    return _ATTR_RX.sub(_translate_attr, tag)


def _translate_text_node(node: str) -> str:
    if not node:
        return node
    lead, core, tail = _WS_RX.match(node).groups()      # type: ignore[union-attr]
    if not core:
        return node
    plain = _html.unescape(core)
    out = translate_text(plain)
    if out == plain:
        return node
    return lead + _esc(out) + tail


def localize_html(doc: str) -> str:
    """把一页 HTML 里能翻的文本翻成英文；中文模式原样返回。"""
    if not is_en() or not doc:
        return doc
    out: list[str] = []
    # script/style 整段保留：里面的 JS/CSS 文案要单独走 t() 或 JS 字典，
    # 不能用正则硬翻，否则会把代码改坏。
    for i, chunk in enumerate(_BLOCK_RX.split(doc)):
        if i % 2:                      # 命中的 script/style 块
            out.append(chunk)
            continue
        for part in _TAG_RX.split(chunk):
            if not part:
                continue
            if part.startswith("<"):
                out.append(_translate_tag(part))
            else:
                out.append(_translate_text_node(part))
    doc = "".join(out)
    # 语言标记跟实际语言一致，读屏和浏览器断行规则才不会错。
    doc = re.sub(r'(<html\b[^>]*\blang=)(["\']).*?\2', r'\1\2en\2', doc, count=1)
    return doc


def any_cjk(s: str) -> bool:
    """测试用：页面里是否还有中文。用户数据（活动名/地名）需调用方排除。"""
    return bool(re.search(r"[\u4e00-\u9fff]", s or ""))


def ai_rule() -> str:
    """给模型的语言指令。所有 AI 功能的 system prompt 末尾都拼这一条。

    英文模式下不只翻译界面：模型输出、点评、饮食识别、体态判读的
    自然语言字段都必须英文，否则用户会看到「英文界面 + 中文回答」。
    JSON 字段名、数字、单位、活动名和地名不动。
    """
    if is_en():
        return ("\n\nLanguage: write every natural-language field in English. "
                "Keep digits, units, JSON keys, activity names and place names unchanged.")
    return "\n\nLanguage: 用中文写所有自然语言字段。"


_CLIENT_JS = r"""
<script>(function(){
  if (window.__rcI18n) return;
  window.__rcI18n = 1;
  var D = __DICT__, P = __PATS__.map(function(x){ return [new RegExp(x[0]), x[1]]; });
  function tr(s) {
    if (!s) return s;
    var m = /^(\s*)([\s\S]*?)(\s*)$/.exec(s);
    var lead = m[1] || "", core = m[2] || "", tail = m[3] || "";
    if (!core) return s;
    if (D[core]) return lead + D[core] + tail;
    if (core.indexOf(' · ') >= 0) {
      var ps = core.split(' · '), out = [], ok = true;
      for (var i = 0; i < ps.length; i++) {
        var p = ps[i];
        if (/^[\d\s\/.:%+\-–—]+$/.test(p)) { out.push(p); continue; }
        if (!D[p]) { ok = false; break; }
        out.push(D[p]);
      }
      if (ok) return lead + out.join(' · ') + tail;
    }
    for (var k = 0; k < P.length; k++) {
      var rx = P[k][0];
      if (rx.test(core)) return lead + core.replace(rx, P[k][1]) + tail;
    }
    return s;
  }
  function attrs(el) {
    if (!el || el.nodeType !== 1) return;
    ['title','placeholder','aria-label','alt'].forEach(function(k){
      var v = el.getAttribute && el.getAttribute(k);
      if (v) { var t = tr(v); if (t !== v) el.setAttribute(k, t); }
    });
  }
  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      var p = root.parentNode;
      if (p && !/^(SCRIPT|STYLE)$/.test(p.nodeName)) {
        var t = tr(root.nodeValue);
        if (t !== root.nodeValue) root.nodeValue = t;
      }
      return;
    }
    if (root.nodeType !== 1 && root.nodeType !== 9) return;
    attrs(root);
    if (root.querySelectorAll) {
      root.querySelectorAll('[title],[placeholder],[aria-label],[alt]').forEach(attrs);
    }
    var w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var n;
    while ((n = w.nextNode())) {
      var pp = n.parentNode;
      if (pp && /^(SCRIPT|STYLE)$/.test(pp.nodeName)) continue;
      var v = tr(n.nodeValue);
      if (v !== n.nodeValue) n.nodeValue = v;
    }
  }
  function boot(){ walk(document.body); if (document.title) document.title = tr(document.title); }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, {once:true});
  } else { boot(); }
  new MutationObserver(function(ms){
    for (var i = 0; i < ms.length; i++) {
      var m = ms[i];
      if (m.type === 'characterData') { walk(m.target); continue; }
      if (m.type === 'attributes') { attrs(m.target); continue; }
      for (var j = 0; j < m.addedNodes.length; j++) walk(m.addedNodes[j]);
    }
  }).observe(document.documentElement, {childList:true, subtree:true, characterData:true,
                                        attributes:true, attributeFilter:['title','placeholder','aria-label','alt']});
})();</script>
"""


def client_js() -> str:
    """英文模式下注入的 DOM 翻译器：兜住 JS 后来生成的文字。

    服务端只能翻首屏 HTML；教练页的 tab、聊天、设置抽屉都是 JS 画的。
    这里在浏览器里对文本节点做同一份字典的替换，再加一个 MutationObserver，
    新节点也会翻。只动 DOM 文字，不碰 JS 逻辑；中文模式零字节。
    """
    if not is_en():
        return ""
    import json

    from . import en as _EN

    # 只带短词条也行，但长句/说明也由 JS 生成（例如体重解读的空态），
    # 一并带上；本地页面多几十 KB 可以接受。
    payload = json.dumps(_EN.TEXT, ensure_ascii=False, separators=(",", ":"))
    pats = []
    for rx, repl in _EN.PATTERNS:
        src = "^" + rx.pattern + "$"
        dst = re.sub(r"\\(\d)", r"$\1", repl)
        pats.append([src, dst])
    return (_CLIENT_JS.replace("__DICT__", payload)
            .replace("__PATS__", json.dumps(pats, ensure_ascii=False)))
