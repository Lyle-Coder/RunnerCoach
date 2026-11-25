/** 路由：手写，不引 router 库。**一页一节点，返回逐级上退。**
 *
 * 为什么值得单独一个文件
 * ----------------------
 * M2 的 `useRoute()` 只回答「现在在哪一页」，没有「上一级是谁」。于是每条链接
 * 都写成绝对地址，返回靠浏览器历史——从「历史」进「某天」，再按返回，运气好回到
 * 历史，运气不好回到上一个 tab，甚至回到旧页面。这一类问题的共同点是：
 * **页面之间的关系没有写在任何地方**，只存在于每个按钮的 href 里。
 *
 * 这里把关系写进 `PARENT`：每个二级页的上一级、返回按钮上的字。规则来源是
 * `docs/交互树.md` §二（结构）与 §三（返回键）。新增页面时先在这张表里加一行，
 * 页面自己不用再想「返回去哪」。
 *
 * 另外两件事一起做，因为它们都依赖「知道自己在第几层」：
 *
 * 1. **不整页刷新**：拦截站内链接 → `pushState` → 只换 React 子树
 * 2. **返回恢复锚点**：离开时把 `scrollY` 记进当前历史条目，`popstate` 时放回去。
 *    以前返回是重新加载文档，滚动位置一律回到顶端，在 35 天的列表里点进某天再
 *    回来，得重新找到那一行。
 */
import { useEffect, useState } from "react";
import type { TabKey } from "../components/Nav";
import { legacyHref } from "./native";

export const BASE = "/next";

/** 记在 history.state 上的字段：层级、滚动位置、从哪来。带前缀，避免和别的库撞。 */
const K_DEPTH = "rcDepth";
const K_Y = "rcY";
const K_FROM = "rcFrom";

export interface RouteMeta {
  /** 底部导航高亮哪个 tab（二级页跟随所属 tab） */
  tab: TabKey;
  /** 上一级。没有就是 tab 根：返回＝回今日 / 退出。 */
  parent?: { href: string; label: string };
  /** 给标题与调试用 */
  title: string;
}

/** 返回按钮要显示什么。「从哪来」优先于「树上的上一级」。 */
export interface BackTarget {
  href: string;
  label: string;
}

/** 当前 URL 去掉 `/next` 前缀之后的部分（`/` 表示根）。 */
export function currentPath(): string {
  const p = location.pathname;
  if (!p.startsWith(BASE)) return "/";
  return p.slice(BASE.length).replace(/\/$/, "") || "/";
}

const DAY = /^\/day\/(\d{4}-\d{2}-\d{2})$/;
const PLAN_DAY = /^\/plan\/(\d{4}-\d{2}-\d{2})$/;
const GID = /^\/group\/(\d+)$/;

