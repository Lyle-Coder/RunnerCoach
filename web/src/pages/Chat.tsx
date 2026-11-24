/** 对话（`/next/ai/chat`）：和教练聊，历史在服务端。
 *
 * 为什么单独一页而不是塞回教练首页
 * ------------------------------
 * 聊天要占满一屏（消息流 + 输入框），首页那块「饮食 → 建议」的空间会让步。分成
 * 二级页以后，首页保持「一眼看完 + 一次点击记一条」的节奏，想聊再进去——这也
 * 正好对上交互树「一页一件事」。
 *
 * 几条沿用旧页、不要改回去的约定
 * ------------------------------
 * - **历史只发一句**：服务端存着整段对话（`data/ai_chat.json`），这边只发这次的
 *   `text`，不由前端回传整段 messages——回传会让上下文和摘要各算一遍。
 * - **失败就把这句撤回去**：模型没答上时不把孤立提问留在屏幕上，否则历史里会
 *   出现一句没头没尾的提问。
 * - **归档过的部分只留一行提示**：原文还在服务端，气泡里不堆 30 条。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import {
  clearChat,
  fetchChat,
  sendChat,
  type ChatMsg,
} from "../api/ai";

const ERR: Record<string, [string, string]> = {
  off: ["AI 是关着的", "在「我的 → AI 模型服务」里打开后再问。"],
  config: ["还没配置模型", "填一个 API 密钥，或换成平台额度。"],
  auth: ["密钥无效", "检查是否复制完整，或重新登录。"],
  quota: ["额度不够", "上游余额用完了，充值或换兑换码。"],
  rate: ["太频繁了", "等 30 秒再问。"],
  net: ["网络到不了", "检查手机网络；平台额度还需要电脑上的隧道。"],
  data: ["数据读不到", "先在 App 里同步一次。"],
  upstream: ["模型服务出错", "多半是上游临时故障，稍后重试。"],
};

export function Chat() {
  const meta = metaOf("/ai/chat");
  const native = isNative();
  const [msgs, setMsgs] = useState<ChatMsg[]>([]);
  const [digest, setDigest] = useState<{ text?: string; upto?: number } | null>(null);
  const [hints, setHints] = useState<string[]>([]);
  const [more, setMore] = useState(false);
  const [total, setTotal] = useState(0);
  const [loaded, setLoaded] = useState(0);
  const [busy, setBusy] = useState(false);
  const [wiping, setWiping] = useState(false);
  const [text, setText] = useState("");
  const [err, setErr] = useState<{ kind: string; detail: string; retry?: () => void } | null>(
    null,
  );
  const endRef = useRef<HTMLDivElement | null>(null);
  const taRef = useRef<HTMLTextAreaElement | null>(null);

  const load = useCallback(async (offset: number) => {
    const j = await fetchChat(offset);
    if (!j.ok) throw new Error(j.error || "读不到对话历史");
    setMsgs((prev) => (offset ? [...j.messages, ...prev] : j.messages));
    setDigest(j.digest || null);
    setHints(j.hints || []);
    setMore(Boolean(j.has_more));
    setTotal(j.total || 0);
    setLoaded(offset || j.offset || j.messages.length);
  }, []);

  useEffect(() => {
    if (!native) return;
    void load(0)
      .then(() => toBottom())
      .catch((e: Error) => setErr({ kind: "data", detail: e.message }));
  }, [native, load]);

  function toBottom() {
    // 用底部锚点而不是 scrollHeight：布局还没算完时后者会滚过头，真机上表现为
    // 「一进来整屏空白」。
    requestAnimationFrame(() => endRef.current?.scrollIntoView({ block: "end" }));
  }

  async function send(raw: string) {
    const t = raw.trim();
    if (!t || busy) return;
    setErr(null);
    setBusy(true);
    setText("");
    const mine: ChatMsg = { role: "user", content: t };
    setMsgs((m) => [...m, mine]);
    toBottom();
    try {
      const r = await sendChat(t);
      if (!r.ok) {
        // 没答上就把这句撤回去，别在历史里留个孤立提问
        setMsgs((m) => m.slice(0, -1));
        setErr({
          kind: r.kind || "request",
          detail: r.error || "请求失败",
          retry: () => {
            setText(t);
            taRef.current?.focus();
          },
        });
        return;
      }
      setMsgs((m) => [...m, { role: "assistant", content: r.reply || "" }]);
      if (r.archived) await load(0);   // 刚归档过：摘要变了，重新拉一批
      toBottom();
    } catch (e) {
      setMsgs((m) => m.slice(0, -1));
      setErr({
        kind: "net",
        detail: (e as Error)?.message || "网络断了",
        retry: () => setText(t),
      });
    } finally {
      setBusy(false);
    }
  }

  if (!native) {
    return (
      <main className="app">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">教练</div>
          <h1>对话</h1>
        </header>
        <section className="card empty">
          <b>新版对话只在那台手机上</b>
          <p className="note">它要用你填的模型密钥，网页版请用旧版教练页。</p>
          <a className="btn" href="/app/ai">打开旧版教练</a>
        </section>
      </main>
    );
  }

  const empty = !msgs.length;

  return (
    <>
      <main className="app chatpage">
        <header className="top">
          <BackLink meta={meta} />
          <div className="kicker">教练</div>
          <h1>对话</h1>
          <div className="chips">
            <span className="chip">{total ? `共 ${total} 条` : "还没聊过"}</span>
            {msgs.length ? (
              <button
                type="button"
                className={`chip asbtn${wiping ? " danger" : ""}`}
                onClick={() => {
                  // 不用 window.confirm：WebView 没挂 WebChromeClient，点了没反应
                  // （旧页踩过这个坑）。改成「点一次变确认，再点一次才清」。
                  if (!wiping) {
                    setWiping(true);
                    window.setTimeout(() => setWiping(false), 4000);
                    return;
                  }
                  setWiping(false);
                  void clearChat()
                    .then(() => {
                      setMsgs([]);
                      setDigest(null);
                      setMore(false);
                      setTotal(0);
                    })
                    .catch((e: Error) => setErr({ kind: "data", detail: e.message }));
                }}
              >
                {wiping ? "确认清空" : "清空"}
              </button>
            ) : null}
          </div>
        </header>

        {empty ? (
          <section className="card">
            <b>问点什么</b>
            <p className="note">
              可以问今天怎么练，也可以结合恢复度、睡眠和体重记录聊安排。
            </p>
            <div className="hints">
              {hints.map((h) => (
                <button key={h} type="button" className="hint" onClick={() => void send(h)}>
                  {h}
                </button>
              ))}
            </div>
          </section>
        ) : (
          <section className="chat">
            {more ? (
              <button
                type="button"
                className="btn sm ghost moreold"
                onClick={() => void load(loaded).then(() => true)}
              >
                加载更早（共 {total} 条）
              </button>
            ) : null}
            {digest?.text ? (
              <div className="msg sys">
                更早的 {digest.upto || 0} 条已收进摘要，后面的回答会带上它
              </div>
            ) : null}
            {msgs.map((m, i) => (
              <div className={`msg ${m.role === "user" ? "u" : "a"}`} key={i}>
                {m.content}
              </div>
            ))}
            {busy ? <div className="msg a think">思考中…</div> : null}
            <div ref={endRef} />
          </section>
        )}

        {err ? (
          <section className="card err">
            <b>{ERR[err.kind]?.[0] || "出错了"}</b>
            <div className="errmsg">{err.detail}</div>
            {ERR[err.kind]?.[1] ? <p className="note">{ERR[err.kind][1]}</p> : null}
            {err.retry ? (
              <div className="pdsave" style={{ marginTop: 8 }}>
                <button type="button" className="btn sm ghost" onClick={err.retry}>
                  把那句放回输入框
                </button>
              </div>
            ) : null}
          </section>
        ) : null}
      </main>

      {/* 输入条固定在底部导航之上：聊天要一直能打字，不能滚到下面才看见 */}
      <div className="composer">
        <textarea
          ref={taRef}
          rows={1}
          value={text}
          placeholder="问教练…"
          onChange={(e) => {
            setText(e.target.value);
            const el = e.target as HTMLTextAreaElement;
            el.style.height = "auto";
            el.style.height = Math.min(110, el.scrollHeight) + "px";
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send(text);
            }
          }}
        />
        <button
          type="button"
          className="send"
          aria-label="发送"
          disabled={busy || !text.trim()}
          onClick={() => void send(text)}
        >
          ↑
        </button>
      </div>
    </>
  );
}
