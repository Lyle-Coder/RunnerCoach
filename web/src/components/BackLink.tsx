/** 二级页的「‹ 上一级」。
 *
 * 上一级**不写死在页面里**，两处来源按顺序取（`lib/router.ts` 的 `useBack`）：
 *
 * 1. 你从哪来（历史条目上记着）——一个页面两个入口时，返回各回各家
 * 2. 页面树里的上一级——深链接进来、历史里空的时候兜底
 *
 * 写死地址会产生「同一个页面从两个入口进来、返回都回同一个地方」的分裂，
 * 交互树 §三 专门有一张表规定这件事。没有上一级（tab 根）就不渲染。
 *
 * 为什么不用「浏览器返回」按钮：手机上滑动手势/系统返回键已经有了，页内再放一个
 * 方向相反的按钮会互相打架。这里只在**有上一级**时出现，且点它是真回退（历史里
 * 那一条，滚动位置会恢复）。
 */
import { back, useBack, type RouteMeta } from "../lib/router";

export function BackLink({ meta }: { meta: RouteMeta }) {
  const target = useBack(meta);
  if (!target) return null;
  return (
    <button
      className="backlink"
      type="button"
      onClick={() => back(target.href)}
      aria-label={`返回${target.label}`}
    >
      <span aria-hidden="true">‹</span>
      {target.label}
    </button>
  );
}