/** 页面树。**新增页面前先在这里加一行。** */
export function metaOf(path: string): RouteMeta {
  if (DAY.test(path)) {
    return {
      tab: "history",
      title: "这一天",
      parent: { href: `${BASE}/history`, label: "历史" },
    };
  }
  if (PLAN_DAY.test(path)) {
    return {
      // 一天两用：从「本周计划」进来是改课，从「某一天」进来是看那天的安排。
      // 树上的上一级写计划；真实来路由 `useBack()` 覆盖（见文件头第 2 条）。
      tab: "plan",
      title: "改这天的课",
      parent: { href: `${BASE}/plan`, label: "本周计划" },
    };
  }
  if (GID.test(path)) {
    return {
      tab: "group",
      title: "小组",
      // 带 list=1：单组用户不带的话会被「单组直达」又弹回同一个组，
      // 按完返回看着像没反应（交互树 §三 同一条）。
      parent: { href: `${BASE}/group?list=1`, label: "小组" },
    };
  }
  switch (path) {
    case "/plan":
      // 今日页已放弃（2.1.10）：返回回旧首页，别把人送回新版今日。
      return { tab: "plan", title: "本周计划",
               parent: { href: legacyHref("today", "/app"), label: "今日" } };
    case "/history":
      return { tab: "history", title: "历史" };
    case "/group":
      return { tab: "group", title: "小组" };
    case "/me":
      return { tab: "me", title: "我的" };
    case "/event":
      // 备赛：从教练进来，返回也回教练。旧的 /event 303 到这里（?slug= 保留）
      return { tab: "coach", title: "备赛", parent: { href: `${BASE}/ai`, label: "教练" } };
    case "/event/new":
      // 新建赛事是备赛的二级页：提交完直接跳进新赛事，返回不该退回表单
      return { tab: "coach", title: "新建赛事", parent: { href: `${BASE}/event`, label: "备赛" } };
    case "/account":
      // 「我的」下面的叶子页。从小组进来的旧流程仍走旧页（返回写「返回小组」），
      // SPA 这一条是「我的 → 账号」。
      return { tab: "me", title: "账号", parent: { href: `${BASE}/me`, label: "我的" } };
    case "/posture":
      // 旧页是从「教练 → 力量」整页跳过去的；这里保持同一条来路
      return { tab: "coach", title: "体态评估", parent: { href: `${BASE}/ai`, label: "教练" } };
    case "/ai/weight":
      return { tab: "coach", title: "体重", parent: { href: `${BASE}/ai`, label: "教练" } };
    case "/ai/settings":
      // 模型服务：从教练页进，返回回教练
      return { tab: "coach", title: "模型服务", parent: { href: `${BASE}/ai`, label: "教练" } };
    case "/ai/chat":
      // 对话是教练下面的二级页：一页一件事（消息流 + 输入框要吃满一屏）
      return { tab: "coach", title: "对话", parent: { href: `${BASE}/ai`, label: "教练" } };
    case "/ai":
      // 教练是 tab 根：没有返回按钮，靠底部导航切换
      return { tab: "coach", title: "教练" };
    case "/training":
      // 旧页的返回是「训练计划」，这里保持同一条：导入是从计划里派生出来的动作
      return { tab: "plan", title: "导入训练", parent: { href: `${BASE}/plan`, label: "本周计划" } };
    case "/privacy":
      return { tab: "me", title: "隐私说明", parent: { href: `${BASE}/me`, label: "我的" } };
    case "/files":
      // 产物清单：只在那台手机上有（output 目录），云端回 501 并说明原因
      return { tab: "me", title: "导出文件", parent: { href: `${BASE}/me`, label: "我的" } };
    case "/sports":
      // 「我的」下面的叶子页。旧页 /sports 只有本机能开（要回环 + 页面令牌），
      // 搬进 SPA 之后返回按钮也就不用跳出新界面了。
      return { tab: "me", title: "运动设置", parent: { href: `${BASE}/me`, label: "我的" } };
    default:
      return { tab: "today", title: "今日" };
  }
}

/* ------------------------------------------------------------------ */
/* 历史栈：层级与锚点                                                   */
/* ------------------------------------------------------------------ */
const listeners = new Set<() => void>();

function emit(): void {
  for (const fn of listeners) fn();
}

function depth(): number {
  const st = history.state as Record<string, unknown> | null;
  return Number(st?.[K_DEPTH] ?? 0) || 0;
}

/** 当前条目最近一次的滚动位置（滚动时更新，离开时写进 history.state）。 */
let lastY = 0;

function samePath(to: string): boolean {
  return to === location.pathname + location.search;
}

