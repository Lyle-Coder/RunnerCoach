/** 体态评估（`/next/posture`）：选动作 → 拍照 → 判读 → 4 周力量方案。
 *
 * 版式照 `docs/设计语言.md` 的标准页面范式（§4.11）重排：
 *
 *   页头（kicker → h1 → 导语 → 胶囊）
 *   hero（唯一发光点）：结论 + 大数（几处代偿）+ **一个主操作**
 *   二级：选一个动作（本页的主工作区）／4 周力量方案
 *   三级：这次的判读明细、趋势、历史、免责
 *
 * 之前这一页是「页头 + 一排胶囊 + 一张长卡」，所有区块同样重——没有结论、
 * 没有主操作，进来看不出「我现在该干嘛」。现在 hero 收口到「拍下一个动作」
 * （或「去设置模型」），选动作区变成纯粹的工作区。
 *
 * 照片在客户端压到 1280px 再上传（`api/posture.compress`）：原图 base64 之后
 * 接近 10 MB，上游经常直接超时——那是「老是没有结果返回」的一半原因。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { BackLink } from "../components/BackLink";
import { PostureArt } from "../components/PostureArt";
import { Spark } from "../components/charts";
import { metaOf } from "../lib/router";
import { gcAction, isNative } from "../lib/native";
import {
  assessPosture,
  clearPosture,
  compress,
  fetchPosture,
  type AssessReply,
  type PostureHome,
} from "../api/posture";

const STATE: Record<string, string> = {
  ok: "正常",
  mild: "轻度",
  clear: "明显",
  unclear: "看不清",
};

const QUALITY: Record<string, string> = {
  good: "照片清晰",
  usable: "可用",
  bad: "照片不合格",
};

export function Posture() {
  const meta = metaOf("/posture");
  const native = isNative();
  const [home, setHome] = useState<PostureHome | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [tab, setTab] = useState("lower");
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const [fail, setFail] = useState<AssessReply | null>(null);
  const [fresh, setFresh] = useState("");
  const [armed, setArmed] = useState(false);

  const fileRef = useRef<HTMLInputElement>(null);
  const pending = useRef("");

  const load = useCallback(async () => {
    if (!native) return;
    try {
      const d = await fetchPosture();
      setHome(d);
      setLoadErr(d.ok ? "" : d.error || "读不到体态记录");
    } catch (e) {
      setLoadErr((e as Error).message || "读不到体态记录");
    }
  }, [native]);

  useEffect(() => {
    void load();
  }, [load]);

  /** 观察点 id → 中文名。判读结果里只有 id，名字在动作表里，别在两处各写一份。 */
  const labelOf = useMemo(() => {
    const m: Record<string, string> = {};
    for (const mv of home?.moves || []) {
      for (const c of mv.checks) m[c.id] = c.label;
    }
    return m;
  }, [home]);

  const done = useMemo(() => {
    const m: Record<string, PostureHome["current"][number]> = {};
    for (const r of home?.current || []) m[r.move] = r;
    return m;
  }, [home]);

  const groups = useMemo(() => {
    const have = new Set((home?.moves || []).map((m) => m.group));
    return (home?.groups || []).filter((g) => have.has(g.id));
  }, [home]);

  const moves = useMemo(
    () => (home?.moves || []).filter((m) => m.group === tab),
    [home, tab],
  );

  const plan = home?.plan;
  const weak = plan?.weak || [];
  const total = home?.moves.length || 0;
  const judged = home?.current.length || 0;
  const allJudged = total > 0 && judged >= total;
  const unjudged = (home?.moves || []).find((m) => !done[m.id]);
  // 没配模型时整页做不了事：hero 直接换成「去设置」，不再单独摆一张错误卡
  // （两张卡两个动作 = 让人选点哪个，违背「一屏一个主操作」）。
  const blocked = !!home && (!home.enabled || !home.configured);

  function pick(move: string) {
    pending.current = move;
    fileRef.current?.click();
  }

  async function onFile(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    e.target.value = ""; // 允许同一张照片重选
    const move = pending.current;
    if (!f || !move) return;
    pending.current = "";
    setBusy(move);
    setFail(null);
    setFresh("");
    try {
      const { image, mime } = await compress(f);
      const r = await assessPosture({ move, image, mime });
      if (r.ok) {
        setFresh(move);
        await load();
      } else {
        setFail(r);
      }
    } catch (err) {
      setFail({ ok: false, error: (err as Error).message || "判读失败" });
    } finally {
      setBusy("");
    }
  }

  async function wipe() {
    if (!armed) {
      setArmed(true);
      window.setTimeout(() => setArmed(false), 4000);
      return;
    }
    setArmed(false);
    try {
      await clearPosture();
    } catch {
      /* 清空失败也要重新读一次，看到底还在不在 */
    }
    await load();
  }

  /** 打开某个动作并滚到它：hero 的主按钮点下去要「真的开始」。 */
  function openMove(id: string) {
    const mv = (home?.moves || []).find((m) => m.id === id);
    if (!mv) return;
    setTab(mv.group);
    setOpen(id);
    window.setTimeout(() => {
      document.getElementById(`mv-${id}`)?.scrollIntoView({
        block: "center",
        behavior: "smooth",
      });
    }, 60);
  }

  function scrollTo(id: string) {
    document.getElementById(id)?.scrollIntoView({ block: "start", behavior: "smooth" });
  }

  function toSettings() {
    if (!gcAction("aiSettings")) window.location.href = "/next/ai/settings";
  }

  /* hero 的三段式：结论 / 依据 / 动作（设计语言 §4.16） */
  const headline = !home
    ? "正在读取体态记录"
    : blocked
      ? home.enabled
        ? "还差一步：配置模型"
        : "AI 是关着的"
      : judged === 0
        ? "先拍三个动作"
        : weak.length
          ? `优先练${weak[0].label}`
          : "这几张没发现明显代偿";

  const reason = !home
    ? "读的是本机的判读记录。"
    : blocked
      ? home.enabled
        ? "判读要用你自己的模型服务，填一个 API 密钥就能开始。"
        : "在「我的 → AI 模型服务」里打开就能用。"
      : judged === 0
        ? "一张照片只评一个动作。先拍下肢那三个，代偿最容易看出来。"
        : weak.length
          ? `${weak.length > 1
              ? `还有${weak.slice(1).map((w) => w.label).join("、")}。`
              : ""}四周后重拍对比。`
          : "可以隔四周再拍同一组动作，看趋势有没有变化。";

  // 大数只在「有结论」时出现：没配模型、还没判读时摆一个「—/0」没有信息量，
  // 反而和结论句抢位置。
  const showNum = !!home && !blocked && judged > 0;
  const heroNum = String(weak.length);
  const heroTone = weak.length ? "warn" : judged ? "ok" : "";

  const [ctaText, cta] = blocked
    ? ["去设置模型", toSettings]
    : allJudged
      ? ["看四周力量方案", () => scrollTo("plan")]
      : unjudged
        ? [`拍下一个：${unjudged.name}`, () => openMove(unjudged.id)]
        : ["去选动作", () => scrollTo("moves")];

  return (
    <main className="app">
      <BackLink meta={meta} />

      <header className="top">
        <div className="kicker">教练 · 体态评估</div>
        <h1>体态评估</h1>
        <p className="lede">拍一张照片，看一个动作的代偿。照片只用于这次判读。</p>
        <div className="chips">
          <span className="chip">
            已评 {judged}/{total}
          </span>
          <span className="chip">{home?.model || "模型未设置"}</span>
          <span className="chip">照片不存本机</span>
        </div>
      </header>

      {!native ? (
        <section className="card">
          <b>这一页只在那台手机上能用</b>
          <p className="note">
            判读要把照片发给你自己配置的模型服务，结果也存在手机本机。网页版没有
            这两样东西，所以这里不做。
          </p>
        </section>
      ) : null}

      {loadErr ? (
        <div className="err" style={{ marginBottom: 12 }}>
          <b>读不到记录</b>
          <div className="errmsg">{loadErr}</div>
        </div>
      ) : null}

      {/* ---- hero：本页唯一的结论与主操作 ---- */}
      <section className="card hero" data-tone={heroTone}>
        <div className="hero-row">
          <div className="hero-main">
            <div className="verdict">
              <i className={`dot ${heroTone}`} />
              {headline}
            </div>
            <p className="para">{reason}</p>
          </div>
          {showNum ? (
            <div className="hn">
              <b>{heroNum}</b>
              <span>处代偿</span>
            </div>
          ) : null}
        </div>
        <button
          type="button"
          className="btn primary wide"
          onClick={cta}
          disabled={!home && native}
        >
          {ctaText}
        </button>
      </section>

      {/* ---- 二级：选一个动作（本页主工作区） ---- */}
      <section className="card" id="moves">
        <header>
          <span className="eyebrow">选一个动作</span>
          <span className="win">{moves.length} 项</span>
        </header>

        <div className="pseg">
          {groups.map((g) => {
            const n = (home?.moves || []).filter((m) => m.group === g.id).length;
            const hit = (home?.moves || []).filter(
              (m) => m.group === g.id && done[m.id],
            ).length;
            return (
              <button
                type="button"
                key={g.id}
                className={tab === g.id ? "on" : ""}
                onClick={() => {
                  setTab(g.id);
                  setOpen(null);
                }}
              >
                <b>{g.label}</b>
                <i>
                  {hit}/{n}
                </i>
              </button>
            );
          })}
        </div>

        <div className="pmvs">
          {moves.map((m) => {
            const r = done[m.id];
            const isOpen = open === m.id;
            const isBusy = busy === m.id;
            return (
              <div className={`pmv${isOpen ? " on" : ""}`} id={`mv-${m.id}`} key={m.id}>
                <button
                  type="button"
                  className="pmrow"
                  onClick={() => setOpen(isOpen ? null : m.id)}
                >
                  <span className="pmt">{m.name}</span>
                  <span className={`pmstat${r ? ` lv-${r.brief.level}` : ""}`}>
                    {r ? STATE[r.brief.level] || "已评" : "未评"}
                  </span>
                  <span className="pms">{r ? r.brief.text : m.brief}</span>
                </button>

                {isOpen ? (
                  <div className="pmbody">
                    <PostureArt move={m.id} group={m.group} />
                    <p className="pmline">
                      <b>怎么做</b>
                      {m.how}
                    </p>
                    <p className="pmline">
                      <b>怎么拍</b>
                      {m.shot}
                    </p>
                    <details className="mini">
                      <summary>看什么（{m.checks.length} 项）</summary>
                      <ul className="chklist">
                        {m.checks.map((c) => (
                          <li key={c.id}>
                            <b>{c.label}</b>
                            <span>{c.see}</span>
                            <em>
                              正常：{c.levels.ok}｜轻度：{c.levels.mild}｜明显：
                              {c.levels.clear}
                            </em>
                          </li>
                        ))}
                      </ul>
                    </details>

                    <button
                      type="button"
                      className="btn sm primary wide"
                      disabled={!!busy || blocked}
                      onClick={() => pick(m.id)}
                    >
                      {isBusy ? "判读中…" : r ? "重拍 / 换一张" : "拍照 / 选图"}
                    </button>
                    {isBusy ? (
                      <p className="note">
                        正在看图，通常 5–15 秒。这张照片会发给你配置的模型服务。
                      </p>
                    ) : null}
                    {fresh === m.id ? (
                      <p className="note">已更新这项判读，结论见下方。</p>
                    ) : null}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>

        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          onChange={onFile}
        />
      </section>

      {fail ? (
        <div className="err" style={{ marginBottom: 12 }}>
          <b>这次没判出来</b>
          <div className="errmsg">{fail.error || "未知原因"}</div>
          {fail.hint ? <p className="note">{fail.hint}</p> : null}
          <p className="note">
            照片本身的问题（太暗、太远、衣服太宽）比模型问题更常见，换一张往往就好了。
          </p>
        </div>
      ) : null}

      {/* ---- 二级：4 周力量方案 ---- */}
      {plan && !plan.empty ? (
        <section className="card" id="plan">
          <header>
            <span className="eyebrow">4 周力量方案</span>
            <span className="win">每周 2 次</span>
          </header>
          <div className="chips" style={{ marginTop: 0, marginBottom: 10 }}>
            {weak.map((w) => (
              <span className="chip warn" key={w.id}>
                {w.label}
              </span>
            ))}
          </div>
          <ul className="chklist solid">
            {plan.moves.map((m) => (
              <li key={m.name}>
                <b>{m.name}</b>
                <span className="rep">
                  {m.sets} × {m.reps}
                </span>
                <em>{m.why}｜{m.cue}</em>
              </li>
            ))}
          </ul>
          <details className="mini">
            <summary>四周怎么加量</summary>
            <ul className="chklist">
              {plan.weeks.map((w) => (
                <li key={w.wk}>
                  <b>第 {w.wk} 周</b>
                  <span className="rep">
                    {w.sets} × {w.reps}
                  </span>
                  <em>{w.note}</em>
                </li>
              ))}
            </ul>
          </details>
          <p className="note">
            第 4 周重拍同样的动作做对比，趋势会记在下面。练的时候动作质量优先于重量。
          </p>
        </section>
      ) : null}

      {plan && plan.empty && judged >= 3 ? (
        <section className="card">
          <span className="eyebrow">4 周力量方案</span>
          <p className="note" style={{ marginTop: 6 }}>
            这几张里没发现需要专项补的代偿。可以隔四周再拍同一组动作对比；
            {plan.unclear ? "看不清的项补拍一张更清楚的会更准。" : "想覆盖更全就再拍两三个不同动作。"}
          </p>
        </section>
      ) : null}

      {/* ---- 三级：明细 / 趋势 / 历史 ---- */}
      {judged ? (
        <section className="card">
          <header>
            <span className="eyebrow">这次的判读</span>
            <span className="win">
              {judged} 项 · {plan?.unclear ? `看不清 ${plan.unclear} 处` : "已全部看清"}
            </span>
          </header>
          {(home?.current || []).map((r) => (
            <details className="rcitem" key={r.move}>
              <summary>
                <b>{r.name}</b>
                <span className={`lv lv-${r.brief.level}`}>{r.brief.text}</span>
                <em>
                  看清 {r.coverage} · {QUALITY[r.shot_quality] || r.shot_quality}
                </em>
              </summary>
              <ul className="chklist">
                {Object.entries(r.checks).map(([cid, v]) => (
                  <li key={cid}>
                    <b>{labelOf[cid] || cid}</b>
                    <span className={`lv lv-${v.state}`}>{STATE[v.state] || v.state}</span>
                    <em>{v.evidence || "—"}</em>
                  </li>
                ))}
              </ul>
              {r.observed ? <p className="note">模型看到：{r.observed}</p> : null}
              {r.via === "states" ? (
                <p className="note">这张只拿回了状态，没有判读依据。</p>
              ) : null}
            </details>
          ))}
        </section>
      ) : null}

      {home?.trend.length ? (
        <details className="card fold">
          <summary>四周复测的趋势（{home.trend.length} 项）</summary>
          {home.trend.map((t) => {
            const first = t.points[0]?.score ?? 0;
            const last = t.points[t.points.length - 1]?.score ?? 0;
            const tag = last < first ? "改善" : last > first ? "变差" : "持平";
            const cls = last < first ? "ok" : last > first ? "clear" : "unclear";
            return (
              <div className="trrow" key={t.id}>
                <span>{t.label}</span>
                <Spark values={t.points.map((p) => p.score)} width={88} height={22} />
                <em className={`lv lv-${cls}`}>
                  {last}/2 · {tag}
                </em>
              </div>
            );
          })}
          <p className="note">0 正常，1 轻度，2 明显。同一个动作隔四周再拍，看这条线。</p>
        </details>
      ) : null}

      {home?.history.length ? (
        <details className="card fold">
          <summary>历史记录（最近 {home.history.length} 次）</summary>
          <ul className="chklist">
            {home.history.map((h, i) => (
              <li key={`${h.at}-${i}`}>
                <b>{h.name}</b>
                <span className={`lv lv-${h.brief.level}`}>{h.brief.text}</span>
                <em>{h.at}</em>
              </li>
            ))}
          </ul>
          <button
            type="button"
            className={`btn sm${armed ? " danger" : " ghost"}`}
            onClick={() => void wipe()}
          >
            {armed ? "再点一次确认清空" : "清空全部记录"}
          </button>
          <p className="note">
            清空只删本机的判读记录（照片本来就没存）。清空后趋势线也会一起消失。
          </p>
        </details>
      ) : null}

      <p className="note" style={{ padding: "0 4px 8px" }}>
        判读只能看「对齐关系」，看不出疼不疼，也不给度数。有疼痛或旧伤请找医生或
        康复师；这里的方案是通用的力量训练，不针对伤病。
      </p>
    </main>
  );
}
