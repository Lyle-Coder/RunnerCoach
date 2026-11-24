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
  legacy?: { coach?: string; group?: string; me?: string };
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
  key: "coach" | "group" | "me",
  fallback: string,
): string {
  return nativeRuntime()?.legacy?.[key] || fallback;
}
