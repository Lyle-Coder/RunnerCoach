/** 二级页的「‹ 上一级」。
 *
 * 上一级从页面树里取（`lib/router.ts` 的 `metaOf`），页面自己不写死返回地址——
 * 写死就会出现「同一个页面从两个入口进来、返回各回各家」的分裂，交互树 §三
 * 专门有一张表规定这件事。没有上一级（tab 根）就不渲染。
 *
 * 为什么不用「浏览器返回」按钮：手机上滑动手势/系统返回键已经有了，页内再放一个
 * 方向相反的按钮会互相打架。这里只在**有上一级**时出现，且点它是真回退（历史里
 * 那一条，滚动位置会恢复）。
 */
import { back, type RouteMeta } from "../lib/router";

export function BackLink({ meta }: { meta: RouteMeta }) {
  if (!meta.parent) return null;
  return (
    <button
      className="backlink"
      type="button"
      onClick={() => back(meta.parent!.href)}
      aria-label={`返回${meta.parent.label}`}
    >
      <span aria-hidden="true">‹</span>
      {meta.parent.label}
    </button>
  );
}
