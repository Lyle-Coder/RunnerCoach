/** 教练（`/next/ai`）：今天怎么练、记一口吃的。
 *
 * 为什么重排了这一页
 * ------------------
 * 旧 `/ai` 的「今日」tab 是**一整页骨架屏**：先 await 建议（模型，几秒），拿到
 * 结果才把整块 DOM 拼出来——连「今天吃了什么」都在里面。于是想记一口吃的，
 * 得先等一段和你无关的 AI 推理。这一页按「快慢」重新切块：
 *
 * 1. **状态条**（本地，毫秒）：恢复度 + 今日课，给建议一个语境。
 * 2. **饮食**（本地，毫秒）：快捷一次点击 / 手填名称热量，直接落盘，不等模型。
 * 3. **今日建议**（模型，几秒）：**只在自己的卡里转圈**，失败只影响这张卡。
 * 4. **训练解读**（模型，按需）：以前占一整张卡的按钮，现在收成一行入口。
 * 5. 对话是二级页（`/next/ai/chat`）；体重 / 备赛 / 力量 / 设置还在旧页，
 *    给明确入口而不是让 tab 藏着。
 *
 * 顺序按「使用频率 × 等待代价」排：一天记三次饮食 vs 一天看一次建议。
 */
import { useCallback, useEffect, useState } from "react";
import { getJSON } from "../api/client";
import type { TodayData } from "../api/types";
import { isNative } from "../lib/native";
import { n as num, todayISO } from "../lib/fmt";
import {
  addMeal,
  analyzeActivity,
  fetchAiHome,
  loadAdvice,
  type ActReview,
  type Advice,
  type AiHome,
  type MealTotal,
  type QuickFood,
} from "../api/ai";

function act(name: string): boolean {
  const gc = (window as unknown as { GC?: { action?: (n: string) => void } }).GC;
  if (!gc?.action) return false;
  gc.action(name);
  return true;
}

/** 失败要说清下一步，而不是只报一句红字（沿用旧页的分类，但文案重写得更短）。 */
const ERR: Record<string, [string, string, "setting" | "retry"]> = {
  off: ["AI 是关着的", "在「我的 → AI 模型服务」里打开就能用。", "setting"],
  config: ["还没配置模型", "填一个 API 密钥，或换成平台额度。", "setting"],
  auth: ["密钥无效", "检查是否复制完整，或重新登录。", "setting"],
  quota: ["额度不够", "上游余额用完了，充值或换兑换码。", "setting"],
  rate: ["太频繁了", "等 30 秒再试。", "retry"],
  net: ["网络到不了", "检查手机网络；平台额度还需要电脑上的隧道。", "retry"],
  data: ["数据读不到", "先在 App 里同步一次。", "retry"],
  upstream: ["模型服务出错", "多半是上游临时故障，稍后重试。", "retry"],
  pay_off: ["在线支付未开通", "用兑换码充值，或找管理员。", "setting"],
  request: ["请求被拒绝", "换个模型试试，或检查模型名。", "retry"],
};

