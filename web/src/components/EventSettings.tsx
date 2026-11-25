/** 赛事设置卡（备赛页）：状态、起跑时间、删除这场。
 *
 * 目标完赛不在这里——它在概览卡里，改完立刻能看到余量表变化。设置卡只放
 * 「不常改、改了会影响整页」的东西：状态决定页面怎么说（已中签 / 已完赛），
 * 起跑时间决定每段计划到达的时刻。
 *
 * 删除是两步 + 服务端还要 slug 当确认位：这是整页唯一不可逆的动作，
 * 多点一次比删掉一场越野赛的资料划算得多。
 */
import { useState } from "react";
import { deleteEvent, saveEventMeta } from "../api/event";
import { BASE, navigate } from "../lib/router";

const STATUS = [
  { id: "announced", label: "已公布" },
  { id: "registered", label: "已报名" },
  { id: "confirmed", label: "已中签" },
  { id: "done", label: "已完赛" },
];

export function EventSettings({
  slug,
  status,
  startTime,
  onSaved,
}: {
  slug: string;
  status: string;
  startTime: string;
  onSaved: () => Promise<void> | void;
}) {
  const [st, setSt] = useState(status);
  const [at, setAt] = useState(startTime);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [armed, setArmed] = useState(false);

  async function save() {
    const patch: { status?: string; start_time?: string } = {};
    if (st !== status) patch.status = st;
    if (at !== startTime) patch.start_time = at;
    if (!patch.status && !patch.start_time) {
      setMsg("没有改动");
      return;
    }
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await saveEventMeta(slug, patch);
      if (!r.ok) {
        setErr(r.error || "没保存成功");
        return;
      }
      setMsg(r.data?.msg || "已保存");
      await onSaved();
    } catch (e) {
      setErr((e as Error).message || "没保存成功");
    } finally {
      setBusy(false);
    }
  }

  function del() {
    if (!armed) {
      setArmed(true);
      window.setTimeout(() => setArmed(false), 4000);
      return;
    }
    setArmed(false);
    setBusy(true);
    setErr("");
    void (async () => {
      try {
        const r = await deleteEvent(slug);
        if (!r.ok) {
          setErr(r.error || "没删掉");
          return;
        }
        // 删完别停在原 slug 上（已经不存在了）：回备赛页，服务端会挑下一场
        navigate(`${BASE}/event`, { replace: true });
      } catch (e) {
        setErr((e as Error).message || "没删掉");
      } finally {
        setBusy(false);
      }
    })();
  }

  return (
    <section className="card">
      <header>
        <span className="eyebrow">赛事设置</span>
        <span className="win">{slug}</span>
      </header>

      {err ? (
        <div className="err" style={{ marginTop: 0 }}>
          <b>没保存</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}

      <div className="nfld">
        <span>这场到哪一步了</span>
        <div className="tripkinds">
          {STATUS.map((s) => (
            <button
              type="button"
              key={s.id}
              className={st === s.id ? "on" : ""}
              disabled={busy}
              onClick={() => setSt(s.id)}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>

      <label className="nfld">
        <span>起跑时间（改完每段计划到达都会跟着挪）</span>
        <input
          className="input"
          type="time"
          value={at}
          onChange={(e) => setAt(e.target.value)}
        />
      </label>

      <div className="pdsave">
        <button
          type="button"
          className="btn sm primary"
          disabled={busy}
          onClick={() => void save()}
        >
          {busy ? "保存中…" : "保存"}
        </button>
      </div>

      <p className="note">
        删除会把这场比赛的检查点表、装备清单、行程、资料与附件一起删掉，
        不能恢复。只想归档的话，把状态改成「已完赛」就够了。
      </p>
      <div className="pdsave">
        <button
          type="button"
          className={`btn sm ghost${armed ? " danger" : ""}`}
          disabled={busy}
          onClick={del}
        >
          {armed ? "确认删除整场" : "删除这场赛事"}
        </button>
      </div>
    </section>
  );
}
