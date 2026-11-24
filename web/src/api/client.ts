/** 接口层：一个 fetch 封装，够用就好。
 *
 * 三条约定：
 * 1. 同源 + Cookie（服务端会话），不带 token，也不放 localStorage。
 * 2. 401 一律跳登录页：服务端在 `login` 字段里告诉前端该跳哪，
 *    前端不猜路径。
 * 3. 超时用 AbortSignal：跑步的人在地铁里，请求可能永远不返回；
 *    没有超时的话页面会一直转圈，比报错更糟。
 */

import { isNative } from "../lib/native";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const TIMEOUT_MS = 15_000;

/** 接口前缀。
 *
 * 默认空 —— 浏览器和「服务端同源托管」的壳都是同一个来源，直接 `/api/...`。
 * 只有把 SPA 打进原生壳（origin 变成 capacitor:// 或 file://）时才需要绝对
 * 地址，那时用 `VITE_API_BASE=https://…` 构建。
 *
 * 注意：**光有前缀还不够**。跨源时 Cookie（SameSite=Lax）不会跟着走，
 * 原生壳要么走同源本地服务，要么改成 Bearer 令牌。见 docs/rearch/native.md。
 */
const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

function goLogin(login?: string) {
  const to = login || "/app/login";
  // 已经在登录页就别再跳，避免登录页自己 401 时无限循环
  if (location.pathname.startsWith("/app/login")) return;
  location.href = `${API_BASE}${to}?next=${encodeURIComponent(location.pathname)}`;
}

async function request<T>(
  path: string,
  init: RequestInit & { timeoutMs?: number } = {},
): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), init.timeoutMs ?? TIMEOUT_MS);
  let res: Response;
  try {
    res = await fetch(API_BASE + path, {
      credentials: "same-origin",
      headers: { Accept: "application/json", ...(init.headers || {}) },
      ...init,
      signal: ctrl.signal,
    });
  } catch (e) {
    throw new ApiError(
      (e as Error)?.name === "AbortError" ? "请求超时，检查网络" : "网络不可用",
    );
  } finally {
    clearTimeout(timer);
  }

  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  const obj = (body ?? {}) as { ok?: boolean; error?: string; login?: string };

  if (res.status === 401) {
    // 装进 App 时没有登录页（那台「服务器」就在手机里），跳 /app/login 只会
    // 404。直接把原因抛给界面，状态条上会写出来。
    if (!isNative()) goLogin(obj.login);
    throw new ApiError("登录已过期", 401);
  }
  if (!res.ok || obj.ok === false) {
    throw new ApiError(obj.error || `请求失败（${res.status}）`, res.status);
  }
  return body as T;
}

export function getJSON<T>(path: string): Promise<T> {
  return request<T>(path);
}

export function postJSON<T>(path: string, body: unknown,
                            timeoutMs = 20_000): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    timeoutMs,
  });
}