export function Ai() {
  const native = isNative();

  const [home, setHome] = useState<AiHome | null>(null);
  const [meal, setMeal] = useState<MealTotal | null>(null);
  const [target, setTarget] = useState<{ kcal: number | null; protein: number | null }>({
    kcal: null,
    protein: null,
  });
  const [status, setStatus] = useState<{ ready: number | null; verdict: string; course: string }>({
    ready: null,
    verdict: "",
    course: "",
  });
  const [quick, setQuick] = useState<QuickFood[]>([]);

  const [advice, setAdvice] = useState<Advice | null>(null);
  const [adviceBusy, setAdviceBusy] = useState(false);

  const [form, setForm] = useState({ name: "", kcal: "" });
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState("");
  const [review, setReview] = useState<ActReview | null>(null);
  const [reviewBusy, setReviewBusy] = useState(false);

  /* ---------- 首屏：本地数据先到，模型慢慢来 ---------- */
  useEffect(() => {
    if (!native) return;
    void fetchAiHome()
      .then((d) => {
        setHome(d);
        setMeal(d.meal);
        setQuick(d.quick || []);
      })
      .catch((e: Error) => setNote(e.message || "读不到教练页状态"));
    // 今日状态：恢复度 + 今天的课（本地库，一次调用）
    void getJSON<TodayData>("/api/v1/today")
      .then((d) => {
        const items = d.plan?.today?.items || [];
        setStatus({
          ready: d.readiness?.score ?? null,
          verdict: d.readiness?.verdict || "",
          course: items.length ? items.map((x) => x.name).join(" · ") : "",
        });
        if (d.nutrition?.ok) {
          setTarget({
            kcal: d.nutrition.target_kcal ?? null,
            protein: d.nutrition.protein_g ?? null,
          });
        }
      })
      .catch(() => {
        /* 状态条读不到就不显示，不打断别的块 */
      });
  }, [native]);

  const ask = useCallback(async (force: boolean) => {
    setAdviceBusy(true);
    try {
      setAdvice(await loadAdvice(force));
    } catch (e) {
      setAdvice({ ok: false, kind: "net", error: (e as Error)?.message || "请求失败" });
    } finally {
      setAdviceBusy(false);
    }
  }, []);

  // 建议自己在后台开始，不挡任何东西。有缓存时 aicoach 会直接回缓存的。
  useEffect(() => {
    if (!native || !home?.enabled) return;
    void ask(false);
  }, [native, home?.enabled, ask]);

  /* ---------- 记一条（不调模型） ---------- */
  async function record(name: string, kcal: number, protein = 0) {
    setSaving(true);
    setNote("");
    try {
      const m = await addMeal({ name, kcal, protein_g: protein });
      setMeal(m);
      setNote(`已记：${name}`);
    } catch (e) {
      setNote((e as Error)?.message || "没记上");
    } finally {
      setSaving(false);
    }
  }

  const intake = meal?.kcal ?? 0;
  const left = target.kcal ? target.kcal - intake : null;

  /* ---------- 网页版：这页只在 App 里 ---------- */
  if (!native) {
    return (
      <main className="app">
        <div className="card empty">
          <b>新版教练页只在那台手机上</b>
          <p className="note">
            它会读本机健康数据、用你填的模型密钥。网页版请用旧版教练页（有平台额度
            那套）。
          </p>
          <a className="btn" href="/app/ai">打开旧版教练</a>
        </div>
      </main>
    );
  }

  return (
    <main className="app">
      <header className="top">
        <div className="kicker">教练 · {todayISO()}</div>
        <h1>{status.course || "今天"}</h1>
        <div className="chips">
          {status.ready !== null ? (
            <span className="chip">恢复度 {status.ready}</span>
          ) : null}
          {status.verdict ? <span className="chip">{status.verdict}</span> : null}
          {status.course ? <span className="chip">{status.course}</span> : null}
        </div>
      </header>

      {/* 1. 饮食：本地落盘，不等模型。 */}
      <section className="card">
        <header>
          <span className="eyebrow">今天吃了什么</span>
          <span className="dim small">
            {intake ? `${num(intake, 0)} kcal` : "还没记"}
            {left !== null ? ` · 还能吃 ${num(Math.max(0, left), 0)}` : ""}
          </span>
        </header>

        <div className="quick">
          {quick.map((q) => (
            <button
              key={q.name}
              type="button"
              className="qbtn"
              disabled={saving}
              onClick={() => void record(q.name, q.kcal, q.protein_g)}
            >
              {q.name}
              <i>{q.kcal}</i>
            </button>
          ))}
        </div>

        <div className="addrow">
          <input
            className="input"
            placeholder="吃了什么，比如 半碗面"
            value={form.name}
            maxLength={30}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <input
            className="input num"
            inputMode="numeric"
            placeholder="kcal"
            value={form.kcal}
            onChange={(e) => setForm({ ...form, kcal: e.target.value })}
          />
          <button
            type="button"
            className="btn primary"
            disabled={saving || !form.name.trim() || !form.kcal}
            onClick={() => {
              void record(form.name.trim(), Number(form.kcal));
              setForm({ name: "", kcal: "" });
            }}
          >
            记
          </button>
        </div>

        <div className="mealfoot">
          <span className="dim small">
            {meal?.items?.length
              ? meal.items.map((m) => `${m.time || ""} ${m.name || ""}`).join("，")
              : "热量不确定？可以拍照或描述，让模型估一次。"}
          </span>
          <button type="button" className="btn sm ghost" onClick={() => act("mealShot")}>
            拍照 / 描述
          </button>
        </div>
        {note ? <p className="note">{note}</p> : null}
      </section>

      {/* 2. 今日建议：慢，但只慢这一块。 */}
      <section className="card">
        <header>
          <span className="eyebrow">今日建议</span>
          {advice?.ok ? (
            <span className="dim small">
              {(advice.cached ? "缓存 · " : "") + (advice.model || "")}
              {advice.elapsed ? ` · ${advice.elapsed}s` : ""}
            </span>
          ) : null}
        </header>

        {!home ? (
          <div className="sk" style={{ height: 96 }} />
        ) : !home.enabled ? (
          <OffCard kind="off" />
        ) : adviceBusy && !advice ? (
          <div className="sk" style={{ height: 120 }} />
        ) : advice && !advice.ok ? (
          <OffCard
            kind={advice.kind || "request"}
            detail={advice.error}
            onRetry={() => void ask(true)}
          />
        ) : advice?.ok ? (
          <>
            <b className="head">{advice.headline}</b>
            {advice.focus ? <p className="focus">{advice.focus}</p> : null}
            {advice.dos?.length ? (
              <ul className="list">
                {advice.dos.map((t) => (
                  <li key={t}>
                    <span className="ic yes">✓</span>
                    <span>{t}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {advice.donts?.length ? (
              <ul className="list">
                {advice.donts.map((t) => (
                  <li key={t}>
                    <span className="ic no">×</span>
                    <span>{t}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {advice.watch ? <p className="watch">⚠ {advice.watch}</p> : null}
            {advice.why ? (
              <details className="det">
                <summary>为什么这么安排</summary>
                <p>{advice.why}</p>
              </details>
            ) : null}
            <div className="pdsave" style={{ marginTop: 10 }}>
              <button
                type="button"
                className="btn ghost"
                disabled={adviceBusy}
                onClick={() => void ask(true)}
              >
                {adviceBusy ? "重新生成中…" : "重新生成"}
              </button>
            </div>
          </>
        ) : (
          <div className="sk" style={{ height: 96 }} />
        )}
      </section>

      {/* 3. 训练解读：按需，不占一整张卡。 */}
      <section className="card">
        <div className="mealfoot">
          <span className="dim small">想看看最近这次练得怎么样？</span>
          <button
            type="button"
            className="btn sm ghost"
            disabled={reviewBusy || !home?.enabled}
            onClick={() => {
              setReviewBusy(true);
              void analyzeActivity()
                .then(setReview)
                .catch((e: Error) =>
                  setReview({ ok: false, error: e.message || "请求失败" }),
                )
                .finally(() => setReviewBusy(false));
            }}
          >
            {reviewBusy ? "分析中…" : "分析最近一次训练"}
          </button>
        </div>
        {review ? (
          review.ok ? (
            <div style={{ marginTop: 10 }}>
              <b>{review.title || "训练解读"}</b>
              {review.summary ? <p className="focus">{review.summary}</p> : null}
              {[...(review.good || []), ...(review.improve || [])].length ? (
                <ul className="list">
                  {(review.good || []).map((t) => (
                    <li key={t}>
                      <span className="ic yes">✓</span>
                      <span>{t}</span>
                    </li>
                  ))}
                  {(review.improve || []).map((t) => (
                    <li key={t}>
                      <span className="ic no">↑</span>
                      <span>{t}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
              {review.next ? <p className="note">下次：{review.next}</p> : null}
            </div>
          ) : (
            <OffCard kind={review.kind || "request"} detail={review.error} />
          )
        ) : null}
      </section>

      {/* 4. 入口：还在旧页的几块，给明确去处。 */}
      <section className="card">
        <span className="eyebrow">更多</span>
        <div className="grid2">
          {[
            { label: "对话", hint: "问教练", href: "/next/ai/chat", icon: "💬" },
            { label: "体重", hint: "趋势复盘", href: "/ai#weight", icon: "⚖️" },
            { label: "备赛", hint: "赛事准备", href: "/ai#event", icon: "🏁" },
            { label: "力量", hint: "体态评估", href: "/ai#posture", icon: "🏋️" },
          ].map((it) => (
            <a className="tile" key={it.label} href={it.href}>
              <span className="tic">{it.icon}</span>
              <b>{it.label}</b>
              <i>{it.hint}</i>
            </a>
          ))}
        </div>
        <button
          type="button"
          className="mrow"
          style={{ marginTop: 6 }}
          onClick={() => act("aiSettings")}
        >
          <b>模型设置</b>
          <span className="msub">
            {home
              ? `${home.model || "未选模型"}${home.host ? ` · ${home.host}` : ""}`
              : "读不到配置"}
          </span>
          <i className="chev">›</i>
        </button>
        <p className="note">备赛、力量、体重还在旧版页面里，正在搬。</p>
      </section>

      <p className="note" style={{ padding: "0 4px 8px" }}>
        建议由你选的模型服务生成，可能不准；身体不适以医生判断为准。
      </p>
    </main>
  );
}

/** 失败/关闭的统一出口：说清下一步，而不是只给一句红字。 */
function OffCard(props: {
  kind: string;
  detail?: string;
  onRetry?: () => void;
}) {
  const [title, hint, todo] = ERR[props.kind] || ["出错了", "", "retry"];
  return (
    <div className="err">
      <b>{title}</b>
      {/* 上游/服务端那句话常常和标题是同一件事（「还没配置模型服务」），
          重复印一遍只会让人以为出了两个错 */}
      {props.detail && props.detail !== title &&
      !props.detail.startsWith(title) ? (
        <div className="errmsg">{props.detail}</div>
      ) : null}
      {hint ? <p className="note">{hint}</p> : null}
      <div className="pdsave" style={{ marginTop: 8 }}>
        {todo === "setting" ? (
          <button
            type="button"
            className="btn sm primary"
            onClick={() => {
              // App 里走原生设置页；浏览器里没有那个桥，退回旧页的设置抽屉
              if (!act("aiSettings")) window.location.href = "/ai#settings";
            }}
          >
            去设置
          </button>
        ) : null}
        {props.onRetry ? (
          <button type="button" className="btn sm ghost" onClick={props.onRetry}>
            重试
          </button>
        ) : null}
      </div>
    </div>
  );
}
