/** 高驰课表导入（`/next/training`）。
 *
 * 旧页 `/training` 是表单 + 内联脚本 + 一整套只 serve 它的 CSS。搬进 SPA 之后
 * 流程没变，还是「选 → 预览 → 导入 → 核对」，但有三件事只有一份：
 *
 * 1. 课次的文案（「训练 · 0.8 km」「3:55–4:00 /km」）在 `trainingui.step_rows`，
 *    页面只负责画。
 * 2. 「预览不写、导入才写」这条约束由服务端保证：`preview_payload` 只是生成，
 *    真正往高驰账号写东西只有 `submit`。
 * 3. 授权在 App 里走 `GC.action('corosTrainingAuth')`（Kotlin 那边是一个带
 *    reCAPTCHA 的 WebView），浏览器里走本机回环的 OAuth——两条路都在服务端之外，
 *    页面只负责点一下和轮询状态。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { BackLink } from "../components/BackLink";
import { metaOf } from "../lib/router";
import { isNative } from "../lib/native";
import {
  checkWorkout,
  fetchTraining,
  previewWorkout,
  recheckImport,
  startAuth,
  submitWorkout,
  type Form,
  type ImportResult,
  type Preview,
  type StepRow,
  type TrainingStatus,
} from "../api/training";

function act(name: string): boolean {
  const gc = (window as unknown as { GC?: { action?: (n: string) => void } }).GC;
  if (!gc?.action) return false;
  gc.action(name);
  return true;
}

const SPORTS = [
  { key: "auto", label: "跟随运动设置" },
  { key: "run", label: "跑步" },
  { key: "bike", label: "骑行" },
];

const DESTS = [
  { key: "calendar", label: "高驰训练日历" },
  { key: "library", label: "高驰训练库（不指定日期）" },
];

export function Training() {
  const meta = metaOf("/training");
  const [st, setSt] = useState<TrainingStatus | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const polling = useRef<number | null>(null);

  const load = useCallback(() => {
    fetchTraining()
      .then((d) => {
        setSt(d);
        setForm((f) => f || {
          sport: "auto",
          source_date: d.today,
          destination: "calendar",
          date: d.today,
          no_intensity: false,
        });
      })
      .catch((e: Error) => setErr(e.message || "读不到授权状态"));
  }, []);

  useEffect(load, [load]);

  // 授权是异步的（浏览器里会另开一个页面登录）：轮询到 running 结束为止
  useEffect(() => () => {
    if (polling.current) window.clearInterval(polling.current);
  }, []);

  function watchAuth() {
    if (polling.current) window.clearInterval(polling.current);
    polling.current = window.setInterval(async () => {
      try {
        const d = await fetchTraining();
        setSt(d);
        if (!d.running) {
          if (polling.current) window.clearInterval(polling.current);
          polling.current = null;
          setMsg(d.authorized ? "高驰已连接。导入后打开高驰 App 同步到设备。"
                              : d.error || "授权没完成");
        }
      } catch {
        /* 轮询失败不吵人，下一轮再来 */
      }
    }, 2000);
  }

  async function onAuth() {
    setErr("");
    if (isNative() && act("corosTrainingAuth")) {
      setMsg("已打开高驰登录页，登录完回来这里会自动刷新。");
      watchAuth();
      return;
    }
    setBusy("auth");
    try {
      await startAuth();
      setMsg("正在打开高驰官方授权页…");
      watchAuth();
    } catch (e) {
      setErr((e as Error)?.message || "无法打开授权页");
    } finally {
      setBusy("");
    }
  }

  async function onPreview() {
    if (!form) return;
    setErr("");
    setMsg("");
    setBusy("preview");
    setPreview(null);
    try {
      setPreview(await previewWorkout(form));
    } catch (e) {
      setErr((e as Error)?.message || "预览失败");
    } finally {
      setBusy("");
    }
  }

  async function onSubmit(check: boolean) {
    if (!preview) return;
    setErr("");
    setBusy(check ? "check" : "submit");
    setMsg(check ? "正在核对高驰账户…" : "正在导入，请稍候…");
    try {
      const r = check ? await checkWorkout(preview.preview_id)
                      : await submitWorkout(preview.preview_id);
      setMsg(resultText(r));
      load();
    } catch {
      // 连接断了最危险：不知道有没有写进去，所以先让人去核对，别直接重试
      setMsg("连接断了，暂时不知道是否已导入。请先点「检查导入结果」，再决定要不要重试。");
    } finally {
      setBusy("");
    }
  }

  async function onRecheck(key: string) {
    setBusy(key);
    setMsg("正在核对导入记录…");
    try {
      setMsg(resultText(await recheckImport(key)));
      load();
    } catch {
      setMsg("暂时查不到导入结果，请稍后再检查。");
    } finally {
      setBusy("");
    }
  }

  const library = form?.destination === "library";

  return (
    <main className="app">
      <header className="top">
        <BackLink meta={meta} />
        <div className="kicker">高驰</div>
        <h1>导入训练</h1>
        <div className="chips">
          <span className={`chip${st?.authorized ? " ok" : ""}`}>
            {st?.authorized ? `已连接${st.region ? ` · ${st.region}` : ""}` : "未连接高驰"}
          </span>
          <span className="chip">先预览，再导入</span>
        </div>
      </header>

      <section className="card">
        <span className="eyebrow">选择本地训练</span>
        <div className="sgrid">
          <label>
            <span>训练项目</span>
            <select className="input" value={form?.sport || "auto"}
                    onChange={(e) => setForm({ ...form!, sport: e.target.value })}>
              {SPORTS.map((o) => (
                <option key={o.key} value={o.key}>{o.label}</option>
              ))}
            </select>
          </label>
          <label>
            <span>导入位置</span>
            <select className="input" value={form?.destination || "calendar"}
                    onChange={(e) => setForm({ ...form!, destination: e.target.value })}>
              {DESTS.map((o) => (
                <option key={o.key} value={o.key}>{o.label}</option>
              ))}
            </select>
          </label>
          <label>
            <span>训练原定日期</span>
            <input className="input" type="date" value={form?.source_date || ""}
                   max={st?.today}
                   onChange={(e) => setForm({ ...form!, source_date: e.target.value })} />
          </label>
          <label>
            <span>高驰日历中的日期</span>
            <input className="input" type="date" value={form?.date || ""}
                   disabled={library} min={st?.today} max={st?.max_date}
                   onChange={(e) => setForm({ ...form!, date: e.target.value })} />
          </label>
        </div>
        <label className="sline">
          <span>强度提醒</span>
          <label className="inline">
            <input type="checkbox" checked={form?.no_intensity || false}
                   onChange={(e) =>
                     setForm({ ...form!, no_intensity: e.target.checked })} />
            只保留时间、距离和说明，关闭强度提醒
          </label>
        </label>
        <p className="note">
          今天的训练建议会参考恢复情况。选其他日期时，当天需要已有备赛课程；
          高驰里已有的课程会保留。
        </p>
        <div className="pdsave">
          <button type="button" className="btn primary"
                  disabled={!!busy || !form} onClick={() => void onPreview()}>
            {busy === "preview" ? "生成中…" : "预览训练"}
          </button>
        </div>
      </section>

      <section className="card">
        <span className="eyebrow">连接高驰</span>
        <p className="note" style={{ marginTop: 0 }}>
          {st?.authorized
            ? "高驰已连接。导入后，打开高驰 App 把课程同步到设备。"
            : "可以先预览，导入时再连接高驰账号。"}
        </p>
        <div className="pdsave" style={{ marginTop: 0 }}>
          <button type="button" className="btn ghost" disabled={busy === "auth"}
                  onClick={() => void onAuth()}>
            {st?.authorized ? "重新授权" : "授权高驰"}
          </button>
        </div>
      </section>

      {preview ? (
        <>
          {preview.courses.map((c) => (
            <section className="card" key={c.name}>
              <b>{c.name}</b>
              <Steps rows={c.steps} />
              {c.description ? (
                <p className="note" style={{ whiteSpace: "pre-wrap" }}>{c.description}</p>
              ) : null}
            </section>
          ))}
          {preview.warnings.map((w) => (
            <section className="card note" key={w}>{w}</section>
          ))}
          <section className="card">
            <b>{preview.date ? `安排到 ${preview.date}` : "仅存入高驰训练库"}</b>
            <p className="note">
              确认课程和日期后再导入。如果同一天已有训练，记得一起算进当天的训练量。
            </p>
            <div className="pdsave" style={{ marginTop: 0 }}>
              <button type="button" className="btn primary"
                      disabled={!!busy || !st?.authorized}
                      onClick={() => void onSubmit(false)}>
                {busy === "submit" ? "导入中…" : "导入高驰"}
              </button>
              <button type="button" className="btn ghost" disabled={!!busy}
                      onClick={() => void onSubmit(true)}>
                {busy === "check" ? "核对中…" : "检查导入结果"}
              </button>
            </div>
            {!st?.authorized ? (
              <p className="note">先在上面连接高驰，才能导入。</p>
            ) : null}
          </section>
        </>
      ) : null}

      {st?.recent?.length ? (
        <section className="card">
          <span className="eyebrow">最近导入</span>
          <ul className="plist">
            {st.recent.map((r) => (
              <li key={r.import_key}>
                <div>
                  <b>{r.name}</b>
                  <i>{r.date || "训练库"} · {r.state_text}</i>
                </div>
                {r.state !== "verified" ? (
                  <button type="button" className="btn sm ghost"
                          disabled={busy === r.import_key}
                          onClick={() => void onRecheck(r.import_key)}>
                    {busy === r.import_key ? "核对中…" : "核对"}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {err ? (
        <section className="card perr" role="alert">
          <b>出错了</b>
          <p>{err}</p>
        </section>
      ) : null}

      <section className="card" role="status" aria-live="polite">
        <span className="eyebrow">状态</span>
        <p className="note" style={{ whiteSpace: "pre-wrap", marginTop: 6 }}>
          {msg || "预览后点击「导入高驰」才会提交。"}
        </p>
      </section>

      <p className="note" style={{ padding: "0 4px 8px" }}>
        仅在点击导入后，将所选训练发送至高驰账户。设备同步由高驰 App 完成。
      </p>
    </main>
  );
}

/** 课次结构：组里套步骤，步骤左边文字右边强度。文本都由服务端算好。 */
function Steps({ rows }: { rows: StepRow[] }) {
  if (!rows?.length) return null;
  return (
    <ul className="steps">
      {rows.map((r, i) =>
        r.kind === "group" ? (
          <li key={i} className="grp">
            <b>{r.label}</b>
            <Steps rows={r.children || []} />
          </li>
        ) : (
          <li key={i}>
            <span>{r.label}</span>
            <b>{r.value}</b>
          </li>
        ),
      )}
    </ul>
  );
}

function resultText(r: ImportResult): string {
  const lines = [r.message || r.error || "操作结束"];
  for (const it of r.items || []) {
    lines.push(
      `${it.name || "训练"}：` +
        (it.ok ? (it.duplicate ? "已导入，未重复创建" : "已核验") : it.error || "失败"),
    );
  }
  return lines.join("\n");
}
