/** 账号（`/next/account`）：登录 / 昵称 / 退出 / 注销。
 *
 * 令牌只在本机配置文件里（`garmin_cn/account.py`），所以这些操作只能在 App 里
 * 做；网页版走的是会话 Cookie，另一套。云端这条接口明确回 501。
 *
 * 登录是两步：先发验证码，再填码登录。内测渠道会把验证码回显（`dev_code`），
 * 页面直接显示出来，省得去翻服务端日志。
 */
import { getJSON, postJSON } from "./client";

export interface AccountHome {
  ok: boolean;
  logged_in: boolean;
  label: string;
  hint: string;
  nickname: string;
  profile_error: string;
  base: string;
  configured: boolean;
  note: string;
  error?: string;
}

export function fetchAccount(): Promise<AccountHome> {
  return getJSON<AccountHome>("/api/v1/account");
}

export interface ActReply {
  ok: boolean;
  data?: {
    dev_code?: string;
    channel?: string;
    notice?: string;
    account?: string;
    label?: string;
    nickname?: string;
  };
  error?: string;
}

async function act(
  action: string,
  body: Record<string, unknown>,
  timeoutMs = 20_000,
): Promise<ActReply> {
  return postJSON<ActReply>(`/api/v1/account/${action}`, body, timeoutMs);
}

/** 发验证码。成功时 `data.dev_code` 可能有值（内测渠道）。 */
export function sendCode(account: string): Promise<ActReply> {
  return act("send", { account });
}

/** 验证码登录；`nickname` 只在服务端判定为新账号时生效。 */
export function login(
  account: string,
  code: string,
  nickname = "",
): Promise<ActReply> {
  return act("login", { account, code, nickname });
}

export function setNickname(nickname: string): Promise<ActReply> {
  return act("nickname", { nickname });
}

export function logoutAccount(): Promise<ActReply> {
  return act("logout", {});
}

/** 注销：不可恢复。调用方必须先做两步确认。 */
export function deleteAccount(): Promise<ActReply> {
  return act("delete", { confirm: "1" }, 30_000);
}
