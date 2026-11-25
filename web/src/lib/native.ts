/** 宿主编译期/运行期告诉 SPA 的事。
 *
 * 云端（浏览器）里什么都没有，一切按默认走；App 内嵌时由 `garmin_cn/serve.py`
 * 往 `index.html` 里插一段 `window.RC_NATIVE`。同源页面自己看不出「我是被装进
 * App 的」，只能靠宿主告知。
 *
 * 目前只用来解决一件事：底部导航里教练 / 小组 / 我的还没搬进 SPA，App 里的
 * 地址是 `/ai`、`/groups`、`/me`，云端是 `/app/ai`、`/w`、`/app/me`。
 */
export interface NativeRuntime {
  /** 还在旧页面上的几页 */
  legacy?: {
    today?: string;
    coach?: string;
    group?: string;
    history?: string;
    /** 备赛：新版那页放弃后，SPA 里所有赛事链接都回旧页 */
    event?: string;
    me?: string;
  };
  /** 接口前缀（本机就是 /api/v1） */
  api?: string;
}

declare global {
  interface Window {
    RC_NATIVE?: NativeRuntime;
  }
}

export function nativeRuntime(): NativeRuntime | null {
  if (typeof window === "undefined") return null;
  return window.RC_NATIVE ?? null;
}

export function isNative(): boolean {
  return nativeRuntime() !== null;
}

/** 旧页面地址：App 里用宿主注入的，浏览器里用云端的。 */
export function legacyHref(
  key: "today" | "coach" | "group" | "history" | "event" | "me",
  fallback: string,
): string {
  return nativeRuntime()?.legacy?.[key] || fallback;
}

/** 调 App 的 JS 桥（`window.GC.action`）。返回 true 表示宿主接住了。
 *
 * 网页版没有这个桥，调用方据此退回到「打开旧页」这类兜底——比给一个点了没反应
 * 的按钮好。旧页面和 SPA 用的是同一个桥，Kotlin 那边不用改。
 */
export function gcAction(name: string): boolean {
  const gc = (window as unknown as { GC?: { action?: (n: string) => void } }).GC;
  if (!gc?.action) return false;
  gc.action(name);
  return true;
}
