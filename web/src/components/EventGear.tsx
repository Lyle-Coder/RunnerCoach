/** 强制装备卡（备赛页）：勾选 + 增删条目。
 *
 * 勾选走老的 `gear` 接口（只改一行）；增删是新的 `gear_add` / `gear_del`，
 * 都写 gear.md。清单里的说明行（`>` 开头那些）不动——那是赛会要求和人
 * 自己的备注，删条目时连它一起没了才叫糟糕。
 *
 * 删按钮平时不显示：十几行每条挂个「×」会把「勾选」这个主要动作冲淡。
 * 点「改清单」才进编辑态，跟检查点表一个套路。
 */
import { useEffect, useRef, useState } from "react";
import { addGear, delGear, setGear, type GearRow } from "../api/event";

export function EventGear({
  slug,
  gear,
  onSaved,
}: {
  slug: string;
  gear: { items: GearRow[]; done: number; total: number };
  onSaved: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [text, setText] = useState("");
  const [armed, setArmed] = useState<number | null>(null);
  const timer = useRef(0);

  useEffect(() => {
    setArmed(null);
    setEditing(false);
    setAdding(false);
  }, [slug]);

  async function run(fn: () => Promise<{ ok: boolean; error?: string; data?: { msg?: string } }>) {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const r = await fn();
      if (!r.ok) {
        setErr(r.error || "没保存成功");
        return { ok: false, msg: "" };
      }
      return { ok: true, msg: r.data?.msg || "" };
    } catch (e) {
      setErr((e as Error).message || "没保存成功");
      return { ok: false, msg: "" };
    } finally {
      setBusy(false);
    }
  }

  function toggle(g: GearRow) {
    void (async () => {
      const r = await run(() => setGear(slug, g.idx, !g.done));
      if (r.ok) await onSaved();
    })();
  }

  function del(idx: number) {
    if (armed !== idx) {
      setArmed(idx);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setArmed(null), 4000);
      return;
    }
    setArmed(null);
    void (async () => {
      const r = await run(() => delGear(slug, idx));
      if (r.ok) {
        setMsg(r.msg || "删掉了");
        await onSaved();
      }
    })();
  }

  async function add() {
    const t = text.trim();
    if (!t) return;
    const r = await run(() => addGear(slug, t));
    if (!r.ok) return;
    setText("");
    setAdding(false);
    setMsg(r.msg || "加了一条");
    await onSaved();
  }

  const pct = Math.round((gear.done / Math.max(gear.total, 1)) * 100);

  return (
    <section className="card">
      <header>
        <span className="eyebrow">强制装备</span>
        <span className="win">
          {gear.done}/{gear.total}
        </span>
      </header>

      {err ? (
        <div className="err" style={{ marginTop: 0 }}>
          <b>没保存</b>
          <div className="errmsg">{err}</div>
        </div>
      ) : null}
      {msg ? <p className="note">{msg}</p> : null}

      <div className="gwrap">
        <div className="gbar">
          <i style={{ width: `${pct}%` }} />
        </div>
        <span>{pct}% 已备</span>
      </div>

      <div className="gearlist">
        {gear.items.map((g) => (
          <div className="gerow" key={g.idx}>
            <button
              type="button"
              className="gearrow"
              aria-pressed={g.done}
              disabled={busy}
              onClick={() => toggle(g)}
            >
              <span className="ck" aria-pressed={g.done} aria-hidden="true">
                {g.done ? "✓" : ""}
              </span>
              <span className="gtx">{g.text}</span>
            </button>
            {editing ? (
              <button
                type="button"
                className={`btn xs ghost${armed === g.idx ? " danger" : ""}`}
                disabled={busy}
                onClick={() => del(g.idx)}
              >
                {armed === g.idx ? "确认" : "删"}
              </button>
            ) : null}
          </div>
        ))}
      </div>

      {adding ? (
        <div className="cpadd" style={{ gridTemplateColumns: "minmax(0, 1fr) 64px" }}>
          <input
            className="input"
            value={text}
            maxLength={60}
            placeholder="要备的东西，如「备用电池 2 组」"
            onChange={(e) => setText(e.target.value)}
          />
          <button
            type="button"
            className="btn xs primary"
            disabled={busy || !text.trim()}
            onClick={() => void add()}
          >
            加
          </button>
        </div>
      ) : null}

      <div className="pdsave">
        <button
          type="button"
          className={`btn sm${editing ? " ghost" : ""}`}
          onClick={() => {
            setEditing((v) => !v);
            setAdding(false);
            setArmed(null);
          }}
        >
          {editing ? "改完了" : "改清单"}
        </button>
        {editing ? (
          <button
            type="button"
            className="btn sm ghost"
            disabled={busy || adding}
            onClick={() => setAdding(true)}
          >
            加一条
          </button>
        ) : null}
        <span className="note">
          勾一下记在这台手机上（写回 gear.md）；赛前 7 天没勾满会进看板
        </span>
      </div>
    </section>
  );
}
