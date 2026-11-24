/** 界面覆盖样式（服务端下发的少量 CSS）。
 *
 * 为什么单独一层：改配色/间距不该发 22 MB 的 APK，也不该为此下发能执行的
 * Python（那等于把「服务端被拿下」升级成「手机执行任意代码」）。所以这一层
 * **只接受 CSS**，服务端和客户端都会校验（不许 `url()` / `@import` / `expression`）。
 *
 * 拿不到、为空、格式不对：一律什么都不做，界面用包里自带的那份。样式是锦上添花，
 * 不该成为打不开页面的原因。
 */
import { getJSON } from "../api/client";

interface UiOverride {
  ok: boolean;
  version: string;
  css: string;
}

export async function applyUiOverride(): Promise<void> {
  let css = "";
  try {
    const d = await getJSON<UiOverride>("/api/v1/ui");
    css = d?.css || "";
  } catch {
    return;
  }
  if (!css.trim()) return;
  let el = document.getElementById("rc-ui-override") as HTMLStyleElement | null;
  if (!el) {
    el = document.createElement("style");
    el.id = "rc-ui-override";
    document.head.appendChild(el);
  }
  el.textContent = css;
}