/** 站内跳转。`replace` 给「同页换参数」用（筛选、页码），不往栈里堆条目。 */
export function navigate(to: string, opts: { replace?: boolean } = {}): void {
  if (samePath(to)) {
    // 同一个地址（比如点了当前 tab）：回到顶部，不新增历史
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  const next = opts.replace ? depth() : depth() + 1;
  // 「从哪来」记在新条目上：返回按钮的字与去处都以它为准。这样一个页面有
  // 两个入口时，返回各回各家，而不是按页面树猜一个可能不对的地方。
  const from: BackTarget = {
    href: location.pathname + location.search,
    label: metaOf(currentPath()).title,
  };
  try {
    if (!opts.replace) {
      history.replaceState({ ...(history.state || {}), [K_DEPTH]: depth(),
        [K_Y]: Math.round(window.scrollY) }, "");
      history.pushState({ [K_DEPTH]: next, [K_Y]: 0, [K_FROM]: from }, "", to);
    } else {
      // 同页换参数：保留原来那条的「从哪来」，否则筛选一次返回标签就丢了
      history.replaceState({ ...(history.state || {}), [K_DEPTH]: next, [K_Y]: 0 },
        "", to);
    }
  } catch {
    location.href = to;      // 极端情况（比如 state 太大）：退回整页跳转
    return;
  }
  if (!opts.replace) window.scrollTo(0, 0);
  emit();
}

/** 页面里的「‹ 上一级」。栈里有上一级就真回退（锚点会恢复），没有就跳到上一级。 */
export function back(fallback: string): void {
  if (depth() > 0) {
    history.back();
    return;
  }
  navigate(fallback, { replace: true });
}

/** 返回按钮现在该写什么、点了去哪。
 *
 * 顺序：
 * 1. **你从哪来**（`history.state.rcFrom`）：同一页面两个入口时，返回各回各家
 *    （计划 / 某天 都能进「改这天的课」，返回就分别是那两页）
 * 2. 页面树里的上一级（深链接、新标签页打开时历史里什么都没有）
 * 3. 都没有 → 不显示返回（tab 根）
 */
export function useBack(meta: RouteMeta): BackTarget | null {
  const st = (typeof history !== "undefined" ? history.state : null) as
    | Record<string, unknown>
    | null;
  const from = st?.[K_FROM] as BackTarget | undefined;
  const here = typeof location !== "undefined"
    ? location.pathname + location.search
    : "";
  if (from && from.href && from.label && from.href !== here) return from;
  return meta.parent ?? null;
}

export function usePath(): string {
  const [p, setP] = useState(currentPath);
  useEffect(() => {
    const on = () => setP(currentPath());
    listeners.add(on);
    return () => {
      listeners.delete(on);
    };
  }, []);
  return p;
}

/* ------------------------------------------------------------------ */
/* 安装：链接拦截 + 返回恢复 + 原生返回键                                */
/* ------------------------------------------------------------------ */
let installed = false;

export function installRouter(): void {
  if (installed || typeof window === "undefined") return;
  installed = true;

  // 1) 站内链接一律走 pushState。外链、`target`、`download`、按住修饰键：不拦。
  document.addEventListener("click", (ev) => {
    if (ev.defaultPrevented || ev.button !== 0) return;
    if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    const a = (ev.target as HTMLElement | null)?.closest?.("a");
    if (!a) return;
    const href = a.getAttribute("href") || "";
    if (!href.startsWith(BASE)) return;          // 旧页面（/ai、/groups…）整页跳
    if (a.target && a.target !== "_self") return;
    if (a.hasAttribute("download")) return;
    ev.preventDefault();
    navigate(href);
  });

  // 2) 滚动位置：持续记，popstate 时放回去
  const onScroll = () => {
    lastY = Math.round(window.scrollY);
  };
  window.addEventListener("scroll", onScroll, { passive: true });

  window.addEventListener("popstate", (ev) => {
    emit();
    const st = ev.state as Record<string, unknown> | null;
    const want = Number(st?.[K_Y] ?? lastY ?? 0) || 0;
    // 新页面还没渲染完时文档很矮，scrollTo 会被夹到 0；等一帧、再补一次。
    const put = () => window.scrollTo(0, want);
    requestAnimationFrame(put);
    setTimeout(put, 60);
  });

  // 3) 原生返回键：由 Kotlin 调，返回 "1" 表示已消费、"exit" 表示退出 App。
  (window as unknown as { __rcBack?: () => string }).__rcBack = () => {
    if (depth() > 0) {
      history.back();
      return "1";
    }
    const p = currentPath();
    const meta = metaOf(p);
    if (meta.parent) {
      // 深链接直接进来的（历史里没有上一级）：跳到上一级，别再退出去
      navigate(meta.parent.href, { replace: true });
      return "1";
    }
    if (p === "/") return "exit";     // 今日根页 → 退出（交互树 §三）
    navigate(BASE, { replace: true }); // 其它 tab 根 → 回今日
    return "1";
  };
}
