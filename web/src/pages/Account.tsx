/** 账号（`/next/account`）。
 *
 * 旧页是「表单 POST + 303」，登录、改昵称、退出、注销各走一条表单。搬进 SPA 后
 * 只有一件事要守住：**每个动作做完都要重新读一次状态**，不要在前端猜结果。
 * 登录失败、令牌失效、服务端把昵称改成了别的值——都只有服务端知道。
 *
 * 注销是唯一不可恢复的动作，所以做成「折叠 + 勾选 + 再点一次确认」三段，
 * 比一个红按钮安全（`window.confirm` 在 WebView 里没反应，不能用）。
 */
import { useCallback, useEffect, useState } from "react";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import {
  deleteAccount,
  fetchAccount,
  login,
  logoutAccount,
  sendCode,
  setNickname,
  type AccountHome,
} from "../api/account";

export function Account() {
  const meta = metaOf("/account");
  const native = isNative();

  const [home, setHome] = useState<AccountHome | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");

  const [acct, setAcct] = useState("");
  const [code, setCode] = useState("");
  const [nick, setNick] = useState("");
  const [sent, setSent] = useState<{ dev?: string; notice?: string } | null>(null);

  const [nickEdit, setNickEdit] = useState("");
  const [armed, setArmed] = useState(false);
  const [sure, setSure] = useState(false); // 注销前的勾选

  const load = useCallback(async () => {
    if (!native) return;
    try {
      const d = await fetchAccount();
      setHome(d);
      setNickEdit(d.nickname || "");
    } catch (e) {
      setErr((e as Error).message || "读不到账号状态");
    }
  }, [native]);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(name: string, fn: () => Promise<{ ok: boolean; error?: string }>) {
    setBusy(name);
    setErr("");
    try {
      const r = await fn();
      if (!r.ok) setErr(r.error || "操作失败");
      else await load();
      return r.ok;
    } catch (e) {
      setErr((e as Error).message || "操作失败");
      return false;
    } finally {
      setBusy("");
    }
  }

  async function onSend() {
    if (!acct.trim()) {
      setErr("先填手机号或邮箱");
      return;
    }
    setBusy("send");
    setErr("");
    try {
      const r = await sendCode(acct.trim());
      if (r.ok) {
        setSent({
          dev: r.data?.dev_code || "",
          notice: r.data?.notice || r.data?.channel || "",
        });
      } else {
        setErr(r.error || "发送失败");
      }
    } catch (e) {
      setErr((e as Error).message || "发送失败");
    } finally {
      setBusy("");
    }
  }

  async function onLogin() {
    if (!code.trim()) {
      setErr("先填验证码");
      return;
    }
    const ok = await run("login", () =>
      login(acct.trim(), code.trim(), nick.trim()),
    );
    if (ok) {
      setCode("");
      setSent(null);
    }
  }

  if (!native) {
    return (
      <main className="app">
        <BackLink meta={meta} />
        <h1>账号</h1>
        <section className="card">
          <b>账号页只在那台手机上能用</b>
          <p className="note">
            账号令牌存在 App 本机的配置文件里。网页版用的是登录会话，请回网页版的
            「我的 → 账号」。
          </p>
        </section>
      </main>
    );
  }

  const on = Boolean(home?.logged_in);

  return (
    <main className="app">
      <BackLink meta={meta} />
      <h1>账号</h1>

      {home ? (
        <div className="chips" style={{ marginBottom: 12 }}>
          <span className="chip">{on ? "已登录" : "未登录"}</span>
          {on && home.label ? <span className="chip">{home.label}</span> : null}
          {on && home.hint ? <span className="chip">{home.hint}</span> : null}
        </div>
      ) : null}

      {err ? (
        <div className="err" style={{ marginBottom: 12 }}>
          <b>没成功</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}

      {/* 没有服务器地址时，登录按钮一定是失败的：先说清去哪儿配 */}
      {home && !home.configured ? (
        <section className="card">
          <b>还没有服务器地址</b>
          <p className="note">
            账号、小组、平台额度都走这个地址。先在「教练 → 模型设置」里把服务器
            地址填好（或在设置里切到平台额度），再回来登录。
          </p>
        </section>
      ) : null}

      {!on ? (
        <section className="card">
          <header>
            <span className="eyebrow">登录</span>
            <span className="win">验证码登录</span>
          </header>
          <label className="sline" style={{ marginTop: 0 }}>
            <span>手机号或邮箱</span>
            <input
              className="input"
              value={acct}
              maxLength={64}
              inputMode="email"
              autoComplete="username"
              placeholder="登录后小组和榜单跟着账号走"
              onChange={(e) => setAcct(e.target.value)}
            />
          </label>

          {!sent ? (
            <>
              <label className="sline">
                <span>昵称（选填，只有新账号会用）</span>
                <input
                  className="input"
                  value={nick}
                  maxLength={16}
                  placeholder="榜上显示的名字"
                  onChange={(e) => setNick(e.target.value)}
                />
              </label>
              <button
                type="button"
                className="btn primary"
                disabled={busy === "send"}
                onClick={() => void onSend()}
              >
                {busy === "send" ? "发送中…" : "发送验证码"}
              </button>
            </>
          ) : (
            <>
              {sent.dev ? (
                <p className="note" style={{ color: "var(--warn)" }}>
                  内测渠道：验证码 {sent.dev}（正式环境会发到手机/邮箱）
                </p>
              ) : sent.notice ? (
                <p className="note">{sent.notice}</p>
              ) : null}
              <label className="sline">
                <span>验证码</span>
                <input
                  className="input"
                  value={code}
                  maxLength={8}
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  placeholder="6 位验证码"
                  onChange={(e) => setCode(e.target.value)}
                />
              </label>
              <div className="pdsave" style={{ marginTop: 4 }}>
                <button
                  type="button"
                  className="btn primary"
                  disabled={busy === "login"}
                  onClick={() => void onLogin()}
                >
                  {busy === "login" ? "登录中…" : "登录"}
                </button>
                <button
                  type="button"
                  className="btn ghost"
                  disabled={busy === "send"}
                  onClick={() => void onSend()}
                >
                  重新发送
                </button>
              </div>
            </>
          )}
          <p className="note">{home?.note}</p>
        </section>
      ) : (
        <>
          <section className="card">
            <header>
              <span className="eyebrow">当前账号</span>
              <span className="win">{home?.label || "已登录"}</span>
            </header>
            <label className="sline" style={{ marginTop: 0 }}>
              <span>账号昵称（建组、入组时的默认名字）</span>
              <input
                className="input"
                value={nickEdit}
                maxLength={16}
                placeholder="榜上显示的名字"
                onChange={(e) => setNickEdit(e.target.value)}
              />
            </label>
            <div className="pdsave" style={{ marginTop: 4 }}>
              <button
                type="button"
                className="btn sm primary"
                disabled={busy === "nickname" || nickEdit.trim() === (home?.nickname || "")}
                onClick={() =>
                  void run("nickname", () => setNickname(nickEdit.trim()))
                }
              >
                {busy === "nickname" ? "保存中…" : "改昵称"}
              </button>
            </div>
            {home?.profile_error ? (
              <p className="note">读昵称失败：{home.profile_error}</p>
            ) : null}
            <p className="note">{home?.note}</p>
          </section>

          <section className="card">
            <header>
              <span className="eyebrow">登录状态</span>
              <span className="win">只在这台手机</span>
            </header>
            <button
              type="button"
              className="btn sm ghost"
              disabled={busy === "logout"}
              onClick={() => void run("logout", logoutAccount)}
            >
              {busy === "logout" ? "退出中…" : "退出登录"}
            </button>
            <p className="note">
              退出只清掉这台手机上的令牌，小组里的数据不动。重新登录还能找回来。
            </p>
          </section>

          <details className="card fold">
            <summary>注销账号</summary>
            <p className="note" style={{ marginTop: 6 }}>
              账号立即失效，你在各小组的里程、评论、目标全部删除，邮箱/手机号清空，
              不能恢复。组长且组里还有别人时，要先把组长转出去。
            </p>
            <label className="inline" style={{ marginTop: 8 }}>
              <input
                type="checkbox"
                checked={sure}
                onChange={(e) => {
                  setSure(e.target.checked);
                  setArmed(false);
                }}
              />
              <span>我知道注销不能恢复</span>
            </label>
            <button
              type="button"
              className={`btn sm${armed ? " danger" : ""}`}
              disabled={!sure || busy === "delete"}
              onClick={() => {
                if (!armed) {
                  setArmed(true);
                  window.setTimeout(() => setArmed(false), 5000);
                  return;
                }
                setArmed(false);
                void run("delete", deleteAccount);
              }}
            >
              {busy === "delete" ? "注销中…" : armed ? "再点一次确认注销" : "注销账号"}
            </button>
          </details>
        </>
      )}

      <p className="note" style={{ padding: "0 4px 8px" }}>
        账号只用于小组、榜单和平台额度。健康数据一直在本机，注销账号不会删除本机
        训练记录。
      </p>
    </main>
  );
}
